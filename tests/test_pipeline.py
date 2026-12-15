"""Cross-layer contracts from source exports through raw-input advisory gates."""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from catalog.validate import load_definitions
from collect import aws, repository
from collect.cache import Cache
from collect.cache import evaluate as collect
from gates.evaluate import evaluate as gate
from scoring.tiers import Policy
from scoring.weights import digest, score

ROOT = Path(__file__).resolve().parents[1]
SCOPE = {"service": "example-service", "environment": "sandbox"}
COMMIT = "a" * 40
Data = dict[str, Any]


@pytest.fixture
def pipeline(tmp_path: Path) -> Data:
    checks = tmp_path / "checks"
    checks.mkdir()
    for identifier in ("health-signal", "required-ci"):
        (checks / f"{identifier}.json").write_bytes(
            (ROOT / "checks" / f"{identifier}.json").read_bytes()
        )
    return {
        "checks": checks,
        "cloud": json.loads((ROOT / "examples/cloud-export.json").read_text()),
        "repository": json.loads((ROOT / "examples/repository-export.json").read_text()),
    }


def build(pipeline: Data) -> Data:
    records = aws.collect(pipeline["cloud"]) + repository.collect(pipeline["repository"])
    return cast(Data, Cache.build(records, "2026-01-02T10:00:00Z", 300).report())


def bind(pipeline: Data, cache: Data) -> Data:
    definitions = load_definitions(pipeline["checks"])
    reviews = []
    for identifier, definition in sorted(definitions.items()):
        contract = cast(Data, definition["evidence"])
        row = next(row for row in cache["records"] if row["key"] == contract["key"])
        reviews.append(
            {
                "check_id": identifier,
                "verdict": "pass",
                "reviewer": "synthetic-reviewer",
                "reviewed_at": "2026-01-02T10:00:30Z",
                "definition_sha256": digest(definition),
                "evidence_sha256": digest(row),
            }
        )
    return {"version": 1, "scope": SCOPE, "revision": COMMIT, "reviews": reviews}


def assess(pipeline: Data, cache: Data, reviews: Data, as_of: str = "2026-01-02T10:01:00Z") -> Data:
    return {
        "checks": pipeline["checks"],
        "cache_source": cache,
        "reviews_source": reviews,
        "scope_source": SCOPE,
        "commit_source": COMMIT,
        "as_of_source": as_of,
    }


def policy(pipeline: Data) -> Data:
    return {
        "version": 1,
        "catalog_sha256": digest(load_definitions(pipeline["checks"])),
        "tier_policy_sha256": digest(Policy.parse().report()),
        "minimum_tier": "gold",
    }


def evaluate(arguments: Data, pinned: Data) -> Data:
    return cast(
        Data,
        gate(
            **arguments,
            gate_policy_source=pinned,
            exemptions_source={"version": 1, "exemptions": []},
        ),
    )


def test_export_chain_normalizes_equivalent_offsets_without_breaking_reviews(
    pipeline: Data,
) -> None:
    original = copy.deepcopy(pipeline)
    cache = build(pipeline)
    reviews = bind(pipeline, cache)
    for source in (pipeline["cloud"], pipeline["repository"]):
        source["exported_at"] = "2026-01-02T15:30:00+05:30"
        for row in source["records"]:
            row["observed_at"] = (
                row["observed_at"].replace("09:59:", "15:29:").replace("Z", "+05:30")
            )
    equivalent = build(pipeline)
    assert equivalent == cache
    arguments = assess(pipeline, equivalent, reviews)
    snapshot = copy.deepcopy(arguments)
    assert score(**arguments)["earned_weight"] == 5
    result = evaluate(arguments, policy(pipeline))
    assert result["policy_satisfied"] is True and result["execution_enabled"] is False
    assert arguments == snapshot
    assert original["cloud"]["exported_at"] == "2026-01-02T10:00:00Z"


