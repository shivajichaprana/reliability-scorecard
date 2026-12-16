# Exemption process

[`gates/exemptions.yaml`](../gates/exemptions.yaml) defaults to an empty manifest.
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

## Prepare, review and audit an exception

1. Run the [raw-input gate](readiness-criteria.md#evaluate-an-advisory-gate) for the
   intended scope, revision and decision time. Identify a known **noncritical**
   failure with fresh, final source evidence and an applicable `fail` review.
   Missing or unknown evidence, stale caches and critical failures require resolving
   their cause; an exception cannot cover them. The shipped two-record example
   does not contain an eligible failure and the default manifest is empty.
2. Have the exception reviewed outside these tools. Record a specific printable
   reason and declared approver alias. The model does not verify the approver or
   enforce separation between reviewer and approver; apply your own approval process.
3. Create an entry with all fields in the table above. Use a unique canonical ID,
   exact target/revision and the recomputed catalog/tier/definition/evidence hashes
   from the assessment. For `review_sha256`, hash the selected check result's
   normalized `review` object with `scoring.weights.digest`, not the original raw
   JSON text. A file-content checksum is a different value.
4. Choose `approved_at` at or after the bound review, and `expires_at` strictly
   after approval, no more than seven days later. The entry applies only at times
   satisfying `approved_at <= as_of < expires_at` and only while evidence is fresh.
5. Add the entry to a local strict-JSON manifest and rerun the gate with
   `--exemptions path/to/exemptions.json`. Inspect the report's exemption disposition,
   reason, remaining blockers and unchanged earned/total weights. A waiver can be
   applied while the overall gate still blocks on the minimum tier or another check.
6. Retain the reviewed source inputs and resulting report according to your own
   audit process. This program writes no approval record or durable audit journal.
   Changing evidence, review, definitions, policy, target or revision requires new
   matching bindings and a real review. Expired entries remain visible as ignored;
   preserve useful history and avoid overlapping active entries for one failure.

## Normalized review fingerprint

First retain the synthetic blocked-gate report (this command exits 1 and writes
valid JSON). The reports directory is ignored by Git:

```sh
mkdir -p reports
python -m gates.evaluate \
  --cache examples/scoring-cache.json --reviews examples/scoring-reviews.json \
  --service example-service --environment sandbox \
  --revision aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --as-of 2026-01-02T10:01:00Z > reports/gate.json
```

This prints the review fingerprint for the synthetic health check. It does not
create or approve an exemption. Substitute the actual reviewed check ID for real
local work.

```sh
python - <<'PYCODE'
import json
from pathlib import Path
from scoring.weights import digest
report = json.loads(Path("reports/gate.json").read_text())
row = next(item for item in report["assessment"]["check_results"]
           if item["check_id"] == "health-signal")
if row["review"] is None:
    raise SystemExit("A bound review is required before fingerprinting.")
print(digest(row["review"]))
PYCODE
```

A fingerprint binds values; it authenticates neither their origin nor approval.
For the complete time, evidence and raw-score contracts, see
[readiness criteria](readiness-criteria.md).
