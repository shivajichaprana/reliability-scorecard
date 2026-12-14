"""Advisory gates recompute inputs and never waive missing evidence or critical failures."""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from catalog.validate import load_definitions
from gates.evaluate import evaluate
from scoring.tiers import Policy
from scoring.weights import digest, score

ROOT = Path(__file__).resolve().parents[1]
SCOPE = {"service": "example-service", "environment": "sandbox"}
COMMIT = "a" * 40
Data = dict[str, Any]


def policy_for(checks: Path, minimum: str = "gold") -> Data:
    return {
        "version": 1,
        "catalog_sha256": digest(load_definitions(checks)),
        "tier_policy_sha256": digest(Policy.parse().report()),
        "minimum_tier": minimum,
    }


@pytest.fixture
def inputs(tmp_path: Path) -> Data:
    checks = tmp_path / "checks"
    checks.mkdir()
    for identifier in ("health-signal", "required-ci"):
        (checks / (identifier + ".json")).write_text(
            (ROOT / "checks" / (identifier + ".json")).read_text()
        )
    return {
        "checks": checks,
        "cache_source": json.loads((ROOT / "examples/scoring-cache.json").read_text()),
        "reviews_source": json.loads((ROOT / "examples/scoring-reviews.json").read_text()),
        "scope_source": SCOPE,
        "commit_source": COMMIT,
        "as_of_source": "2026-01-02T10:01:00Z",
        "gate_policy_source": policy_for(checks),
        "exemptions_source": {"version": 1, "exemptions": []},
    }


def gate(inputs: Data) -> Data:
    return cast(Data, evaluate(**inputs))


def assessment(inputs: Data) -> Data:
    return cast(
        Data,
        score(
            **{
                key: value
                for key, value in inputs.items()
                if key not in {"gate_policy_source", "exemptions_source", "tier_policy_source"}
            },
            policy_source=inputs.get("tier_policy_source"),
        ),
    )


def bind_review(inputs: Data, identifier: str) -> None:
    definition = load_definitions(inputs["checks"])[identifier]
    source = cast(Data, definition["evidence"])["source"]
    record = next(row for row in inputs["cache_source"]["records"] if row["source"] == source)
    review = next(
        row for row in inputs["reviews_source"]["reviews"] if row["check_id"] == identifier
    )
    review.update(definition_sha256=digest(definition), evidence_sha256=digest(record))


def exemption_for(inputs: Data, identifier: str = "health-signal") -> Data:
    result = assessment(inputs)
    row = next(row for row in result["check_results"] if row["check_id"] == identifier)
    return {
        "id": "synthetic-exception",
        "check_id": identifier,
        "scope": SCOPE,
        "revision": COMMIT,
        "catalog_sha256": result["catalog_sha256"],
        "tier_policy_sha256": result["policy_sha256"],
        "definition_sha256": row["definition_sha256"],
        "evidence_sha256": row["evidence_sha256"] or "0" * 64,
        "review_sha256": digest(row["review"]),
        "approved_by": "synthetic-approver",
        "approved_at": "2026-01-02T10:00:45Z",
        "expires_at": "2026-01-02T10:03:00Z",
        "reason": "Synthetic bounded acceptance of a known noncritical failure.",
    }


@pytest.fixture
def failure(inputs: Data) -> Data:
    path = inputs["checks"] / "health-signal.json"
    definition = json.loads(path.read_text())
    definition.update(critical=False, weight=1)
    path.write_text(json.dumps(definition))
    inputs["reviews_source"]["reviews"][0]["verdict"] = "fail"
    bind_review(inputs, "health-signal")
    inputs["gate_policy_source"] = policy_for(inputs["checks"], "bronze")
    inputs["exemptions_source"]["exemptions"] = [exemption_for(inputs)]
    return inputs


def codes(report: Data) -> set[str]:
    return {item["code"] for item in report["blockers"]}


