# Reliability scorecard

A local catalog of production-readiness requirements with offline evidence
adapters. Check definitions have bounded weights, criticality, an evidence
contract, pass criteria and remediation guidance. Catalog validation checks
structure and identity; separate collection tools normalize supplied local
exports and report freshness. An offline scorer combines bound review verdicts with fresh evidence.
An advisory local gate recomputes scores and validates bound exemptions; no promotion action runs.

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

## Collect supplied local exports

[Cloud](collect/aws.py) and [repository](collect/repository.py) adapters consume
sanitized local JSON in this project's export format. They do not accept native
AWS API responses or invoke AWS/GitHub APIs. The examples are fictional and use
service/environment aliases and a synthetic full revision.

```sh
python -m collect.cache \
  --cloud-export examples/cloud-export.json \
  --repository-export examples/repository-export.json \
  --cached-at 2026-01-02T10:00:00Z --as-of 2026-01-02T10:01:00Z \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --check-id health-signal --check-id required-ci
```

This emits a complete collection report for the two selected requirements.
`collection_complete` means all selected requirements have matching, fresh
records. It does not mean their assertions are positive or their pass criteria
satisfied. Fresh `unhealthy`, `failure`, `pending`, `cancelled` or `unknown`
assertions remain visible and can still accompany `collection_complete = true`.
`readiness_evaluated` and `promotion_enabled` always remain false.

| Exit | Collection meaning |
| --- | --- |
| 0 | Fresh matching records exist for every selected requirement; inspect source assertions independently |
| 1 | Valid report has missing, stale, expired or future-cache evidence |
| 2 | Invalid/unreadable export, cache, catalog, selection or configuration; generic stderr error with no report |

Omit `--check-id` to request the full catalog. The included exports supply two
of ten requirements, so the default full-catalog report is incomplete and exits
1. Manual-source requirements remain missing; there is no manual adapter yet.
Unknown/duplicate selections fail. Records match exact source, key, service and
environment; repository records additionally match the exact requested revision.
Cloud records have no revision binding. The newest observation is selected, with
no fallback to an older more favorable assertion.

### Export and snapshot contracts

A cloud export has exactly `version` (integer 1), `scope`, `exported_at` and
`records`. A repository export also requires `revision` (40 lowercase hex digits).
`scope` has exactly `service` and `environment`, both canonical lowercase slugs
of at most 64 characters. Each record has exactly `id`, `key`, `observed_at`,
`reference` and `assertion`. IDs, keys and reference aliases use the same slug
format. Cloud assertions are `healthy`, `unhealthy` or `unknown`; repository
assertions are `success`, `failure`, `pending`, `cancelled` or `unknown`.

Times require seconds, a known explicit UTC offset, and at most six fractional
digits. Naive/unknown `-00:00` offsets and UTC-range overflow are rejected. Reports
normalize times to UTC. Observations cannot postdate their export, and exports
cannot postdate cache creation. Unexpected fields, duplicate JSON keys, bad
assertions and malformed records reject input even when outside requested scope.

The cache report contains `version`, `cached_at`, `ttl_seconds` and normalized
`records`; each normalized record adds `source`, `scope`, `exported_at` and a
nullable `revision`. Exact normalized replays with the same source-qualified ID
collapse. Conflicting versions of that ID, or conflicting assertions at the same
source/key/scope/revision/instant, reject the entire cache. IDs from different
sources have separate namespaces. Every record is validated before selection.

The cache TTL is an integer 1–86400 seconds (default 300). A cache expires exactly
at its TTL deadline and a cache created after evaluation time is unavailable.
Observation age comes from the original `observed_at`, using the check's
`max_age_hours`; equality at that age limit is allowed. Rebuilding/reloading a
cache never refreshes observation time. Cached source assertions and caller
supplied times are not authenticated, signed, or proof of current service health.

### Replay a local snapshot

The tool prints a report to stdout and writes no cache automatically. To save and
replay, redirect the example command's output to an ignored `reports/collection.json`,
then extract just its `cache` object:

```sh
mkdir -p reports
python -c 'import json; from pathlib import Path; print(json.dumps(json.loads(Path("reports/collection.json").read_text())["cache"]))' > reports/cache.json
python -m collect.cache --cache reports/cache.json \
  --as-of 2026-01-02T10:04:00Z \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --check-id health-signal --check-id required-ci
```

Replay retains the snapshot's creation time and TTL. Combining `--cache` with
exports, `--cached-at` or `--ttl-seconds` is rejected. Evaluation at 10:05:00Z for
the example cache expires and exits 1; replay does not fetch replacement evidence.
Use only synthetic examples when sharing reports. Review source scope,
completeness, revision and provenance before later scoring or gate evaluation.

## Calculate a weighted review score