@pytest.mark.parametrize("assertion", ["unhealthy", "unknown"])
@pytest.mark.parametrize("rebind", [False, True])
def test_newer_cloud_observation_never_reuses_an_older_pass(
    pipeline: Data, assertion: str, rebind: bool
) -> None:
    cache = build(pipeline)
    reviews = bind(pipeline, cache)
    record = copy.deepcopy(pipeline["cloud"]["records"][0])
    record.update(id="newer-health", observed_at="2026-01-02T09:59:50Z", assertion=assertion)
    pipeline["cloud"]["records"].append(record)
    new_cache = build(pipeline)
    if rebind:
        # Bind to the newer observation explicitly, still with a claimed pass.
        latest = next(row for row in new_cache["records"] if row["id"] == "newer-health")
        reviews["reviews"][0]["evidence_sha256"] = digest(latest)
    arguments = assess(pipeline, new_cache, reviews)
    collected = collect(
        Cache.parse(new_cache), pipeline["checks"], [], SCOPE, COMMIT, arguments["as_of_source"]
    )
    assert collected["collection_complete"] is True
    scored = score(**arguments)
    assert scored["earned_weight"] == 3 and scored["total_weight"] == 5
    assert scored["assessment_complete"] is False
    assert evaluate(arguments, policy(pipeline))["policy_satisfied"] is False


@pytest.mark.parametrize("field", ["reference", "id", "observed_at"])
def test_export_metadata_change_invalidates_downstream_bound_review(
    pipeline: Data, field: str
) -> None:
    reviews = bind(pipeline, build(pipeline))
    pipeline["cloud"]["records"][0][field] = {
        "reference": "replacement-export",
        "id": "replacement-health",
        "observed_at": "2026-01-02T09:59:46Z",
    }[field]
    arguments = assess(pipeline, build(pipeline), reviews)
    result = score(**arguments)
    assert result["earned_weight"] == 3
    assert cast(list[Data], result["check_results"])[0]["reason"] == "evidence_changed"
    assert evaluate(arguments, policy(pipeline))["gate_status"] == "blocked"


@pytest.mark.parametrize(
    "field,value", [("weight", 4), ("critical", False), ("title", "Changed health")]
)
def test_rebound_reviews_cannot_hide_catalog_drift_from_gate(
    pipeline: Data, field: str, value: object
) -> None:
    pinned = policy(pipeline)
    path = pipeline["checks"] / "health-signal.json"
    definition = json.loads(path.read_text())
    definition[field] = value
    path.write_text(json.dumps(definition))
    cache = build(pipeline)
    arguments = assess(pipeline, cache, bind(pipeline, cache))
    assert score(**arguments)["score_percent"] == "100.000000"
    result = evaluate(arguments, pinned)
    assert result["policy_satisfied"] is False
    assert any(row["code"] == "catalog_mismatch" for row in result["blockers"])


@pytest.mark.parametrize("as_of,weight", [("2026-01-02T10:04:59Z", 5), ("2026-01-02T10:05:00Z", 0)])
def test_cache_ttl_boundary_agrees_across_collection_score_and_gate(
    pipeline: Data, as_of: str, weight: int
) -> None:
    cache = build(pipeline)
    arguments = assess(pipeline, cache, bind(pipeline, cache), as_of)
    collected = collect(Cache.parse(cache), pipeline["checks"], [], SCOPE, COMMIT, as_of)
    result = evaluate(arguments, policy(pipeline))
    assert collected["collection_complete"] is (weight == 5)
    assert score(**arguments)["earned_weight"] == weight
    assert result["assessment"] == score(**arguments)
    assert result["policy_satisfied"] is (weight == 5)
    assert result["promotion_enabled"] is False


def test_shipped_cli_pipeline_contract() -> None:
    result = subprocess.run(
        [sys.executable, "tests/check_examples.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "blocked gates verified" in result.stdout
