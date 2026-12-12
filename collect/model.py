"""Strict normalized records shared by the offline source adapters and cache."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import cast

SLUG = re.compile(r"[a-z][a-z0-9-]{0,63}")
REVISION = re.compile(r"[0-9a-f]{40}")
TIME = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
ASSERTIONS = {
    "cloud": {"healthy", "unhealthy", "unknown"},
    "repository": {"success", "failure", "pending", "cancelled", "unknown"},
}


def fields(source: object, expected: set[str]) -> dict[str, object]:
    if not isinstance(source, dict) or source.keys() != expected:
        raise ValueError("Object has missing or unexpected fields.")
    return cast(dict[str, object], source)


def slug(value: object) -> str:
    if not isinstance(value, str) or SLUG.fullmatch(value) is None:
        raise ValueError("Aliases must be canonical slugs.")
    return value


def revision(value: object) -> str:
    if not isinstance(value, str) or REVISION.fullmatch(value) is None:
        raise ValueError("Revision must be an exact lowercase 40-character commit ID.")
    return value


def timestamp(value: object) -> datetime:
    if not isinstance(value, str) or TIME.fullmatch(value) is None or value.endswith("-00:00"):
        raise ValueError("Time requires seconds and a known explicit UTC offset.")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Invalid time or UTC range.") from exc


def integer(value: object, upper: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= upper:
        raise ValueError("Count must be a positive bounded integer.")
    return value


@dataclass(frozen=True)
class Scope:
    service: str
    environment: str

    @classmethod
    def parse(cls, source: object) -> Scope:
        row = fields(source, {"service", "environment"})
        return cls(slug(row["service"]), slug(row["environment"]))

    def report(self) -> dict[str, str]:
        return {"service": self.service, "environment": self.environment}


@dataclass(frozen=True)
class Evidence:
    id: str
    source: str
    key: str
    scope: Scope
    observed_at: datetime
    exported_at: datetime
    reference: str
    revision: str | None
    assertion: str

    @classmethod
    def parse(cls, source: object) -> Evidence:
        row = fields(
            source,
            {
                "id",
                "source",
                "key",
                "scope",
                "observed_at",
                "exported_at",
                "reference",
                "revision",
                "assertion",
            },
        )
        kind = row["source"]
        if not isinstance(kind, str) or kind not in ASSERTIONS:
            raise ValueError("Unsupported evidence source.")
        assertion = row["assertion"]
        if not isinstance(assertion, str) or assertion not in ASSERTIONS[kind]:
            raise ValueError("Unsupported source assertion.")
        commit = revision(row["revision"]) if kind == "repository" else None
        if kind == "cloud" and row["revision"] is not None:
            raise ValueError("Cloud records are not revision-bound.")
        observed, exported = timestamp(row["observed_at"]), timestamp(row["exported_at"])
        if observed > exported:
            raise ValueError("Observation cannot be later than export time.")
        return cls(
            slug(row["id"]),
            kind,
            slug(row["key"]),
            Scope.parse(row["scope"]),
            observed,
            exported,
            slug(row["reference"]),
            commit,
            assertion,
        )

    def report(self) -> dict[str, object]:
        return {
            "id": self.id,
            "source": self.source,
            "key": self.key,
            "scope": self.scope.report(),
            "observed_at": self.observed_at.isoformat(),
            "exported_at": self.exported_at.isoformat(),
            "reference": self.reference,
            "revision": self.revision,
            "assertion": self.assertion,
        }


def export_rows(source: object, kind: str) -> list[Evidence]:
    """Parse this project's sanitized export envelope, not a native API response."""
    expected = {"version", "scope", "exported_at", "records"}
    if kind == "repository":
        expected.add("revision")
    row = fields(source, expected)
    if type(row["version"]) is not int or row["version"] != 1:
        raise ValueError("Export version must be integer 1.")
    scope = Scope.parse(row["scope"])
    exported = timestamp(row["exported_at"])
    commit = revision(row["revision"]) if kind == "repository" else None
    if not isinstance(row["records"], list):
        raise ValueError("Export records must be an array.")
    result = []
    for item in row["records"]:
        record = fields(item, {"id", "key", "observed_at", "reference", "assertion"})
        result.append(
            Evidence.parse(
                {
                    **record,
                    "source": kind,
                    "scope": scope.report(),
                    "exported_at": exported.isoformat(),
                    "revision": commit,
                }
            )
        )
    return result