The [scorer](scoring/weights.py) evaluates every configured check. Its denominator
is the sum of all configured weights, including unknown, missing, stale and failed
checks. Only an applicable `pass` review earns that check's weight. There is no
review-based check selection or partial-credit rule. Category totals and each
check's contribution remain visible.

A review must match the target service/environment and revision, bind the exact
check definition and normalized evidence record by SHA-256, and be dated from
the record's export time through the explicit assessment time (inclusive). The
record must still be fresh for that check. Even a bound `pass` cannot earn credit
from an unhealthy, failed, pending, cancelled or unknown source assertion.
A positive source assertion alone earns nothing without a matching review.

Missing/inapplicable reviews and unavailable evidence are `unknown` and earn zero;
a bound, fresh `fail` is a known failure and also earns zero. The output reports
reasons and `critical_unresolved` IDs. `assessment_complete` means every configured
check has an applicable pass/fail review; completeness does not mean all passed.
Numeric tiers do not enforce critical-check gates or approve promotion.

The included cache and review files are synthetic assumptions for two of ten
requirements. Run from the repository root:

```sh
python -m scoring.weights \
  --cache examples/scoring-cache.json --reviews examples/scoring-reviews.json \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --as-of 2026-01-02T10:01:00Z
```

Expect **exit 1 with a valid partial report**: earned weight 5 of 24,
`score_percent = "20.833333"`, tier `needs-work`, and incomplete assessment.
The other eight requirements remain unknown. Manual-source evidence is not
implemented by the collection adapters, so those requirements cannot be credited
from these inputs. `reviews_authenticated`, `readiness_evaluated` and
`promotion_enabled` remain false, including for a complete numeric gold score.

| Scoring exit | Meaning |
| --- | --- |
| 0 | Every configured check has an applicable pass/fail result; failures may remain |
| 1 | Valid weighted report contains unknown results |
| 2 | Invalid/unreadable catalog, cache, review, target or tier policy; generic stderr error with no report |

### Tier policy and exact arithmetic

[The default example policy](scoring/tiers.py) uses `needs-work` from 0%, `bronze`
from 70%, `silver` from 85%, and `gold` from 95%. These configurable thresholds
are example policy choices, not organizational release criteria. Boundaries are
inclusive and compared by integer cross-multiplication of earned/total weights.
Reported percentages are decimal strings truncated to six fractional places;
display formatting never decides a tier. Reports retain exact integer weights.

Use `--tiers path/to/policy.json` for a local policy with exactly `version` (integer
1) and `tiers`, an array of `{ "name": "base", "minimum_percent": 0 }` objects.
Names are unique canonical slugs; thresholds are integer percentages 0–100 in
strictly increasing order starting at zero. A final 100% tier is supported.
Malformed, duplicate, fractional or unsorted thresholds reject the assessment.

### Review contract and limits

A review file contains exactly `version` (integer 1), `scope`, `revision` and
`reviews`. Scope uses the collection schema. Each review has exactly `check_id`,
`verdict` (`pass`, `fail` or `unknown`), `reviewer` (canonical alias), `reviewed_at`,
`definition_sha256` and `evidence_sha256`. Duplicate/unknown check IDs, invalid
hashes, timestamps, target mismatches and extra fields reject the file. Review
order is irrelevant. Changed definitions/evidence or mistimed reviews remain
unknown with explicit reasons. Replacing a hash asserts a new review; it does not
perform one or establish a reviewer identity.

Fingerprints hash UTF-8 JSON with sorted keys, compact separators, unescaped
Unicode and nonfinite values forbidden (`scoring.weights.digest`). Evidence hashes
use the normalized `Evidence.report()` object, including original observation/
export times, source, scope, reference, assertion and revision. Definition hashes
cover the entire parsed definition, including weight, criticality and criteria.
Catalog and tier-policy hashes identify the full configured assessment inputs.
The scorer loads definitions once and rechecks cache scope, revision and freshness;
it does not trust a collector report's `collection_complete` boolean.

Catalogs, policies, cache snapshots and review assertions are supplied local
inputs. Hash binding detects mismatches; it does not authenticate their origin,
prove pass criteria, or validate that the configured catalog is an approved complete
organizational standard. Human criteria require an actual review outside these
tools. No network calls, automatic review generation, exemptions, promotion gates
or deployment actions run as part of scoring itself. The separate advisory gate
below consumes the raw inputs and recomputes this assessment.

## Evaluate an advisory gate

[The gate model](gates/evaluate.py) recomputes the full score from raw definitions,
cache and reviews at the explicit decision time. There is no score-file input.
It requires fresh, final source evidence, applicable pass/fail reviews for every
configured check, no critical failure, and the raw weighted minimum tier.
Missing/stale/future-cache/wrong-scope/revision evidence, unknown reviews and
pending/cancelled/unknown source assertions always block. A numeric gold score
cannot clear a critical failure.

```sh
python -m gates.evaluate \
  --cache examples/scoring-cache.json --reviews examples/scoring-reviews.json \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --as-of 2026-01-02T10:01:00Z
```

