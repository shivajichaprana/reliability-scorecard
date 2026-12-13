"""Fixed denominator, exact tiers, explicit review binding and non-authorization."""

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
from scoring.tiers import Policy, percentage
from scoring.weights import digest, score

ROOT = Path(__file__).resolve().parents[1]
SCOPE = {"service": "example-service", "environment": "sandbox"}
COMMIT = "a" * 40
Data = dict[str, Any]


@pytest.fixture
def bundle(tmp_path: Path) -> tuple[Path, Data, Data]:
    checks = tmp_path / "checks"
    checks.mkdir()
    for identifier in ("health-signal", "required-ci"):
        (checks / (identifier + ".json")).write_text(
            (ROOT / "checks" / (identifier + ".json")).read_text()
        )
    records = [
        *aws.collect(json.loads((ROOT / "examples/cloud-export.json").read_text())),
        *repository.collect(json.loads((ROOT / "examples/repository-export.json").read_text())),
    ]
    cache = cast(Data, Cache.build(records, "2026-01-02T10:00:00Z", 300).report())
    reviews: Data = {"version": 1, "scope": SCOPE, "revision": COMMIT, "reviews": []}
    for identifier, definition in load_definitions(checks).items():
        source = cast(Data, definition["evidence"])["source"]
        record = next(record for record in cache["records"] if record["source"] == source)
        reviews["reviews"].append(
            {
                "check_id": identifier,
                "verdict": "pass",
                "reviewer": "synthetic-reviewer",
                "reviewed_at": "2026-01-02T10:00:30Z",
                "definition_sha256": digest(definition),
                "evidence_sha256": digest(record),
            }
        )
    return checks, cache, reviews


def assess(bundle: tuple[Path, Data, Data], **overrides: object) -> Data:
    checks, cache, reviews = bundle
    args: dict[str, Any] = {
        "checks": checks,
        "cache_source": cache,
        "reviews_source": reviews,
        "scope_source": SCOPE,
        "commit_source": COMMIT,
        "as_of_source": "2026-01-02T10:01:00Z",
    }
    args.update(overrides)
    return cast(Data, score(**args))


def test_complete_bound_reviews_score_exact_weights_without_authorization(
    bundle: tuple[Path, Data, Data],
) -> None:
    before = copy.deepcopy(bundle)
    result = assess(bundle)
    assert result["earned_weight"] == result["total_weight"] == result["reviewed_weight"] == 5
    assert result["score_percent"] == "100.000000" and result["tier"] == "gold"
    assert result["assessment_complete"] is True and result["critical_unresolved"] == []
    assert (
        result["promotion_enabled"]
        is result["readiness_evaluated"]
        is result["reviews_authenticated"]
        is False
    )
    assert all(row["outcome"] == "passed" for row in result["check_results"])
    assert bundle == before


@pytest.mark.parametrize("verdict", ["fail", "unknown", "absent"])
def test_nonpassing_results_keep_the_full_denominator(
    bundle: tuple[Path, Data, Data], verdict: str
) -> None:
    if verdict == "absent":
        bundle[2]["reviews"] = []
    else:
        for review in bundle[2]["reviews"]:
            review["verdict"] = verdict
    result = assess(bundle)
    assert result["total_weight"] == 5 and result["earned_weight"] == 0
    assert result["score_percent"] == "0.000000" and result["tier"] == "needs-work"
    assert result["assessment_complete"] == (verdict == "fail")
    assert result["critical_unresolved"] == ["health-signal", "required-ci"]


def test_partial_review_cannot_shrink_the_denominator(bundle: tuple[Path, Data, Data]) -> None:
    bundle[2]["reviews"] = [
        review for review in bundle[2]["reviews"] if review["check_id"] == "health-signal"
    ]
    result = assess(bundle)
    assert (result["earned_weight"], result["total_weight"], result["reviewed_weight"]) == (2, 5, 2)
    assert result["score_percent"] == "40.000000" and result["assessment_complete"] is False


