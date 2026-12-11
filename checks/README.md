# Local check definitions

Each top-level `*.json` file describes one evidence requirement and must conform
to [the bundled schema](../schema/check.schema.json). Its canonical `id` must
match the filename stem. IDs are unique across the catalog. Definitions declare
weights and criticality; they contain no observed status, score, exemption, secret,
cloud account, or execution instructions.

`evidence.source` is a source category (`repository`, `cloud`, or `manual`), not a
connected collector. `evidence.key` is an alias for future evidence matching.
`max_age_hours` declares the largest intended age; validation does not fetch,
date, authenticate, or evaluate any evidence. A validated definition is not a pass.

Validation rejects missing/unknown fields, invalid limits, invalid JSON,
duplicate JSON keys, symlinks, ID/filename mismatches and duplicate IDs. A catalog
with no JSON definitions is invalid. JSON Schema integer semantics accept numbers
with an integral value, including `1.0`; booleans and numeric strings do not count
as numbers. Human descriptions must contain a non-whitespace character.
