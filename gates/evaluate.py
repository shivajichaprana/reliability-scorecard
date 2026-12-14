"""Recompute a local gate assessment; missing evidence and critical failures block."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import cast

from jsonschema.exceptions import SchemaError

from catalog.validate import ROOT, load_json
from collect.model import Scope, fields, revision, slug, timestamp
from scoring.tiers import Policy
from scoring.weights import digest, fingerprint, score

FINAL_ASSERTIONS = {"cloud": {"healthy", "unhealthy"}, "repository": {"success", "failure"}}


@dataclass(frozen=True)
class GatePolicy:
    catalog_sha256: str
    tier_policy_sha256: str
    minimum_tier: str

    @classmethod
    def parse(cls, source: object) -> GatePolicy:
        row = fields(source, {"version", "catalog_sha256", "tier_policy_sha256", "minimum_tier"})
        if type(row["version"]) is not int or row["version"] != 1:
            raise ValueError("Gate policy version must be integer 1.")
        return cls(
            fingerprint(row["catalog_sha256"]),
            fingerprint(row["tier_policy_sha256"]),
            slug(row["minimum_tier"]),
        )

    def report(self) -> dict[str, object]:
        return {
            "version": 1,
            "catalog_sha256": self.catalog_sha256,
            "tier_policy_sha256": self.tier_policy_sha256,
            "minimum_tier": self.minimum_tier,
        }


@dataclass(frozen=True)
class Exemption:
    id: str
    check_id: str
    scope: Scope
    revision: str
    catalog_sha256: str
    tier_policy_sha256: str
    definition_sha256: str
    evidence_sha256: str
    review_sha256: str
    approved_by: str
    approved_at: datetime
    expires_at: datetime
    reason: str

    @classmethod
    def parse(cls, source: object) -> Exemption:
        row = fields(
            source,
            {
                "id",
                "check_id",
                "scope",
                "revision",
                "catalog_sha256",
                "tier_policy_sha256",
                "definition_sha256",
                "evidence_sha256",
                "review_sha256",
                "approved_by",
                "approved_at",
                "expires_at",
                "reason",
            },
        )
        reason = row["reason"]
        if (
            not isinstance(reason, str)
            or not reason.isprintable()
            or not 10 <= len(reason.strip()) <= 1024
        ):
            raise ValueError("Exemption reason requires 10..1024 printable characters.")
        approved, expires = timestamp(row["approved_at"]), timestamp(row["expires_at"])
        if not timedelta(0) < expires - approved <= timedelta(days=7):
            raise ValueError(
                "Exemptions require a positive validity period no longer than seven days."
            )
        return cls(
            slug(row["id"]),
            slug(row["check_id"]),
            Scope.parse(row["scope"]),
            revision(row["revision"]),
            fingerprint(row["catalog_sha256"]),
            fingerprint(row["tier_policy_sha256"]),
            fingerprint(row["definition_sha256"]),
            fingerprint(row["evidence_sha256"]),
            fingerprint(row["review_sha256"]),
            slug(row["approved_by"]),
            approved,
            expires,
            reason.strip(),
        )

    def report(self) -> dict[str, object]:
        return {
            "id": self.id,
            "check_id": self.check_id,
            "scope": self.scope.report(),
            "revision": self.revision,
            "catalog_sha256": self.catalog_sha256,
            "tier_policy_sha256": self.tier_policy_sha256,
            "definition_sha256": self.definition_sha256,
            "evidence_sha256": self.evidence_sha256,
            "review_sha256": self.review_sha256,
            "approved_by": self.approved_by,
            "approved_at": self.approved_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "reason": self.reason,
        }


def parse_exemptions(source: object, identifiers: set[str]) -> list[Exemption]:
    row = fields(source, {"version", "exemptions"})
    if (
        type(row["version"]) is not int
        or row["version"] != 1
        or not isinstance(row["exemptions"], list)
    ):
        raise ValueError("Exemptions require version 1 and an array.")
    result = [Exemption.parse(item) for item in row["exemptions"]]
    if len({item.id for item in result}) != len(result):
        raise ValueError("Duplicate exemption IDs are invalid.")
    if any(item.check_id not in identifiers for item in result):
        raise ValueError("Exemptions must refer to configured checks.")
    return sorted(result, key=lambda item: item.id)


def final_evidence(row: dict[str, object]) -> bool:
    evidence = row["evidence"]
    if row["availability"] != "fresh" or not isinstance(evidence, dict):
        return False
    return evidence["assertion"] in FINAL_ASSERTIONS.get(evidence["source"], set())


def exemption_reason(
    exemption: Exemption,
    row: dict[str, object],
    assessment: dict[str, object],
    instant: datetime,
    policy_matches: bool,
) -> str | None:
    if not policy_matches:
        return "gate_policy_mismatch"
    if exemption.scope != Scope.parse(assessment["scope"]):
        return "scope_mismatch"
    if exemption.revision != assessment["revision"]:
        return "revision_mismatch"
    for name in ("catalog_sha256", "tier_policy_sha256"):
        actual = assessment["policy_sha256"] if name == "tier_policy_sha256" else assessment[name]
        if getattr(exemption, name) != actual:
            return name + "_mismatch"
    if exemption.definition_sha256 != row["definition_sha256"]:
        return "definition_mismatch"
    if exemption.evidence_sha256 != row["evidence_sha256"]:
        return "evidence_mismatch"
    review = row["review"]
    if not isinstance(review, dict) or exemption.review_sha256 != digest(review):
        return "review_mismatch"
    if exemption.approved_at < timestamp(review["reviewed_at"]):
        return "approval_precedes_review"
    if instant < exemption.approved_at:
        return "not_yet_active"
    if instant >= exemption.expires_at:
        return "expired"
    if not final_evidence(row):
        return "evidence_unavailable_or_unresolved"
    if row["outcome"] != "failed":
        return "not_a_reviewed_failure"
    if row["critical"]:
        return "critical_failure_not_exemptible"
    return None


def evaluate(
    *,
    checks: Path,
    cache_source: object,
    reviews_source: object,
    scope_source: object,
    commit_source: object,
    as_of_source: object,
    gate_policy_source: object,
    exemptions_source: object,
    tier_policy_source: object = None,
) -> dict[str, object]:
    # No score-file input: every binding, review and freshness decision is recomputed.
    assessment = score(
        checks=checks,
        cache_source=cache_source,
        reviews_source=reviews_source,
        scope_source=scope_source,
        commit_source=commit_source,
        as_of_source=as_of_source,
        policy_source=tier_policy_source,
    )
    policy = GatePolicy.parse(gate_policy_source)
    tiers = Policy.parse(tier_policy_source)
    minimum = next(
        (tier.minimum_percent for tier in tiers.tiers if tier.name == policy.minimum_tier), None
    )
    if minimum is None:
        raise ValueError("Minimum tier must exist in the supplied tier policy.")
    instant = timestamp(assessment["as_of"])
    rows = cast(list[dict[str, object]], assessment["check_results"])
    by_id = {cast(str, row["check_id"]): row for row in rows}
    exemptions = parse_exemptions(exemptions_source, set(by_id))
    blockers: list[dict[str, object]] = []
    if policy.catalog_sha256 != assessment["catalog_sha256"]:
        blockers.append({"code": "catalog_mismatch", "check_id": None})
    if policy.tier_policy_sha256 != assessment["policy_sha256"]:
        blockers.append({"code": "tier_policy_mismatch", "check_id": None})
    policy_matches = not blockers
    candidates: dict[str, list[str]] = {}
    audit: list[dict[str, object]] = []
    for exemption in exemptions:
        reason = exemption_reason(
            exemption, by_id[exemption.check_id], assessment, instant, policy_matches
        )
        if reason is None:
            candidates.setdefault(exemption.check_id, []).append(exemption.id)
        audit.append({"entry": exemption.report(), "disposition": "ignored", "reason": reason})
    applied = {
        identifier: matches[0] for identifier, matches in candidates.items() if len(matches) == 1
    }
    for entry in audit:
        if entry["reason"] is None:
            data = cast(dict[str, object], entry["entry"])
            identifier = cast(str, data["check_id"])
            if identifier in applied:
                entry.update(disposition="applied", reason="bound_noncritical_failure")
            else:
                entry["reason"] = "ambiguous_active_exemptions"
    for row in rows:
        identifier = cast(str, row["check_id"])
        if row["availability"] != "fresh":
            code = "evidence_unavailable"
        elif not final_evidence(row):
            code = "evidence_unresolved"
        elif row["outcome"] == "unknown":
            code = "review_unresolved"
        elif row["outcome"] == "failed":
            if row["critical"]:
                code = "critical_failed"
            elif len(candidates.get(identifier, [])) > 1:
                code = "ambiguous_active_exemptions"
            elif identifier in applied:
                continue
            else:
                code = "check_failed"
        else:
            continue
        blockers.append({"code": code, "check_id": identifier, "assessment_reason": row["reason"]})
    earned, total = cast(int, assessment["earned_weight"]), cast(int, assessment["total_weight"])
    if 100 * earned < minimum * total:
        blockers.append({"code": "minimum_tier_not_met", "check_id": None})
    return {
        "version": 1,
        "decision_mode": "advisory_only",
        "scope": assessment["scope"],
        "revision": assessment["revision"],
        "as_of": assessment["as_of"],
        "gate_status": "blocked" if blockers else "satisfied",
        "policy_satisfied": not blockers,
        "blockers": blockers,
        "assessment": assessment,
        "gate_policy": policy.report(),
        "gate_policy_sha256": digest(policy.report()),
        "exemptions": audit,
        "exemptions_authenticated": False,
        "reviews_authenticated": False,
        "promotion_enabled": False,
        "execution_enabled": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checks", type=Path, default=ROOT / "checks")
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--reviews", type=Path, required=True)
    parser.add_argument("--gate-policy", type=Path, default=ROOT / "gates/policy.json")
    parser.add_argument("--exemptions", type=Path, default=ROOT / "gates/exemptions.yaml")
    parser.add_argument("--tiers", type=Path)
    parser.add_argument("--service", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args(argv)
    try:
        result = evaluate(
            checks=args.checks,
            cache_source=load_json(args.cache),
            reviews_source=load_json(args.reviews),
            scope_source={"service": args.service, "environment": args.environment},
            commit_source=args.revision,
            as_of_source=args.as_of,
            gate_policy_source=load_json(args.gate_policy),
            exemptions_source=load_json(args.exemptions),
            tier_policy_source=None if args.tiers is None else load_json(args.tiers),
        )
    except (OSError, ValueError, UnicodeError, ArithmeticError, RecursionError, SchemaError):
        print("Cannot evaluate gate: invalid local inputs or policy.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result["policy_satisfied"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