The supplied partial example **exits 1 with `gate_status = "blocked"`**, including
missing-evidence blockers and the minimum-tier shortfall. It retains the original
5/24 assessment. A satisfied model returns exit 0; invalid local inputs/configuration
return exit 2 with stderr and no JSON report. Regardless of model result,
`decision_mode` is `advisory_only`, `promotion_enabled` and `execution_enabled`
are false, and review/exemption authentication flags are false. Exit 0 is a local
policy-model result, not authenticated operational approval or a promotion action.

### Pin the configured assessment context

[The default gate policy](gates/policy.json) contains exactly `version` (integer 1),
`catalog_sha256`, `tier_policy_sha256`, and `minimum_tier`. It pins the complete
bundled catalog and default tier policy and requires `gold`. Use `--gate-policy`
for another local policy and `--tiers` for a custom scoring-tier policy. The named
minimum must exist in that tier policy. Context fingerprint drift blocks even
when the recomputed numeric score passes. The threshold comparison uses the raw
integer weights, not the displayed percentage or editable tier label.

Fingerprint fields are lowercase SHA-256 using `scoring.weights.digest`: the
catalog object returned by `load_definitions` and the normalized `Policy.report()`.
An input catalog/policy needs a separately reviewed expected context; these local
files do not authenticate that approval. Do not blindly regenerate fingerprints
just to remove a drift blocker. Reports retain the recomputed assessment, effective
gate policy, its fingerprint, blockers and exemption audit.

### Bound and expiring exemptions

[`gates/exemptions.yaml`](gates/exemptions.yaml) defaults to an empty manifest.
The reader deliberately uses **JSON syntax only**, a valid YAML 1.2 subset, with
strict duplicate-key checks and no new parser dependency. General YAML syntax,
anchors and tags are not accepted. The same syntax applies to a custom file passed
with `--exemptions`.

The manifest has exactly `version` (integer 1) and `exemptions` (an array). Every
entry requires these fields:

| Fields | Binding or validity requirement |
| --- | --- |
| `id`, `check_id` | Canonical aliases; entry IDs are unique and checks must exist in the current catalog |
| `scope`, `revision` | Exact target service/environment and full lowercase commit revision |
| `catalog_sha256`, `tier_policy_sha256` | Exact recomputed catalog and normalized tier-policy fingerprints |
| `definition_sha256`, `evidence_sha256` | Exact definition and selected normalized evidence fingerprints |
| `review_sha256` | Fingerprint of the normalized bound `Review.report()` object |
| `approved_by`, `reason` | Canonical declared approver alias and 10–1024 printable reason characters |
| `approved_at`, `expires_at` | Known-offset timestamps; positive interval at most seven days |

Validity includes approval time and excludes expiry time. Approval cannot predate
the bound review. A candidate applies only to a fresh, explicitly reviewed,
**noncritical known failure with final source evidence**. Missing/unknown/stale
inputs and critical failures are never exemptible. Applied exemptions waive only
that check's failure constraint: they do not turn it into a pass, add earned weight,
remove denominator weight, or waive the minimum tier. A valid waiver on one check
cannot hide a missing result on another check.

Out-of-scope, mismatched, future, expired or ineligible entries are retained as
ignored audit records. Duplicate IDs, unknown check IDs and malformed entries
reject the whole input, even if they would otherwise be unused. Two simultaneously
applicable exemptions for one failure block as ambiguous rather than selecting
one. Distinct historical/other-target entries can coexist when structurally valid;
only a single currently applicable entry can excuse a known noncritical failure.

The seven-day cap is an example model limit, not an organizational approval policy.
Declared approvers, reviews and local snapshots remain unauthenticated assertions.
A real deployment system would need its own trusted policies and approval checks;
this repository connects none. Rerunning at a later decision time recomputes
freshness and exception expiry and may block an earlier satisfied model. No
exemption, score or CLI exit changes infrastructure or grants access.

## Scope

Weights feed the local reviewed score; critical flags are reported separately for
the advisory gate. Pass criteria and remediation are review text, not executable commands. Source kinds
and evidence aliases do not establish real integrations or evidence authenticity.
There are no network clients, cloud SDKs, credentials, deployments or writes to
an infrastructure service. No score or permission can be inferred from schema
validation. Missing observations cannot become a production-readiness pass.

## Development

```sh
python -m pytest -q --strict-config --strict-markers
python -m ruff check .
python -m ruff format --check .
python -m mypy --strict catalog collect scoring gates tests
```

Tests use temporary directories and synthetic check definitions. CI runs Python
3.10 and 3.13, and requires a successful `ci-complete` check. Development packages
are pinned; the only extra package needed by the validator is `jsonschema`.
A narrow mypy override covers that package's missing type stubs; project code
remains checked in strict mode.

[MIT licence](LICENSE).
