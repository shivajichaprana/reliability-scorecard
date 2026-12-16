# Reliability scorecard

An offline model for reviewing production-readiness evidence. It validates a
weighted requirement catalog, normalizes supplied local exports, scores explicitly
bound reviews and evaluates an advisory gate with scoped, expiring exemptions.
Every configured weight stays in the denominator. Missing evidence and critical
failures block the gate; numeric tiers alone do not establish readiness.

All supplied examples are synthetic. Reports remain advisory, with execution and
promotion disabled. There are no cloud SDKs, network collectors or deployment hooks.

## Quick start

Use Python 3.10 or newer and run from the repository root. Install the pinned
validation tools in a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m catalog.validate
python tests/check_examples.py
```

Expect ten valid definitions and a successful CLI contract check. That check builds
and replays evidence from both local exports, scores the full catalog and verifies
blocked gates at fresh and expired times. It checks expected exit codes and report
fields; it does not reinterpret a blocked result as a readiness pass.

## Inspect the synthetic reports

```sh
python -m scoring.weights \
  --cache examples/scoring-cache.json --reviews examples/scoring-reviews.json \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --as-of 2026-01-02T10:01:00Z
```

This intentionally exits **1**, with earned weight **5/24**, score **20.833333%**,
tier `needs-work` and eight unknown checks. An applicable review and a fresh positive
source assertion are both required for credit. A positive source alone earns nothing.

```sh
python -m gates.evaluate \
  --cache examples/scoring-cache.json --reviews examples/scoring-reviews.json \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --as-of 2026-01-02T10:01:00Z
```

This also exits **1**, with `gate_status = "blocked"`. The gate recomputes the raw
assessment and blocks on missing evidence and the minimum-tier shortfall. Exit 2
means invalid local inputs and emits no report. Even a satisfied synthetic model
keeps `execution_enabled`, `promotion_enabled` and authentication flags false.

## Reference

- [Readiness criteria and scoring model](docs/readiness-criteria.md): configured
  weights, evidence/export/cache/review contracts, replay, tiers, context pins,
  operational review sequence and exit-code table.
- [Exemption process](docs/exemptions.md): eligible failures, exact bindings,
  approval/expiry rules, ambiguous entries and audit interpretation.
- [Check definition contract](checks/README.md) and [JSON Schema](schema/check.schema.json).
- [Validation strategy](tests/README.md): unit, integration and CLI coverage.

The bundled catalog includes manual-source requirements for which there is no
adapter. The current two-export pipeline cannot satisfy all ten requirements.
Local hashes detect mismatches but do not authenticate evidence, reviewer identity
or organizational policy. Human pass criteria require an actual external review.

## Development

```sh
python -m pytest -q --strict-config --strict-markers
python -m ruff check .
python -m ruff format --check .
python -m mypy --strict catalog collect scoring gates tests
```

CI requires Python 3.10 and 3.13, an independent offline CLI pipeline and the final
`ci-complete` job. Development requirements are pinned; project code uses strict
types with a narrow override for missing `jsonschema` stubs. To contribute, keep
examples synthetic, preserve strict input contracts and include focused regression
coverage for behavior changes. Run the validation commands before proposing a change.

[MIT licence](LICENSE).