def test_complete_model_is_advisory_without_side_effect_authorization(inputs: Data) -> None:
    original = copy.deepcopy(inputs)
    result = gate(inputs)
    assert result["gate_status"] == "satisfied" and result["policy_satisfied"] is True
    assert not result["blockers"] and result["decision_mode"] == "advisory_only"
    assert result["execution_enabled"] is result["promotion_enabled"] is False
    assert result["exemptions_authenticated"] is result["reviews_authenticated"] is False
    assert inputs == original


def test_bound_noncritical_exemption_does_not_add_weight_or_change_tier(failure: Data) -> None:
    result = gate(failure)
    assert result["policy_satisfied"] is True
    assert result["exemptions"][0]["disposition"] == "applied"
    assert result["assessment"]["score_percent"] == "75.000000"
    assert result["assessment"]["earned_weight"] == 3 and result["assessment"]["total_weight"] == 4
    assert result["assessment"]["check_results"][0]["outcome"] == "failed"


def test_exemption_cannot_waive_minimum_tier(failure: Data) -> None:
    failure["gate_policy_source"]["minimum_tier"] = "gold"
    result = gate(failure)
    assert result["exemptions"][0]["disposition"] == "applied"
    assert codes(result) == {"minimum_tier_not_met"} and result["policy_satisfied"] is False


@pytest.mark.parametrize(
    "mode",
    [
        "missing",
        "stale",
        "expired",
        "future-cache",
        "wrong-scope",
        "wrong-revision",
        "no-review",
        "unknown-review",
        "unknown-source",
    ],
)
def test_exemptions_cannot_bypass_unavailable_or_unresolved_inputs(
    failure: Data, mode: str
) -> None:
    if mode == "missing":
        failure["cache_source"]["records"] = failure["cache_source"]["records"][1:]
    elif mode == "stale":
        failure["cache_source"]["records"][0]["observed_at"] = "2026-01-02T08:00:00+00:00"
    elif mode == "expired":
        failure["as_of_source"] = "2026-01-02T10:05:00Z"
    elif mode == "future-cache":
        failure["as_of_source"] = "2026-01-02T09:59:59Z"
    elif mode == "wrong-scope":
        failure["cache_source"]["records"][0]["scope"] = {
            "service": "other-service",
            "environment": "sandbox",
        }
    elif mode == "wrong-revision":
        failure["cache_source"]["records"][1]["revision"] = "b" * 40
    elif mode == "no-review":
        failure["reviews_source"]["reviews"] = failure["reviews_source"]["reviews"][1:]
    elif mode == "unknown-review":
        failure["reviews_source"]["reviews"][0]["verdict"] = "unknown"
    else:
        failure["cache_source"]["records"][0]["assertion"] = "unknown"
        bind_review(failure, "health-signal")
    failure["exemptions_source"]["exemptions"] = [exemption_for(failure)]
    result = gate(failure)
    assert result["policy_satisfied"] is False
    assert codes(result) & {"evidence_unavailable", "evidence_unresolved", "review_unresolved"}
    if mode == "wrong-revision":
        # The health waiver remains valid, but cannot conceal missing CI evidence.
        assert result["exemptions"][0]["disposition"] == "applied"
        assert any(
            item["check_id"] == "required-ci" and item["code"] == "evidence_unavailable"
            for item in result["blockers"]
        )
    else:
        assert all(row["disposition"] != "applied" for row in result["exemptions"])


def test_exemption_cannot_waive_a_critical_failure(inputs: Data) -> None:
    inputs["reviews_source"]["reviews"][0]["verdict"] = "fail"
    inputs["gate_policy_source"]["minimum_tier"] = "needs-work"
    inputs["exemptions_source"]["exemptions"] = [exemption_for(inputs)]
    result = gate(inputs)
    assert codes(result) == {"critical_failed"}
    assert result["exemptions"][0]["reason"] == "critical_failure_not_exemptible"


