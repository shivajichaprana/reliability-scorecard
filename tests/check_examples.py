"""Exercise the shipped local CLI chain; incomplete evidence is an expected result."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[1]
TARGET = ["--service", "example-service", "--environment", "sandbox", "--revision", "a" * 40]
AS_OF = ["--as-of", "2026-01-02T10:01:00Z"]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def run(module: str, arguments: list[str], expected: int) -> dict[str, Any]:
    result = subprocess.run(
        [sys.executable, "-m", module, *arguments],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    require(result.returncode == expected, f"Unexpected exit code from {module}.")
    require(not result.stderr, f"Unexpected diagnostics from {module}.")
    report = json.loads(result.stdout)
    require(isinstance(report, dict), f"Expected object report from {module}.")
    return cast(dict[str, Any], report)


def check_examples(directory: Path) -> None:
    catalog = run("catalog.validate", [], 0)
    require(catalog["catalog_valid"] and catalog["validated_check_count"] == 10, "Catalog drift.")
    collected = run(
        "collect.cache",
        [
            "--cloud-export",
            "examples/cloud-export.json",
            "--repository-export",
            "examples/repository-export.json",
            "--cached-at",
            "2026-01-02T10:00:00Z",
            "--check-id",
            "health-signal",
            "--check-id",
            "required-ci",
            *TARGET,
            *AS_OF,
        ],
        0,
    )
    require(collected["collection_complete"] is True, "Selected evidence should be fresh.")
    cache = directory / "cache.json"
    cache.write_text(json.dumps(collected["cache"]), encoding="utf-8")
    replay = run("collect.cache", ["--cache", str(cache), *TARGET, *AS_OF], 1)
    require(replay["collection_complete"] is False, "Full catalog must remain incomplete.")
    require(len(replay["requirements"]) == 10, "Full catalog must retain every requirement.")
    require(replay["cache"] == collected["cache"], "Replay must not refresh evidence.")
    arguments = ["--cache", str(cache), "--reviews", "examples/scoring-reviews.json", *TARGET]
    scored = run("scoring.weights", [*arguments, *AS_OF], 1)
    require(
        (scored["earned_weight"], scored["total_weight"], scored["score_percent"])
        == (5, 24, "20.833333"),
        "Partial reviews must keep the full weighted denominator.",
    )
    gated = run("gates.evaluate", [*arguments, *AS_OF], 1)
    require(gated["assessment"] == scored, "Gate must recompute the same raw assessment.")
    require(gated["gate_status"] == "blocked", "Missing requirements must block the gate.")
    expired = run("gates.evaluate", [*arguments, "--as-of", "2026-01-02T10:05:00Z"], 1)
    require(expired["assessment"]["earned_weight"] == 0, "Expired cache cannot retain credit.")
    for report in (collected, replay, scored, gated, expired):
        require(report["promotion_enabled"] is False, "Examples cannot authorize promotion.")
    require(gated["execution_enabled"] is False, "Gate is advisory only.")
    require(gated["reviews_authenticated"] is False, "Synthetic reviews are unauthenticated.")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="scorecard-examples-") as temporary:
        check_examples(Path(temporary))
    print("Local CLI examples passed; incomplete scoring and blocked gates verified.")
