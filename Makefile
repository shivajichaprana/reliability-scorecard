.DEFAULT_GOAL := help

PYTHON ?= python3
CHECKS ?= checks
CLOUD_EXPORT ?= examples/cloud-export.json
REPOSITORY_EXPORT ?= examples/repository-export.json
CACHE ?= examples/scoring-cache.json
REVIEWS ?= examples/scoring-reviews.json
GATE_POLICY ?= gates/policy.json
EXEMPTIONS ?= gates/exemptions.yaml
TIERS ?=
SERVICE ?= example-service
ENVIRONMENT ?= sandbox
REVISION ?= aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
CACHED_AT ?= 2026-01-02T10:00:00Z
AS_OF ?= 2026-01-02T10:01:00Z
TTL_SECONDS ?= 300

TARGET_ARGS = --service "$(SERVICE)" --environment "$(ENVIRONMENT)" --revision "$(REVISION)" --as-of "$(AS_OF)"
TIER_ARGS = $(if $(strip $(TIERS)),--tiers "$(TIERS)",)

.PHONY: help catalog collect replay score gate test lint format types examples check

help:
	@printf '%s\n' \
	  'Reliability scorecard: local advisory reports only' \
	  'catalog   Validate the complete requirement catalog' \
	  'collect   Build from both supplied exports; report the full catalog' \
	  'replay    Evaluate the CACHE snapshot without refreshing evidence' \
	  'score     Score the full catalog using CACHE and REVIEWS' \
	  'gate      Recompute the advisory gate with policy and exemptions' \
	  'test      Run strict regression tests' \
	  'lint      Check Python lint' \
	  'format    Check formatting without rewriting files' \
	  'types     Check strict Python types' \
	  'examples  Verify the expected incomplete/blocked CLI contracts' \
	  'check     Run catalog, tests, lint, format, types and examples' \
	  'Default synthetic collect/replay/score/gate reports exit 1; Make returns 2.' \
	  'Override PYTHON with one executable path; see README for input variables.'

catalog:
	@"$(PYTHON)" -m catalog.validate --checks "$(CHECKS)"

collect:
	@"$(PYTHON)" -m collect.cache --checks "$(CHECKS)" \
	  --cloud-export "$(CLOUD_EXPORT)" --repository-export "$(REPOSITORY_EXPORT)" \
	  --cached-at "$(CACHED_AT)" --ttl-seconds "$(TTL_SECONDS)" $(TARGET_ARGS)

replay:
	@"$(PYTHON)" -m collect.cache --checks "$(CHECKS)" --cache "$(CACHE)" $(TARGET_ARGS)

score:
	@"$(PYTHON)" -m scoring.weights --checks "$(CHECKS)" \
	  --cache "$(CACHE)" --reviews "$(REVIEWS)" $(TIER_ARGS) $(TARGET_ARGS)

gate:
	@"$(PYTHON)" -m gates.evaluate --checks "$(CHECKS)" \
	  --cache "$(CACHE)" --reviews "$(REVIEWS)" --gate-policy "$(GATE_POLICY)" \
	  --exemptions "$(EXEMPTIONS)" $(TIER_ARGS) $(TARGET_ARGS)

test:
	@"$(PYTHON)" -m pytest -q --strict-config --strict-markers

lint:
	@"$(PYTHON)" -m ruff check .

format:
	@"$(PYTHON)" -m ruff format --check .

types:
	@"$(PYTHON)" -m mypy --strict catalog collect scoring gates tests

examples:
	@"$(PYTHON)" tests/check_examples.py

check: catalog test lint format types examples