@pytest.mark.parametrize(
    "field,value,reason",
    [
        ("scope", {"service": "other-service", "environment": "sandbox"}, "scope_mismatch"),
        ("revision", "b" * 40, "revision_mismatch"),
        ("catalog_sha256", "0" * 64, "catalog_sha256_mismatch"),
        ("tier_policy_sha256", "0" * 64, "tier_policy_sha256_mismatch"),
        ("definition_sha256", "0" * 64, "definition_mismatch"),
        ("evidence_sha256", "0" * 64, "evidence_mismatch"),
        ("review_sha256", "0" * 64, "review_mismatch"),
        ("approved_at", "2026-01-02T10:00:29.999999Z", "approval_precedes_review"),
        ("approved_at", "2026-01-02T10:01:00.000001Z", "not_yet_active"),
        ("expires_at", "2026-01-02T10:01:00Z", "expired"),
    ],
)
def test_out_of_scope_stale_or_expired_exemptions_do_not_apply(
    failure: Data, field: str, value: object, reason: str
) -> None:
    failure["exemptions_source"]["exemptions"][0][field] = value
    result = gate(failure)
    assert result["policy_satisfied"] is False and "check_failed" in codes(result)
    assert result["exemptions"][0]["reason"] == reason


@pytest.mark.parametrize(
    "field,value",
    [
        ("approved_at", "2026-01-02T10:01:00Z"),
        ("approved_at", "2026-01-02T10:00:30Z"),
        ("expires_at", "2026-01-02T10:01:00.000001Z"),
    ],
)
def test_active_interval_and_review_equality_boundaries(
    failure: Data, field: str, value: str
) -> None:
    failure["exemptions_source"]["exemptions"][0][field] = value
    assert gate(failure)["policy_satisfied"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("reason", " "),
        ("reason", True),
        ("reason", "x" * 1025),
        ("approved_by", "Bad Name"),
        ("id", ""),
        ("revision", "main"),
        ("review_sha256", "g" * 64),
        ("approved_at", "2026-01-02T10:00:45-00:00"),
        ("expires_at", "2026-01-02T10:00:45Z"),
        ("expires_at", "2026-01-01T10:00:45Z"),
        ("expires_at", "2026-01-09T10:00:45.000001Z"),
        ("extra", True),
    ],
)
def test_malformed_exemptions_reject_input(failure: Data, field: str, value: object) -> None:
    failure["exemptions_source"]["exemptions"][0][field] = value
    with pytest.raises(ValueError):
        gate(failure)


def test_seven_day_validity_cap_is_inclusive(failure: Data) -> None:
    failure["exemptions_source"]["exemptions"][0]["expires_at"] = "2026-01-09T10:00:45Z"
    assert gate(failure)["policy_satisfied"] is True


def test_duplicate_exemption_ids_reject_even_identical_replays(failure: Data) -> None:
    failure["exemptions_source"]["exemptions"] *= 2
    with pytest.raises(ValueError, match="Duplicate exemption"):
        gate(failure)


def test_multiple_applicable_entries_do_not_choose_an_arbitrary_waiver(failure: Data) -> None:
    second = copy.deepcopy(failure["exemptions_source"]["exemptions"][0])
    second["id"] = "second-acceptance"
    failure["exemptions_source"]["exemptions"].append(second)
    result = gate(failure)
    assert result["policy_satisfied"] is False and "ambiguous_active_exemptions" in codes(result)
    assert all(item["reason"] == "ambiguous_active_exemptions" for item in result["exemptions"])


def test_different_target_entry_is_audited_without_hiding_one_valid_entry(failure: Data) -> None:
    second = copy.deepcopy(failure["exemptions_source"]["exemptions"][0])
    second.update(id="other-target", revision="b" * 40)
    failure["exemptions_source"]["exemptions"].insert(0, second)
    first = gate(failure)
    failure["exemptions_source"]["exemptions"].reverse()
    assert gate(failure) == first and first["policy_satisfied"] is True
    assert sum(row["disposition"] == "applied" for row in first["exemptions"]) == 1