@pytest.mark.parametrize(
    "change,reason",
    [
        ("definition", "definition_changed"),
        ("evidence", "evidence_changed"),
        ("future", "review_from_future"),
        ("early", "review_precedes_export"),
    ],
)
def test_changed_or_mistimed_review_binding_removes_credit(
    bundle: tuple[Path, Data, Data],
    change: str,
    reason: str,
) -> None:
    if change == "definition":
        path = bundle[0] / "health-signal.json"
        definition = json.loads(path.read_text())
        definition["pass_criteria"] += " Additional reviewed requirement."
        path.write_text(json.dumps(definition))
    elif change == "evidence":
        bundle[1]["records"][0]["reference"] = "changed-reference"
    else:
        bundle[2]["reviews"][0]["reviewed_at"] = (
            "2026-01-02T10:01:00.000001Z" if change == "future" else "2026-01-02T09:59:59.999999Z"
        )
    result = assess(bundle)
    assert result["earned_weight"] == 3 and result["total_weight"] == 5
    assert result["check_results"][0]["outcome"] == "unknown"
    assert result["check_results"][0]["reason"] == reason


@pytest.mark.parametrize("instant", ["2026-01-02T10:00:00Z", "2026-01-02T10:01:00Z"])
def test_review_time_equality_is_allowed(bundle: tuple[Path, Data, Data], instant: str) -> None:
    for review in bundle[2]["reviews"]:
        review["reviewed_at"] = instant
    assert assess(bundle)["earned_weight"] == 5


@pytest.mark.parametrize(
    "source,assertion",
    [
        ("cloud", "unhealthy"),
        ("cloud", "unknown"),
        ("repository", "failure"),
        ("repository", "pending"),
        ("repository", "cancelled"),
        ("repository", "unknown"),
    ],
)
def test_fresh_nonpositive_assertions_cannot_become_reviewed_passes(
    bundle: tuple[Path, Data, Data],
    source: str,
    assertion: str,
) -> None:
    record = next(row for row in bundle[1]["records"] if row["source"] == source)
    record["assertion"] = assertion
    identifier = "health-signal" if source == "cloud" else "required-ci"
    review = next(row for row in bundle[2]["reviews"] if row["check_id"] == identifier)
    review["evidence_sha256"] = digest(record)
    result = assess(bundle)
    check = next(row for row in result["check_results"] if row["check_id"] == identifier)
    assert check["outcome"] == "unknown" and check["reason"] == "source_not_positive"
    assert check["earned_weight"] == 0 and result["assessment_complete"] is False


@pytest.mark.parametrize("case", ["expired", "future-cache", "stale", "revision", "scope"])
def test_unavailable_evidence_never_earns_credit(
    bundle: tuple[Path, Data, Data], case: str
) -> None:
    if case == "expired":
        result = assess(bundle, as_of_source="2026-01-02T10:05:00Z")
        assert result["earned_weight"] == 0
    elif case == "future-cache":
        result = assess(bundle, as_of_source="2026-01-02T09:59:59Z")
        assert result["earned_weight"] == 0
    elif case == "stale":
        bundle[1]["records"][0]["observed_at"] = "2026-01-02T08:00:00+00:00"
        result = assess(bundle)
        assert result["check_results"][0]["reason"] == "observation_stale"
    elif case == "revision":
        bundle[1]["records"][1]["revision"] = "b" * 40
        result = assess(bundle)
        assert result["check_results"][1]["reason"] == "missing"
    else:
        for record in bundle[1]["records"]:
            record["scope"] = {"service": "other-service", "environment": "sandbox"}
        result = assess(bundle)
        assert result["earned_weight"] == 0
    assert result["assessment_complete"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("verdict", True),
        ("verdict", "approved"),
        ("reviewer", "Bad Reviewer"),
        ("reviewed_at", "2026-01-02T10:00:30-00:00"),
        ("definition_sha256", "a" * 63),
        ("evidence_sha256", "G" * 64),
        ("extra", True),
    ],
)
def test_malformed_review_fields_are_rejected(
    bundle: tuple[Path, Data, Data], field: str, value: object
) -> None:
    bundle[2]["reviews"][0][field] = value
    with pytest.raises(ValueError):
        assess(bundle)


