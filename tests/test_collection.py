"""Offline parsing, immutable observation age, revision binding and cache replay."""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from collect import aws, repository
from collect.cache import Cache, evaluate

ROOT = Path(__file__).resolve().parents[1]
COMMIT = "a" * 40
SCOPE = {"service": "example-service", "environment": "sandbox"}
Data = dict[str, Any]


@pytest.fixture
def exports() -> tuple[Data, Data]:
    return (
        json.loads((ROOT / "examples/cloud-export.json").read_text()),
        json.loads((ROOT / "examples/repository-export.json").read_text()),
    )


def build(
    exports: tuple[Data, Data], cached: str = "2026-01-02T10:00:00Z", ttl: int = 300
) -> Cache:
    cloud, repo = exports
    return Cache.build([*aws.collect(cloud), *repository.collect(repo)], cached, ttl)


def assess(
    cache: Cache,
    *,
    instant: str = "2026-01-02T10:01:00Z",
    scope: object = SCOPE,
    commit: str = COMMIT,
    selected: tuple[str, ...] = ("health-signal", "required-ci"),
) -> Data:
    return cast(Data, evaluate(cache, ROOT / "checks", selected, scope, commit, instant))


def test_local_exports_normalize_without_mutation_or_readiness_decisions(
    exports: tuple[Data, Data],
) -> None:
    before = copy.deepcopy(exports)
    cache = build(exports)
    result = assess(cache)
    assert result["collection_complete"] is True
    assert result["readiness_evaluated"] is result["promotion_enabled"] is False
    assert [row["availability"] for row in result["requirements"]] == ["fresh", "fresh"]
    assert [row["evidence"]["assertion"] for row in result["requirements"]] == [
        "healthy",
        "success",
    ]
    assert result["requirements"][0]["evidence"]["revision"] is None
    assert result["requirements"][1]["evidence"]["revision"] == COMMIT
    assert exports == before
    assert Cache.parse(cache.report()) == cache


@pytest.mark.parametrize("source", ["cloud", "repository"])
@pytest.mark.parametrize(
    "field,value",
    [("version", True), ("version", 1.0), ("version", 2), ("records", {}), ("extra", 1)],
)
def test_export_envelopes_reject_invalid_versions_shapes_and_extras(
    exports: tuple[Data, Data],
    source: str,
    field: str,
    value: object,
) -> None:
    data = exports[0 if source == "cloud" else 1]
    data[field] = value
    with pytest.raises(ValueError):
        (aws.collect if source == "cloud" else repository.collect)(data)


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "Bad Id"),
        ("key", "health-signal\n"),
        ("reference", "*"),
        ("assertion", True),
        ("assertion", "passed"),
        ("observed_at", "2026-01-02T09:59:45"),
        ("observed_at", "2026-01-02T09:59:45-00:00"),
        ("observed_at", "0001-01-01T00:00:00+01:00"),
        ("observed_at", "2026-01-02T09:59:45.1234567Z"),
        ("observed_at", "2026-01-02T10:00:00.000001Z"),
        ("credentials", "synthetic-placeholder"),
    ],
)
def test_cloud_records_are_strict_and_cannot_postdate_export(
    exports: tuple[Data, Data],
    field: str,
    value: object,
) -> None:
    exports[0]["records"][0][field] = value
    with pytest.raises(ValueError):
        aws.collect(exports[0])


@pytest.mark.parametrize("commit", ["main", "A" * 40, "a" * 39, None, True])
def test_repository_revision_requires_a_complete_canonical_commit(
    exports: tuple[Data, Data],
    commit: object,
) -> None:
    exports[1]["revision"] = commit
    with pytest.raises(ValueError):
        repository.collect(exports[1])


def test_cloud_cannot_claim_repository_revision(exports: tuple[Data, Data]) -> None:
    exports[0]["revision"] = COMMIT
    with pytest.raises(ValueError):
        aws.collect(exports[0])


@pytest.mark.parametrize(
    "scope",
    [
        {"service": "other-service", "environment": "sandbox"},
        {"service": "example-service", "environment": "staging"},
    ],
)
def test_other_scope_cannot_supply_requested_evidence(
    exports: tuple[Data, Data], scope: object
) -> None:
    result = assess(build(exports), scope=scope)
    assert result["collection_complete"] is False
    assert all(row["availability"] == "missing" for row in result["requirements"])


