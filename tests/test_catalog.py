"""Definition integrity, offline schema references and fail-closed CLI contracts."""

import copy
import json
import subprocess
import sys
from pathlib import Path
from typing import Any, cast

import pytest

from catalog import validate

Data = dict[str, Any]
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def definition() -> Data:
    return {
        "version": 1,
        "id": "example-check",
        "title": "Example evidence requirement",
        "category": "recovery",
        "description": "A synthetic requirement for a local validation test.",
        "weight": 3,
        "critical": True,
        "evidence": {
            "source": "manual",
            "key": "example-evidence",
            "max_age_hours": 24,
            "description": "A fictional review record.",
        },
        "pass_criteria": "The supplied record meets a separately evaluated requirement.",
        "remediation": "Provide a current scoped review record.",
    }


def write(directory: Path, row: Data, name: str = "example-check.json") -> None:
    (directory / name).write_text(json.dumps(row))


def report(directory: Path) -> Data:
    return cast(Data, validate.validate_catalog(directory))


def test_valid_definition_does_not_assert_readiness_or_enable_promotion(
    tmp_path: Path,
    definition: Data,
) -> None:
    before = copy.deepcopy(definition)
    write(tmp_path, definition)
    result = report(tmp_path)
    assert result == {
        "catalog_valid": True,
        "file_count": 1,
        "validated_check_count": 1,
        "check_ids": ["example-check"],
        "issues": [],
        "readiness_evaluated": False,
        "promotion_enabled": False,
    }
    assert definition == before


@pytest.mark.parametrize(
    "field,value",
    [
        ("version", 2),
        ("version", True),
        ("id", "Bad Id"),
        ("id", "example-check\n"),
        ("id", "a" * 65),
        ("title", " "),
        ("title", "x" * 161),
        ("category", "unrecognized"),
        ("description", ""),
        ("description", "x" * 1025),
        ("weight", 0),
        ("weight", 11),
        ("weight", 1.5),
        ("weight", True),
        ("weight", "1"),
        ("critical", "true"),
        ("critical", 1),
        ("evidence", {}),
        ("pass_criteria", "\n\t"),
        ("remediation", ""),
        ("status", "passed"),
        ("score", 100),
        ("approved", True),
    ],
)
def test_bad_definition_cannot_validate(
    tmp_path: Path,
    definition: Data,
    field: str,
    value: object,
) -> None:
    definition[field] = value
    write(tmp_path, definition)
    result = report(tmp_path)
    assert result["catalog_valid"] is False and result["issues"]
    assert result["validated_check_count"] == 0
    assert result["readiness_evaluated"] is result["promotion_enabled"] is False


@pytest.mark.parametrize(
    "field,value",
    [
        ("source", "execute"),
        ("key", "*"),
        ("key", "evidence\n"),
        ("max_age_hours", 0),
        ("max_age_hours", 721),
        ("max_age_hours", True),
        ("max_age_hours", 0.5),
        ("description", " "),
        ("token", "synthetic-placeholder"),
    ],
)
def test_nested_evidence_contract_is_strict(
    tmp_path: Path,
    definition: Data,
    field: str,
    value: object,
) -> None:
    definition["evidence"][field] = value
    write(tmp_path, definition)
    result = report(tmp_path)
    assert result["catalog_valid"] is False and result["issues"]
    assert all("synthetic-placeholder" not in issue for issue in result["issues"])


@pytest.mark.parametrize("field", ["id", "evidence", "weight", "critical", "pass_criteria"])
def test_missing_fields_are_not_defaulted_into_a_pass(
    tmp_path: Path,
    definition: Data,
    field: str,
) -> None:
    del definition[field]
    write(tmp_path, definition)
    assert report(tmp_path)["catalog_valid"] is False


