# Reliability scorecard

A local catalog of production-readiness evidence requirements. Check definitions
have bounded weights, criticality, an evidence contract, pass criteria and
remediation guidance. Validation checks definition structure and identity only;
it does not collect evidence, calculate scores, or approve promotion.

## Validate the catalog

Use Python 3.10 or newer. Install the pinned validation tools in a virtual environment:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
python -m catalog.validate
```

The validator reads the bundled [JSON Schema](schema/check.schema.json) and local
`checks/*.json` files. An empty catalog fails. Output includes `catalog_valid`,
source/validated counts, sorted check IDs and issues, and always reports
`readiness_evaluated = false` and `promotion_enabled = false`.

| Exit | Meaning |
| --- | --- |
| 0 | Every check definition validates and the catalog is nonempty |
| 1 | Catalog issues; JSON report on stdout |
| 2 | Invalid/unreadable schema or input directory; generic error on stderr |

To validate another local directory, use `python -m catalog.validate --checks path/to/checks`.
Only top-level `.json` files are read. Schema references are restricted to the
bundled document. Diagnostics identify file/field paths and constraints without
printing input values. See [the check contract](checks/README.md).

## Included requirements

The catalog contains ten generic requirements. They describe evidence to obtain,
not evidence already collected. No real account, repository, service identity,
credential or observation is included.

| Category | Check IDs |
| --- | --- |
| Availability | `slo-budget`, `health-signal` |
| Observability | `alert-routing` |
| Recovery | `rollback-exercise`, `backup-restore` |
| Delivery | `required-ci`, `review-policy` |
| Operations | `service-owner`, `response-runbook` |
| Security | `least-privilege` |

After installing the tools, the default command should report ten validated
checks with no issues. `catalog_valid = true` means the definitions meet the
schema; the readiness and promotion flags remain false. Human pass criteria
require later interpretation against scoped, timestamped evidence. A source
category does not establish how evidence was acquired or whether it is authentic.

## Scope

Weights and critical flags are declarations for later scoring/gate logic. Pass
criteria and remediation are review text, not executable commands. Source kinds
and evidence aliases do not establish real integrations or evidence authenticity.
There are no network clients, cloud SDKs, credentials, deployments or writes to
an infrastructure service. No score or permission can be inferred from schema
validation. Missing observations cannot become a production-readiness pass.

## Development

```sh
python -m pytest -q --strict-config --strict-markers
python -m ruff check .
python -m ruff format --check .
python -m mypy --strict catalog tests
```

Tests use temporary directories and synthetic check definitions. CI runs Python
3.10 and 3.13, and requires a successful `ci-complete` check. Development packages
are pinned; the only extra package needed by the validator is `jsonschema`.
A narrow mypy override covers that package's missing type stubs; project code
remains checked in strict mode.

[MIT licence](LICENSE).