def test_repository_evidence_is_bound_to_requested_revision(exports: tuple[Data, Data]) -> None:
    result = assess(build(exports), commit="b" * 40)
    assert result["collection_complete"] is False
    assert [row["availability"] for row in result["requirements"]] == ["fresh", "missing"]


@pytest.mark.parametrize(
    "instant,expected",
    [
        ("2026-01-02T10:04:59.999999Z", "fresh"),
        ("2026-01-02T10:05:00Z", "cache_expired"),
        ("2026-01-02T09:59:59Z", "cache_from_future"),
    ],
)
def test_cache_ttl_deadline_and_future_creation_are_fail_closed(
    exports: tuple[Data, Data],
    instant: str,
    expected: str,
) -> None:
    result = assess(build(exports), instant=instant)
    assert all(row["availability"] == expected for row in result["requirements"])
    assert result["collection_complete"] == (expected == "fresh")


@pytest.mark.parametrize(
    "observed,expected",
    [("2026-01-02T09:00:00Z", "fresh"), ("2026-01-02T08:59:59.999999Z", "observation_stale")],
)
def test_observation_age_is_inclusive_at_its_limit(
    exports: tuple[Data, Data],
    observed: str,
    expected: str,
) -> None:
    exports[0]["records"][0]["observed_at"] = observed
    result = assess(build(exports), instant="2026-01-02T10:00:00Z", selected=("health-signal",))
    assert result["requirements"][0]["availability"] == expected


def test_rebuilding_cache_does_not_refresh_old_observation() -> None:
    # A new cache time changes TTL only; observation age still comes from the export.
    cloud: Data = json.loads((ROOT / "examples/cloud-export.json").read_text())
    rows = aws.collect(cloud)
    result = assess(
        Cache.build(rows, "2026-01-02T12:00:00Z", 300),
        instant="2026-01-02T12:00:00Z",
        selected=("health-signal",),
    )
    assert result["requirements"][0]["availability"] == "observation_stale"
    assert result["requirements"][0]["evidence"]["observed_at"] == "2026-01-02T09:59:45+00:00"


@pytest.mark.parametrize("ttl", [0, 86401, True, 1.5, "300"])
def test_cache_ttl_is_a_bounded_integer(exports: tuple[Data, Data], ttl: object) -> None:
    with pytest.raises(ValueError):
        Cache.build(aws.collect(exports[0]), "2026-01-02T10:00:00Z", ttl)


def test_export_cannot_be_newer_than_cache_creation(exports: tuple[Data, Data]) -> None:
    with pytest.raises(ValueError, match="later than cache"):
        build(exports, cached="2026-01-02T09:59:59Z")


def test_normalized_replays_collapse_and_conflicting_ids_fail(exports: tuple[Data, Data]) -> None:
    original = aws.collect(exports[0])
    replay = copy.deepcopy(exports[0])
    replay["exported_at"] = "2026-01-02T15:30:00+05:30"
    replay["records"][0]["observed_at"] = "2026-01-02T15:29:45+05:30"
    cache = Cache.build([*original, *aws.collect(replay)], "2026-01-02T10:00:00Z", 300)
    assert len(cache.records) == 1
    replay["records"][0]["assertion"] = "unhealthy"
    with pytest.raises(ValueError, match="source-qualified ID"):
        Cache.build([*original, *aws.collect(replay)], "2026-01-02T10:00:00Z", 300)


def test_conflicting_coincident_assertions_fail_even_with_other_ids(
    exports: tuple[Data, Data],
) -> None:
    other = copy.deepcopy(exports[0])
    other["records"][0].update(id="other-id", assertion="unhealthy")
    with pytest.raises(ValueError, match="scope, key and instant"):
        Cache.build([*aws.collect(exports[0]), *aws.collect(other)], "2026-01-02T10:00:00Z", 300)


def test_newer_unhealthy_observation_does_not_fall_back_to_healthy(
    exports: tuple[Data, Data],
) -> None:
    newer = {
        **exports[0]["records"][0],
        "id": "newer",
        "observed_at": "2026-01-02T10:00:00Z",
        "assertion": "unhealthy",
    }
    exports[0]["records"].append(newer)
    result = assess(build(exports), selected=("health-signal",))
    assert result["requirements"][0]["evidence"]["assertion"] == "unhealthy"
    assert result["collection_complete"] is True  # Fresh evidence is not a readiness pass.
    assert result["readiness_evaluated"] is result["promotion_enabled"] is False