@pytest.mark.parametrize("case", ["duplicate", "unknown", "scope", "revision", "extra", "version"])
def test_review_envelope_cannot_hide_unknown_ids_or_target_changes(
    bundle: tuple[Path, Data, Data], case: str
) -> None:
    if case == "duplicate":
        bundle[2]["reviews"].append(copy.deepcopy(bundle[2]["reviews"][0]))
    elif case == "unknown":
        bundle[2]["reviews"][0]["check_id"] = "unconfigured"
    elif case == "scope":
        bundle[2]["scope"] = {"service": "other-service", "environment": "sandbox"}
    elif case == "revision":
        bundle[2]["revision"] = "b" * 40
    elif case == "version":
        bundle[2]["version"] = True
    else:
        bundle[2]["selected"] = ["health-signal"]
    with pytest.raises(ValueError):
        assess(bundle)


def test_collector_boolean_cannot_bypass_snapshot_validation(
    bundle: tuple[Path, Data, Data],
) -> None:
    bundle[1]["collection_complete"] = True
    with pytest.raises(ValueError):
        assess(bundle)


def test_integral_weights_follow_validated_schema_semantics(
    bundle: tuple[Path, Data, Data],
) -> None:
    path = bundle[0] / "health-signal.json"
    definition = json.loads(path.read_text())
    definition["weight"] = 1.0
    path.write_text(json.dumps(definition))
    bundle[2]["reviews"][0]["definition_sha256"] = digest(definition)
    result = assess(bundle)
    assert result["total_weight"] == result["earned_weight"] == 4
    assert type(result["total_weight"]) is int


@pytest.mark.parametrize(
    "earned,total,tier,display",
    [
        (0, 100, "needs-work", "0.000000"),
        (69, 100, "needs-work", "69.000000"),
        (70, 100, "bronze", "70.000000"),
        (84, 100, "bronze", "84.000000"),
        (85, 100, "silver", "85.000000"),
        (94, 100, "silver", "94.000000"),
        (95, 100, "gold", "95.000000"),
        (100, 100, "gold", "100.000000"),
        (949999999, 1000000000, "silver", "94.999999"),
    ],
)
def test_tiers_compare_exact_ratios_without_display_rounding(
    earned: int,
    total: int,
    tier: str,
    display: str,
) -> None:
    assert Policy.parse().classify(earned, total) == tier
    assert percentage(earned, total) == display


@pytest.mark.parametrize("earned,total", [(1, 0), (-1, 5), (6, 5), (True, 5), (1, False), (1.0, 5)])
def test_invalid_weight_totals_are_rejected(earned: int, total: int) -> None:
    with pytest.raises(ValueError):
        Policy.parse().classify(earned, total)
    with pytest.raises(ValueError):
        percentage(earned, total)


@pytest.mark.parametrize(
    "tiers",
    [
        [],
        [{"name": "gold", "minimum_percent": 95}],
        [{"name": "base", "minimum_percent": 0}, {"name": "base", "minimum_percent": 90}],
        [{"name": "base", "minimum_percent": 0}, {"name": "other", "minimum_percent": 0}],
        [{"name": "base", "minimum_percent": 0}, {"name": "other", "minimum_percent": 101}],
        [{"name": "base", "minimum_percent": 0}, {"name": "other", "minimum_percent": 90.0}],
        [{"name": "base", "minimum_percent": False}],
        [{"name": "Bad Name", "minimum_percent": 0}],
        [
            {"name": "base", "minimum_percent": 0},
            {"name": "high", "minimum_percent": 95},
            {"name": "lower", "minimum_percent": 90},
        ],
    ],
)
def test_malformed_tier_policies_fail(tiers: object) -> None:
    with pytest.raises(ValueError):
        Policy.parse({"version": 1, "tiers": tiers})


