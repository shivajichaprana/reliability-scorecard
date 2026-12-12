"""Build/replay a local evidence cache and report freshness without scoring readiness."""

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

from catalog.validate import ROOT, load_json, validate_catalog
from collect import aws, repository
from collect.model import Evidence, Scope, fields, integer, revision, slug, timestamp


@dataclass(frozen=True)
class Cache:
    records: tuple[Evidence, ...]
    cached_at: datetime
    ttl_seconds: int

    @classmethod
    def build(cls, records: Sequence[Evidence], cached_at: object, ttl_seconds: object) -> Cache:
        instant = timestamp(cached_at)
        ttl = integer(ttl_seconds, 86400)
        unique: dict[tuple[str, str], Evidence] = {}
        points: dict[tuple[str, str, Scope, str | None, datetime], str] = {}
        for item in records:
            record = Evidence.parse(item.report())
            if record.exported_at > instant:
                raise ValueError("Export cannot be later than cache creation.")
            identity = (record.source, record.id)
            if identity in unique and unique[identity] != record:
                raise ValueError("Conflicting records share a source-qualified ID.")
            point = (record.source, record.key, record.scope, record.revision, record.observed_at)
            if point in points and points[point] != record.assertion:
                raise ValueError("Conflicting source assertions share a scope, key and instant.")
            points[point] = record.assertion
            unique[identity] = record
        return cls(
            tuple(sorted(unique.values(), key=lambda item: (item.source, item.id))), instant, ttl
        )

    @classmethod
    def parse(cls, source: object) -> Cache:
        row = fields(source, {"version", "cached_at", "ttl_seconds", "records"})
        if type(row["version"]) is not int or row["version"] != 1:
            raise ValueError("Cache version must be integer 1.")
        if not isinstance(row["records"], list):
            raise ValueError("Cache records must be an array.")
        return cls.build(
            [Evidence.parse(item) for item in row["records"]], row["cached_at"], row["ttl_seconds"]
        )

    def report(self) -> dict[str, object]:
        return {
            "version": 1,
            "cached_at": self.cached_at.isoformat(),
            "ttl_seconds": self.ttl_seconds,
            "records": [row.report() for row in self.records],
        }

    def lookup(
        self,
        *,
        source: str,
        key: str,
        scope: Scope,
        commit: str,
        max_age_hours: int,
        as_of: datetime,
    ) -> dict[str, object]:
        candidates = [
            row
            for row in self.records
            if row.source == source
            and row.key == key
            and row.scope == scope
            and (source != "repository" or row.revision == commit)
        ]
        # Never fall back from a newer observation to a more favorable older assertion.
        latest = max(candidates, key=lambda row: (row.observed_at, row.id), default=None)
        if self.cached_at > as_of:
            reason = "cache_from_future"
        elif as_of - self.cached_at >= timedelta(seconds=self.ttl_seconds):
            reason = "cache_expired"
        elif latest is None:
            reason = "missing"
        elif latest.observed_at > as_of or latest.exported_at > as_of:
            reason = "evidence_from_future"
        elif as_of - latest.observed_at > timedelta(hours=max_age_hours):
            reason = "observation_stale"
        else:
            reason = "fresh"
        return {"availability": reason, "evidence": None if latest is None else latest.report()}


def evaluate(
    cache: Cache,
    checks: Path,
    selected: Sequence[str],
    scope_source: object,
    commit_source: object,
    as_of_source: object,
) -> dict[str, object]:
    validation = validate_catalog(checks)
    if not validation["catalog_valid"]:
        raise ValueError("Check catalog must validate before collecting requirements.")
    scope, commit, as_of = (
        Scope.parse(scope_source),
        revision(commit_source),
        timestamp(as_of_source),
    )
    identifiers = cast(list[str], validation["check_ids"])
    requested = [slug(item) for item in selected] if selected else identifiers
    if len(requested) != len(set(requested)) or not set(requested) <= set(identifiers):
        raise ValueError("Selected check IDs must be distinct and exist in the validated catalog.")
    rows = []
    for identifier in sorted(requested):
        definition = cast(dict[str, object], load_json(checks / (identifier + ".json")))
        evidence = cast(dict[str, object], definition["evidence"])
        # JSON Schema accepts integral numbers, so normalize only after catalog validation.
        age = int(cast(int, evidence["max_age_hours"]))
        result = cache.lookup(
            source=cast(str, evidence["source"]),
            key=cast(str, evidence["key"]),
            scope=scope,
            commit=commit,
            max_age_hours=age,
            as_of=as_of,
        )
        rows.append(
            {
                "check_id": identifier,
                "source": evidence["source"],
                "key": evidence["key"],
                "max_age_hours": age,
                **result,
            }
        )
    return {
        "scope": scope.report(),
        "revision": commit,
        "as_of": as_of.isoformat(),
        "collection_complete": all(row["availability"] == "fresh" for row in rows),
        "requirements": rows,
        "cache": cache.report(),
        "readiness_evaluated": False,
        "promotion_enabled": False,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cloud-export", type=Path)
    parser.add_argument("--repository-export", type=Path)
    parser.add_argument("--cache", type=Path)
    parser.add_argument("--cached-at")
    parser.add_argument("--ttl-seconds", type=int)
    parser.add_argument("--checks", type=Path, default=ROOT / "checks")
    parser.add_argument("--check-id", action="append", default=[])
    parser.add_argument("--service", required=True)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args(argv)
    try:
        if args.cache:
            if (
                args.cloud_export
                or args.repository_export
                or args.cached_at is not None
                or args.ttl_seconds is not None
            ):
                raise ValueError("Cache replay cannot replace exports, creation time or TTL.")
            cache = Cache.parse(load_json(args.cache))
        else:
            if args.cached_at is None or not (args.cloud_export or args.repository_export):
                raise ValueError("Building a cache requires exports and an explicit creation time.")
            records = []
            if args.cloud_export:
                records.extend(aws.collect(load_json(args.cloud_export)))
            if args.repository_export:
                records.extend(repository.collect(load_json(args.repository_export)))
            cache = Cache.build(
                records, args.cached_at, args.ttl_seconds if args.ttl_seconds is not None else 300
            )
        result = evaluate(
            cache,
            args.checks,
            args.check_id,
            {"service": args.service, "environment": args.environment},
            args.revision,
            args.as_of,
        )
    except (OSError, ValueError, UnicodeError, ArithmeticError, RecursionError, SchemaError):
        print("Cannot collect evidence: invalid local input, catalog or cache.", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, sort_keys=True, allow_nan=False))
    return 0 if result["collection_complete"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