@pytest.mark.parametrize("assertion", ["failure", "pending", "cancelled", "unknown"])
def test_fresh_repository_assertions_are_preserved_without_readiness_evaluation(
    exports: tuple[Data, Data],
    assertion: str,
) -> None:
    exports[1]["records"][0]["assertion"] = assertion
    result = assess(build(exports), selected=("required-ci",))
    assert result["collection_complete"] is True
    assert result["requirements"][0]["evidence"]["assertion"] == assertion
    assert result["readiness_evaluated"] is result["promotion_enabled"] is False


def test_unimplemented_manual_sources_remain_missing(exports: tuple[Data, Data]) -> None:
    result = assess(build(exports), selected=("service-owner",))
    assert result["collection_complete"] is False
    assert result["requirements"][0]["availability"] == "missing"


@pytest.mark.parametrize("selected", [("not-a-check",), ("health-signal", "health-signal")])
def test_unknown_duplicate_requests_are_rejected(
    exports: tuple[Data, Data], selected: tuple[str, ...]
) -> None:
    with pytest.raises(ValueError):
        assess(build(exports), selected=selected)


def test_cache_snapshot_cannot_smuggle_fields_or_bad_records(exports: tuple[Data, Data]) -> None:
    source = build(exports).report()
    with pytest.raises(ValueError):
        Cache.parse({**source, "fresh": True})
    rows = cast(list[Data], source["records"])
    rows[0]["revision"] = COMMIT
    with pytest.raises(ValueError):
        Cache.parse(source)


def test_cli_build_replay_expiry_and_invalid_inputs(tmp_path: Path) -> None:
    common = [
        "--service",
        "example-service",
        "--environment",
        "sandbox",
        "--revision",
        COMMIT,
        "--check-id",
        "health-signal",
        "--check-id",
        "required-ci",
    ]
    command = [sys.executable, "-m", "collect.cache"]
    source = [
        "--cloud-export",
        "examples/cloud-export.json",
        "--repository-export",
        "examples/repository-export.json",
        "--cached-at",
        "2026-01-02T10:00:00Z",
    ]
    built = subprocess.run(
        [*command, *source, *common, "--as-of", "2026-01-02T10:01:00Z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert built.returncode == 0 and not built.stderr
    snapshot = tmp_path / "cache.json"
    snapshot.write_text(json.dumps(json.loads(built.stdout)["cache"]))
    for instant, code in [("2026-01-02T10:04:00Z", 0), ("2026-01-02T10:05:00Z", 1)]:
        replay = subprocess.run(
            [*command, "--cache", str(snapshot), *common, "--as-of", instant],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert replay.returncode == code
        assert json.loads(replay.stdout)["collection_complete"] == (code == 0)
    invalid = subprocess.run(
        [
            *command,
            "--cache",
            str(snapshot),
            *common,
            "--as-of",
            "2026-01-02T10:01:00Z",
            "--cached-at",
            "",
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2 and not invalid.stdout
    snapshot.write_text('{"version":1,"version":1}')
    invalid = subprocess.run(
        [*command, "--cache", str(snapshot), *common, "--as-of", "2026-01-02T10:01:00Z"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert invalid.returncode == 2 and not invalid.stdout


def test_api_has_no_network_subprocess_or_filesystem_writes(
    exports: tuple[Data, Data],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def denied(*args: object, **kwargs: object) -> None:
        raise AssertionError("Offline collection attempted a side effect.")

    monkeypatch.setattr("socket.socket.connect", denied)
    monkeypatch.setattr(subprocess, "run", denied)
    monkeypatch.setattr(Path, "write_text", denied)
    assert assess(build(exports))["collection_complete"] is True


def test_default_catalog_reports_unavailable_requirements(exports: tuple[Data, Data]) -> None:
    result = assess(build(exports), selected=())
    assert len(result["requirements"]) == 10
    assert result["collection_complete"] is False
    assert sum(row["availability"] == "fresh" for row in result["requirements"]) == 2
    assert sum(row["availability"] == "missing" for row in result["requirements"]) == 8


def test_source_qualified_ids_do_not_collide_between_adapters(exports: tuple[Data, Data]) -> None:
    exports[1]["records"][0]["id"] = exports[0]["records"][0]["id"]
    cache = build(exports)
    assert len(cache.records) == 2 and assess(cache)["collection_complete"] is True


def test_empty_exports_do_not_become_complete_collection(exports: tuple[Data, Data]) -> None:
    exports[0]["records"] = []
    exports[1]["records"] = []
    result = assess(build(exports))
    assert result["collection_complete"] is False
    assert all(row["availability"] == "missing" for row in result["requirements"])