@pytest.mark.parametrize("field", ["catalog_sha256", "tier_policy_sha256"])
def test_expected_context_fingerprints_block_drift(inputs: Data, field: str) -> None:
    inputs["gate_policy_source"][field] = "0" * 64
    result = gate(inputs)
    assert result["policy_satisfied"] is False
    assert ("catalog_mismatch" if field == "catalog_sha256" else "tier_policy_mismatch") in codes(
        result
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", True),
        ("minimum_tier", "not-configured"),
        ("catalog_sha256", "bad"),
        ("extra", True),
    ],
)
def test_bad_gate_policy_is_a_configuration_error(inputs: Data, field: str, value: object) -> None:
    inputs["gate_policy_source"][field] = value
    with pytest.raises(ValueError):
        gate(inputs)


def test_failed_review_change_invalidates_previous_exception(failure: Data) -> None:
    failure["reviews_source"]["reviews"][0]["reviewer"] = "another-reviewer"
    result = gate(failure)
    assert (
        result["policy_satisfied"] is False
        and result["exemptions"][0]["reason"] == "review_mismatch"
    )


def test_replay_recomputes_cache_expiry_instead_of_reusing_a_previous_allow(failure: Data) -> None:
    assert gate(failure)["policy_satisfied"] is True
    failure["as_of_source"] = "2026-01-02T10:05:00Z"
    result = gate(failure)
    assert result["policy_satisfied"] is False and "evidence_unavailable" in codes(result)


def test_edited_collector_flags_cannot_replace_raw_snapshot_validation(inputs: Data) -> None:
    inputs["cache_source"]["policy_satisfied"] = True
    with pytest.raises(ValueError):
        gate(inputs)


def test_numeric_gold_still_blocks_critical_failure(inputs: Data) -> None:
    checks = inputs["checks"]
    for path in checks.glob("*.json"):
        path.unlink()
    template = json.loads((ROOT / "checks/health-signal.json").read_text())
    record = inputs["cache_source"]["records"][0]
    inputs["reviews_source"]["reviews"] = []
    for i in range(21):
        identifier = "critical-check" if i == 20 else f"check-{i}"
        definition = {
            **template,
            "id": identifier,
            "critical": i == 20,
            "weight": 1 if i == 20 else 10,
        }
        (checks / (identifier + ".json")).write_text(json.dumps(definition))
        inputs["reviews_source"]["reviews"].append(
            {
                "check_id": identifier,
                "verdict": "fail" if i == 20 else "pass",
                "reviewer": "synthetic-reviewer",
                "reviewed_at": "2026-01-02T10:00:30Z",
                "definition_sha256": digest(definition),
                "evidence_sha256": digest(record),
            }
        )
    inputs["gate_policy_source"] = policy_for(checks)
    result = gate(inputs)
    assert result["assessment"]["tier"] == "gold" and codes(result) == {"critical_failed"}
    assert result["policy_satisfied"] is False


def test_local_evaluation_has_no_network_process_or_write_effects(
    inputs: Data, monkeypatch: pytest.MonkeyPatch
) -> None:
    def denied(*args: object, **kwargs: object) -> None:
        raise AssertionError("Gate attempted a side effect.")

    monkeypatch.setattr("socket.socket.connect", denied)
    monkeypatch.setattr(subprocess, "run", denied)
    monkeypatch.setattr(Path, "write_text", denied)
    assert gate(inputs)["policy_satisfied"] is True