def test_custom_policy_and_input_order_preserve_decisions(bundle: tuple[Path, Data, Data]) -> None:
    policy = {
        "version": 1,
        "tiers": [
            {"name": "base", "minimum_percent": 0},
            {"name": "all-reviewed-pass", "minimum_percent": 100},
        ],
    }
    first = assess(bundle, policy_source=policy)
    bundle[1]["records"].reverse()
    bundle[2]["reviews"].reverse()
    assert assess(bundle, policy_source=policy) == first
    assert first["tier"] == "all-reviewed-pass"


def test_full_catalog_keeps_missing_requirements_in_denominator(
    bundle: tuple[Path, Data, Data],
) -> None:
    result = assess(bundle, checks=ROOT / "checks")
    assert result["check_count"] == 10 and result["total_weight"] == 24
    assert result["earned_weight"] == 5 and result["score_percent"] == "20.833333"
    assert result["assessment_complete"] is False and len(result["critical_unresolved"]) == 7


def test_complete_numeric_gold_does_not_authorize_a_critical_failure(
    bundle: tuple[Path, Data, Data],
) -> None:
    checks, cache, reviews = bundle
    for path in checks.glob("*.json"):
        path.unlink()
    template = json.loads((ROOT / "checks/health-signal.json").read_text())
    records = cache["records"][0]
    reviews["reviews"] = []
    for i in range(21):
        identifier = "critical-check" if i == 20 else f"check-{i}"
        definition = {**template, "id": identifier, "weight": 1 if i == 20 else 10}
        (checks / (identifier + ".json")).write_text(json.dumps(definition))
        reviews["reviews"].append(
            {
                "check_id": identifier,
                "verdict": "fail" if i == 20 else "pass",
                "reviewer": "synthetic-reviewer",
                "reviewed_at": "2026-01-02T10:00:30Z",
                "definition_sha256": digest(definition),
                "evidence_sha256": digest(records),
            }
        )
    result = assess(bundle)
    assert result["tier"] == "gold" and result["assessment_complete"] is True
    assert result["critical_unresolved"] == ["critical-check"]
    assert result["promotion_enabled"] is result["readiness_evaluated"] is False


def test_scoring_is_offline_read_only(
    bundle: tuple[Path, Data, Data], monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: object, **kwargs: object) -> None:
        raise AssertionError("Scoring attempted a side effect.")

    monkeypatch.setattr("socket.socket.connect", denied)
    monkeypatch.setattr(subprocess, "run", denied)
    monkeypatch.setattr(Path, "write_text", denied)
    assert assess(bundle)["earned_weight"] == 5


def test_cli_complete_incomplete_and_invalid_json(
    bundle: tuple[Path, Data, Data], tmp_path: Path
) -> None:
    checks, cache, reviews = bundle
    cache_path, review_path = tmp_path / "cache.json", tmp_path / "reviews.json"
    cache_path.write_text(json.dumps(cache))
    review_path.write_text(json.dumps(reviews))
    command = [
        sys.executable,
        "-m",
        "scoring.weights",
        "--cache",
        str(cache_path),
        "--reviews",
        str(review_path),
        "--service",
        "example-service",
        "--environment",
        "sandbox",
        "--revision",
        COMMIT,
        "--as-of",
        "2026-01-02T10:01:00Z",
    ]
    complete = subprocess.run(
        [*command, "--checks", str(checks)], cwd=ROOT, text=True, capture_output=True, check=False
    )
    assert complete.returncode == 0 and json.loads(complete.stdout)["score_percent"] == "100.000000"
    partial = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)
    assert partial.returncode == 1 and json.loads(partial.stdout)["score_percent"] == "20.833333"
    review_path.write_text('{"version":1,"version":1}')
    invalid = subprocess.run(command, cwd=ROOT, text=True, capture_output=True, check=False)
    assert invalid.returncode == 2 and not invalid.stdout and invalid.stderr
