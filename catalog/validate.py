"""Validate local check definitions without collecting evidence or scoring services."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import NoReturn, cast

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

ROOT = Path(__file__).resolve().parents[1]


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate JSON object field.")
        result[key] = value
    return result


def invalid_constant(value: str) -> NoReturn:
    raise ValueError("Nonfinite JSON numbers are invalid.")


def load_json(path: Path) -> object:
    return json.loads(
        path.read_text(encoding="utf-8"),
        object_pairs_hook=unique_keys,
        parse_constant=invalid_constant,
    )


def local_references(value: object) -> None:
    """Reject external schema references before the validator could resolve them."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in {"$ref", "$dynamicRef"} and (
                not isinstance(item, str) or not item.startswith("#")
            ):
                raise ValueError("Only in-document schema references are supported.")
            local_references(item)
    elif isinstance(value, list):
        for item in value:
            local_references(item)


def _inspect_catalog(
    directory: Path,
) -> tuple[dict[str, object], dict[str, dict[str, object]]]:
    schema = load_json(ROOT / "schema/check.schema.json")
    local_references(schema)
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    if not directory.is_dir():
        raise ValueError("Checks path must be an existing directory.")
    paths = sorted(directory.glob("*.json"))
    issues: list[str] = []
    identifiers: set[str] = set()
    valid_ids: list[str] = []
    definitions: dict[str, dict[str, object]] = {}
    if not paths:
        issues.append("Catalog must contain at least one JSON check.")
    for path in paths:
        if path.is_symlink() or not path.is_file():
            issues.append(f"{path.name}: expected a regular local JSON file")
            continue
        try:
            source = load_json(path)
        except (OSError, ValueError, UnicodeError, ArithmeticError, RecursionError):
            issues.append(f"{path.name}: unreadable or invalid JSON")
            continue
        errors = sorted(
            validator.iter_errors(source),
            key=lambda error: (
                "/".join(str(part) for part in error.absolute_path),
                str(error.validator),
            ),
        )
        if errors:
            for error in errors:
                location = "/" + "/".join(str(part) for part in error.absolute_path)
                issues.append(f"{path.name}: {location} violates {error.validator}")
            continue
        # The checked schema guarantees an object with a canonical string ID.
        if not isinstance(source, dict) or not isinstance(source.get("id"), str):
            raise ValueError("Bundled schema must require an object with a string ID.")
        identifier = source["id"]
        if identifier in identifiers:
            issues.append(f"{path.name}: duplicate check identifier")
        elif identifier != path.stem:
            issues.append(f"{path.name}: check identifier must match filename")
        else:
            valid_ids.append(identifier)
            definitions[identifier] = cast(dict[str, object], source)
        identifiers.add(identifier)
    report = {
        "catalog_valid": not issues,
        "file_count": len(paths),
        "validated_check_count": len(valid_ids),
        "check_ids": sorted(valid_ids),
        "issues": issues,
        "readiness_evaluated": False,
        "promotion_enabled": False,
    }

    return report, definitions


def validate_catalog(directory: Path) -> dict[str, object]:
    return _inspect_catalog(directory)[0]


def load_definitions(directory: Path) -> dict[str, dict[str, object]]:
    """Return the exact validated definitions from one catalog read."""
    report, definitions = _inspect_catalog(directory)
    if not report["catalog_valid"]:
        raise ValueError("Scoring requires a valid nonempty check catalog.")
    return definitions


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checks", type=Path, default=ROOT / "checks")
    args = parser.parse_args(argv)
    try:
        report = validate_catalog(args.checks)
    except (OSError, ValueError, UnicodeError, ArithmeticError, RecursionError, SchemaError):
        print("Cannot validate catalog: invalid schema or input directory.", file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2, sort_keys=True, allow_nan=False))
    return 0 if report["catalog_valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