def test_cli_satisfied_blocked_and_strict_json_subset(inputs: Data, tmp_path: Path) -> None:
    paths = {}
    for key, name in [
        ("cache_source", "cache.json"),
        ("reviews_source", "reviews.json"),
        ("gate_policy_source", "policy.json"),
    ]:
        path = tmp_path / name
        path.write_text(json.dumps(inputs[key]))
        paths[key] = path
    common = [
        sys.executable,
        "-m",
        "gates.evaluate",
        "--cache",
        str(paths["cache_source"]),
        "--reviews",
        str(paths["reviews_source"]),
        "--service",
        "example-service",
        "--environment",
        "sandbox",
        "--revision",
        COMMIT,
        "--as-of",
        "2026-01-02T10:01:00Z",
    ]
    satisfied = subprocess.run(
        [
            *common,
            "--checks",
            str(inputs["checks"]),
            "--gate-policy",
            str(paths["gate_policy_source"]),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert satisfied.returncode == 0 and json.loads(satisfied.stdout)["promotion_enabled"] is False
    blocked = subprocess.run(common, cwd=ROOT, capture_output=True, text=True, check=False)
    assert blocked.returncode == 1 and json.loads(blocked.stdout)["gate_status"] == "blocked"
    path = tmp_path / "exemptions.yaml"
    for content in ("version: 1\nexemptions: []\n", '{"version":1,"version":1}'):
        path.write_text(content)
        invalid = subprocess.run(
            [*common, "--exemptions", str(path)],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        assert invalid.returncode == 2 and not invalid.stdout and invalid.stderr


@pytest.mark.parametrize("assertion", ["pending", "cancelled", "unknown"])
def test_unresolved_repository_assertions_cannot_be_exempted(inputs: Data, assertion: str) -> None:
    path = inputs["checks"] / "required-ci.json"
    definition = json.loads(path.read_text())
    definition["critical"] = False
    path.write_text(json.dumps(definition))
    inputs["cache_source"]["records"][1]["assertion"] = assertion
    inputs["reviews_source"]["reviews"][1]["verdict"] = "fail"
    bind_review(inputs, "required-ci")
    inputs["gate_policy_source"] = policy_for(inputs["checks"], "needs-work")
    inputs["exemptions_source"]["exemptions"] = [exemption_for(inputs, "required-ci")]
    result = gate(inputs)
    assert result["policy_satisfied"] is False and "evidence_unresolved" in codes(result)
    assert result["exemptions"][0]["disposition"] == "ignored"


def test_unknown_exemption_check_is_invalid_even_for_another_target(failure: Data) -> None:
    failure["exemptions_source"]["exemptions"][0].update(
        check_id="not-configured", revision="b" * 40
    )
    with pytest.raises(ValueError, match="configured checks"):
        gate(failure)


@pytest.mark.parametrize(
    "source",
    [
        {"version": True, "exemptions": []},
        {"version": 1, "exemptions": {}},
        {"version": 1, "exemptions": [], "extra": True},
    ],
)
def test_exemption_envelope_is_strict(inputs: Data, source: object) -> None:
    inputs["exemptions_source"] = source
    with pytest.raises(ValueError):
        gate(inputs)


def test_shipped_policy_pins_the_shipped_catalog_and_default_tiers() -> None:
    policy = json.loads((ROOT / "gates/policy.json").read_text())
    assert policy == policy_for(ROOT / "checks")


@pytest.mark.parametrize("threshold,satisfied", [(75, True), (76, False)])
def test_gate_minimum_uses_exact_raw_weights_at_threshold(
    failure: Data, threshold: int, satisfied: bool
) -> None:
    tier_policy = {
        "version": 1,
        "tiers": [
            {"name": "needs-work", "minimum_percent": 0},
            {"name": "bronze", "minimum_percent": threshold},
        ],
    }
    failure["tier_policy_source"] = tier_policy
    failure["gate_policy_source"]["tier_policy_sha256"] = digest(Policy.parse(tier_policy).report())
    failure["exemptions_source"]["exemptions"] = [exemption_for(failure)]
    result = gate(failure)
    assert result["policy_satisfied"] is satisfied
    assert ("minimum_tier_not_met" in codes(result)) is not satisfied
    assert result["assessment"]["score_percent"] == "75.000000"
