"""Score all configured checks using fresh evidence and explicitly bound local reviews."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import cast

from jsonschema.exceptions import SchemaError

from catalog.validate import ROOT, load_definitions, load_json
from collect.cache import Cache
from collect.model import Scope, fields, revision, slug, timestamp
from scoring.tiers import Policy, percentage

HASH = re.compile(r"[0-9a-f]{64}")
POSITIVE = {"cloud": "healthy", "repository": "success"}


def digest(source: object) -> str:
    encoded = json.dumps(
        source, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def fingerprint(source: object) -> str:
    if not isinstance(source, str) or HASH.fullmatch(source) is None:
        raise ValueError("Review fingerprints must be lowercase SHA-256 digests.")
    return source


@dataclass(frozen=True)
class Review:
    check_id: str
    verdict: str
    reviewer: str
    reviewed_at: datetime
    definition_sha256: str
    evidence_sha256: str

    @classmethod
    def parse(cls, source: object) -> Review:
        row = fields(
            source,
            {
                "check_id",
                "verdict",
                "reviewer",
                "reviewed_at",
                "definition_sha256",
                "evidence_sha256",
            },
        )
        verdict = row["verdict"]
        if not isinstance(verdict, str) or verdict not in {"pass", "fail", "unknown"}:
            raise ValueError("Review verdict must be pass, fail or unknown.")
        return cls(
            slug(row["check_id"]),
            verdict,
            slug(row["reviewer"]),
            timestamp(row["reviewed_at"]),
            fingerprint(row["definition_sha256"]),
            fingerprint(row["evidence_sha256"]),
        )

    def report(self) -> dict[str, object]:
        return {
            "check_id": self.check_id,
            "verdict": self.verdict,
            "reviewer": self.reviewer,
            "reviewed_at": self.reviewed_at.isoformat(),
            "definition_sha256": self.definition_sha256,
            "evidence_sha256": self.evidence_sha256,
        }


def reviews(source: object, scope: Scope, commit: str, identifiers: set[str]) -> dict[str, Review]:
    row = fields(source, {"version", "scope", "revision", "reviews"})
    if type(row["version"]) is not int or row["version"] != 1:
        raise ValueError("Review envelope version must be integer 1.")
    if Scope.parse(row["scope"]) != scope or revision(row["revision"]) != commit:
        raise ValueError("Review scope and revision must match the requested assessment.")
    if not isinstance(row["reviews"], list):
        raise ValueError("Reviews must be an array.")
    result = {}
    for item in row["reviews"]:
        review = Review.parse(item)
        if review.check_id not in identifiers or review.check_id in result:
            raise ValueError("Review IDs must be unique and exist in the configured catalog.")
        result[review.check_id] = review
    return result


def score(
    *,
    checks: Path,
    cache_source: object,
    reviews_source: object,
    scope_source: object,
    commit_source: object,
    as_of_source: object,
    policy_source: object = None,
) -> dict[str, object]:
    definitions = load_definitions(checks)
    cache, scope = Cache.parse(cache_source), Scope.parse(scope_source)
    commit, as_of = revision(commit_source), timestamp(as_of_source)
    policy = Policy.parse(policy_source)
    supplied = reviews(reviews_source, scope, commit, set(definitions))
    rows = []
    total = earned = reviewed = 0
    categories: dict[str, dict[str, int]] = {}
    for identifier, definition in sorted(definitions.items()):
        weight = int(cast(int, definition["weight"]))
        category = cast(str, definition["category"])
        contract = cast(dict[str, object], definition["evidence"])
        available = cache.lookup(
            source=cast(str, contract["source"]),
            key=cast(str, contract["key"]),
            scope=scope,
            commit=commit,
            max_age_hours=int(cast(int, contract["max_age_hours"])),
            as_of=as_of,
        )
        record = cast(dict[str, object] | None, available["evidence"])
        definition_hash = digest(definition)
        evidence_hash = None if record is None else digest(record)
        review = supplied.get(identifier)
        outcome = "unknown"
        reason = str(available["availability"])
        if reason == "fresh":
            if review is None:
                reason = "review_missing"
            elif review.definition_sha256 != definition_hash:
                reason = "definition_changed"
            elif review.evidence_sha256 != evidence_hash:
                reason = "evidence_changed"
            elif review.reviewed_at > as_of:
                reason = "review_from_future"
            elif record is not None and review.reviewed_at < timestamp(record["exported_at"]):
                reason = "review_precedes_export"
            elif review.verdict == "unknown":
                reason = "review_unknown"
            elif (
                review.verdict == "pass"
                and record is not None
                and record["assertion"] != POSITIVE.get(str(record["source"]))
            ):
                reason = "source_not_positive"
            else:
                outcome = "passed" if review.verdict == "pass" else "failed"
                reason = "reviewed_" + review.verdict
        contribution = weight if outcome == "passed" else 0
        total += weight
        earned += contribution
        reviewed += weight if outcome != "unknown" else 0
        bucket = categories.setdefault(category, {"total_weight": 0, "earned_weight": 0})
        bucket["total_weight"] += weight
        bucket["earned_weight"] += contribution
        rows.append(
            {
                "check_id": identifier,
                "category": category,
                "weight": weight,
                "critical": definition["critical"],
                "outcome": outcome,
                "reason": reason,
                "earned_weight": contribution,
                "availability": available["availability"],
                "definition_sha256": definition_hash,
                "evidence_sha256": evidence_hash,
                "evidence": record,
                "review": None if review is None else review.report(),
            }
        )
    return {
        "version": 1,
        "scope": scope.report(),
        "revision": commit,
        "as_of": as_of.isoformat(),
        "catalog_sha256": digest(definitions),
        "policy_sha256": digest(policy.report()),
        "check_count": len(definitions),
        "total_weight": total,
        "earned_weight": earned,
        "reviewed_weight": reviewed,
        "score_percent": percentage(earned, total),
        "tier": policy.classify(earned, total),
        "tier_policy": policy.report(),
        "assessment_complete": reviewed == total,
        "critical_unresolved": [
            row["check_id"] for row in rows if row["critical"] and row["outcome"] != "passed"
        ],
        "categories": {
            key: {
                **value,
                "score_percent": percentage(value["earned_weight"], value["total_weight"]),
            }
            for key, value in sorted(categories.items())
        },
        "check_results": rows,
        "reviews_authenticated": False,
        "readiness_evaluated": False,
        "promotion_enabled": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checks", type=Path, default=ROOT / "checks")
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--reviews", required=True, type=Path)
    parser.add_argument("--tiers", type=Path)
    parser.add_argument("--service", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args(argv)
    try:
        result = score(
            checks=args.checks,
            cache_source=load_json(args.cache),
            reviews_source=load_json(args.reviews),
            scope_source={"service": args.service, "environment": args.environment},
            commit_source=args.revision,
            as_of_source=args.as_of,
            policy_source=None if args.tiers is None else load_json(args.tiers),
        )
    except (OSError, ValueError, UnicodeError, ArithmeticError, RecursionError, SchemaError):
        print("Cannot score: invalid local catalog, cache, review or policy.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result["assessment_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