@pytest.mark.parametrize("weight,age", [(1, 1), (10, 720), (1.0, 24)])
def test_schema_integer_boundaries_and_integral_number_semantics(
    tmp_path: Path,
    definition: Data,
    weight: float,
    age: int,
) -> None:
    definition["weight"] = weight
    definition["evidence"]["max_age_hours"] = age
    write(tmp_path, definition)
    assert report(tmp_path)["catalog_valid"] is True


@pytest.mark.parametrize("raw", ["{bad", '{"id":"one","id":"two"}', "NaN", "null", "[]"])
def test_invalid_json_or_wrong_shape_remains_a_catalog_issue(tmp_path: Path, raw: str) -> None:
    (tmp_path / "example-check.json").write_text(raw)
    assert report(tmp_path)["catalog_valid"] is False


def test_empty_catalog_and_missing_directory_are_not_ready(tmp_path: Path) -> None:
    assert report(tmp_path)["catalog_valid"] is False
    with pytest.raises(ValueError, match="existing directory"):
        report(tmp_path / "absent")


def test_one_bad_definition_invalidates_otherwise_valid_catalog(
    tmp_path: Path,
    definition: Data,
) -> None:
    write(tmp_path, definition)
    (tmp_path / "bad.json").write_text("{bad")
    result = report(tmp_path)
    assert result["file_count"] == 2 and result["validated_check_count"] == 1
    assert result["check_ids"] == ["example-check"] and result["catalog_valid"] is False


def test_duplicate_ids_and_filename_mismatch_are_reported(tmp_path: Path, definition: Data) -> None:
    write(tmp_path, definition, "wrong-name.json")
    assert "match filename" in report(tmp_path)["issues"][0]
    write(tmp_path, definition)
    result = report(tmp_path)
    assert result["catalog_valid"] is False
    assert any("duplicate check identifier" in issue for issue in result["issues"])


def test_symlink_does_not_import_another_local_file(tmp_path: Path, definition: Data) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    write(outside, definition)
    (tmp_path / "example-check.json").symlink_to(outside / "example-check.json")
    assert "regular local JSON file" in report(tmp_path)["issues"][0]


def test_file_order_does_not_change_report_order(tmp_path: Path, definition: Data) -> None:
    for identifier in ("z-last", "a-first"):
        row = {**definition, "id": identifier}
        write(tmp_path, row, identifier + ".json")
    result = report(tmp_path)
    assert result["catalog_valid"] is True and result["check_ids"] == ["a-first", "z-last"]


@pytest.mark.parametrize("keyword", ["$ref", "$dynamicRef"])
def test_external_refs_are_rejected_without_resolution(keyword: str) -> None:
    with pytest.raises(ValueError, match="in-document"):
        validate.local_references(
            {"$defs": {"nested": {keyword: "https://example.invalid/schema"}}}
        )
    validate.local_references({keyword: "#/$defs/local"})


def test_cli_reports_valid_invalid_empty_and_unreadable_sources(
    tmp_path: Path,
    definition: Data,
) -> None:
    command = [sys.executable, "-m", "catalog.validate", "--checks", str(tmp_path)]
    write(tmp_path, definition)
    good = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert good.returncode == 0 and json.loads(good.stdout)["catalog_valid"] is True
    definition["critical"] = "true"
    write(tmp_path, definition)
    bad = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert bad.returncode == 1 and json.loads(bad.stdout)["catalog_valid"] is False
    (tmp_path / "example-check.json").unlink()
    empty = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, check=False)
    assert empty.returncode == 1 and json.loads(empty.stdout)["validated_check_count"] == 0
    missing = subprocess.run(
        [*command[:-1], str(tmp_path / "missing")],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 2 and not missing.stdout and missing.stderr


def test_invalid_bundled_schema_is_a_configuration_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "schema").mkdir()
    (tmp_path / "schema/check.schema.json").write_text('{"type":"unknown-type"}')
    monkeypatch.setattr(validate, "ROOT", tmp_path)
    assert validate.main(["--checks", str(tmp_path)]) == 2
    output = capsys.readouterr()
    assert not output.out and "invalid schema" in output.err
