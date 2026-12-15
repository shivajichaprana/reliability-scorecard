# Validation coverage

Run `python -m pytest -q --strict-config --strict-markers` with the pinned tools
in `requirements-dev.txt`. The suite uses synthetic exports and temporary local
files. It requires no cloud account, credentials or network access.

- `test_catalog.py`: strict schema, catalog and JSON contracts.
- `test_collection.py`: source parsing, target matching, deduplication and freshness.
- `test_scoring.py`: review bindings, fixed denominators and exact tier thresholds.
- `test_gates.py`: pinned context, advisory decisions and bounded exemptions.
- `test_pipeline.py`: export-to-gate integration, equivalent timestamp offsets,
  newer adverse observations, changed evidence metadata, catalog drift despite
  rebound reviews, and the shared cache expiry boundary.

Run `python tests/check_examples.py` for the shipped CLI chain. It validates the
catalog, builds a cache from both exports, replays the full catalog, scores the
same raw cache and evaluates the gate at fresh and expired times. It checks exact
exit codes and JSON results: selected collection returns 0; full collection,
partial scoring and blocked gates return 1. A malformed-input exit of 2 fails
this check. Temporary caches are removed automatically. Promotion and execution
remain disabled, including for a satisfied synthetic model.
