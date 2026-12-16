# Readiness criteria and scoring model

Run commands from the repository root after the [README setup](../README.md#quick-start).
This is an offline review model: source exports, declared times, policies and
reviewer aliases are untrusted local inputs. A numeric score, a complete report
and a satisfied gate answer different questions.

| Stage | Question answered | Result that still needs interpretation |
| --- | --- | --- |
| Catalog | Are requirement definitions valid and nonempty? | A valid definition contains no observation |
| Collection | Is matching evidence fresh for every selected check? | A fresh negative assertion is still complete |
| Scoring | Which full-catalog weights have applicable reviewed passes? | A complete assessment can contain failures |
| Gate | Does the recomputed local model satisfy the pinned policy? | Satisfaction grants no execution or promotion authority |

## Catalog validation

```sh
python -m catalog.validate
```

The validator reads the bundled [JSON Schema](../schema/check.schema.json) and local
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
printing input values. See [the check contract](../checks/README.md).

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

## Configured weights and evidence ages

| Check | Weight | Critical | Evidence source / key | Maximum age (hours) |
| --- | --- | --- | --- | --- |
| `alert-routing` | 2 | yes | `cloud` / `alert-route-review` | 24 |
| `backup-restore` | 3 | yes | `cloud` / `backup-restore-record` | 168 |
| `health-signal` | 2 | yes | `cloud` / `health-signal` | 1 |
| `least-privilege` | 2 | yes | `manual` / `access-review` | 168 |
| `required-ci` | 3 | yes | `repository` / `default-branch-ci` | 24 |
| `response-runbook` | 2 | no | `manual` / `runbook-review` | 168 |
| `review-policy` | 2 | yes | `repository` / `change-review-policy` | 168 |
| `rollback-exercise` | 3 | yes | `manual` / `rollback-exercise` | 168 |
| `service-owner` | 2 | yes | `manual` / `ownership-review` | 720 |
| `slo-budget` | 3 | yes | `manual` / `slo-budget-review` | 24 |

The bundled denominator is **24**. Age is measured from observation time; these
requirements are configuration, not measured service status. Only `response-runbook`
is noncritical in the bundled catalog. Manual-source requirements have no adapter,
so this catalog cannot reach a satisfied gate through the current adapters alone.
Do not remove requirements or invent records merely to make the example pass.

## Collect supplied local exports

[Cloud](../collect/aws.py) and [repository](../collect/repository.py) adapters consume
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
then extract just its `cache` object. Run this complete sequence:

```sh
mkdir -p reports
python -m collect.cache \
  --cloud-export examples/cloud-export.json \
  --repository-export examples/repository-export.json \
  --cached-at 2026-01-02T10:00:00Z --as-of 2026-01-02T10:01:00Z \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --check-id health-signal --check-id required-ci > reports/collection.json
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

The [scorer](../scoring/weights.py) evaluates every configured check. Its denominator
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

[The default example policy](../scoring/tiers.py) uses `needs-work` from 0%, `bronze`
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

[The gate model](../gates/evaluate.py) recomputes the full score from raw definitions,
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

[The default gate policy](../gates/policy.json) contains exactly `version` (integer 1),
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

See [the exemption process](exemptions.md) for known noncritical failures. A
waiver never changes the raw score or removes another check's blocker.

## Review and decision sequence

1. Establish the expected catalog, tier policy and gate context through your own
   review. Compare the full definition set and hashes with that expected context.
2. Inspect the source exports, target aliases, exact repository revision,
   observation/export times, source assertions and provenance outside this tool.
   Normalize the supplied records and check freshness at an explicit decision time.
3. Review the human pass criteria. Bind an actual verdict to the whole definition
   and selected normalized record; record the declared reviewer and review time.
   Do not copy the synthetic example verdicts or update hashes just to recover credit.
4. Score all configured requirements. Inspect unknowns, failures, category totals
   and critical checks, not only the tier. A high tier cannot clear a critical failure.
5. Recompute the gate using raw cache/reviews and separately reviewed policy.
   Apply only eligible, bound exceptions using the documented process. Inspect every
   blocker and ignored exception. Re-evaluate at the intended decision time because
   freshness and exception validity can change.

All outputs remain local advisory reports. Authentication, organizational policy
approval, real evidence acquisition and an operational admission system are outside
this repository. No API client, SDK, deployment or infrastructure change is connected.

## Exit-code reference

| CLI | Exit 0 | Exit 1 | Exit 2 |
| --- | --- | --- | --- |
| `catalog.validate` | Nonempty valid catalog | Catalog issues, JSON report | Invalid configuration, no report |
| `collect.cache` | Fresh matches for every selected check | Incomplete valid report | Invalid inputs, no report |
| `scoring.weights` | All checks have applicable pass/fail results | Unknown results remain | Invalid inputs, no report |
| `gates.evaluate` | Advisory policy satisfied | Gate blocked, JSON report | Invalid inputs, no report |

Exit 2 prints a generic diagnostic on stderr. Exit 0 from any stage is not an
approval to deploy. For automation that intentionally checks a blocked example,
require its exact expected code and JSON contract; do not ignore arbitrary failures.
`python tests/check_examples.py` performs that check and itself exits 0 only when
the expected incomplete and blocked example results are verified.
