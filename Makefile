# LeadAtlas developer entry points. See docs/spec/11-quality.md section 2.
# Every backend command runs inside backend/ through uv.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

BACKEND := backend
UV := uv run --directory $(BACKEND)
COMPOSE := docker compose

# pytest exits with code 5 when a marker selects zero tests; that is not a failure here
# because the db and browser suites are still empty in Phase 0.
PYTEST_ALLOW_EMPTY = rc=0; $(1) || rc=$$?; if [ $$rc -eq 5 ]; then echo "no tests collected"; exit 0; fi; exit $$rc

# Coverage gates per module group (11-quality.md section 2); cli and bootstrap are excluded.
GATE_85 := domain maps coverage enrich scoring reliability export opendata
GATE_80 := storage jobs api outreach
comma := ,
empty :=
space := $(empty) $(empty)
gate_include = $(subst $(space),$(comma),$(foreach m,$(1),src/leadatlas/$(m)/*))

.PHONY: help setup fmt lint types test test-slow test-db test-browser coverage check smoke up down openapi

help: ## List targets
	@grep -E '^[a-z-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-14s %s\n", $$1, $$2}'

setup: ## Install backend dependencies and pre-commit hooks (frontend once it exists)
	uv sync --directory $(BACKEND)
	$(UV) pre-commit install
	@if [ -d frontend ]; then \
		echo "frontend tooling is not available until Phase 2; skipping pnpm install"; \
	fi

fmt: ## Format and auto-fix lint findings
	$(UV) ruff format .
	$(UV) ruff check --fix .

lint: ## Check formatting, lint rules and import contracts
	$(UV) ruff format --check .
	$(UV) ruff check .
	$(UV) lint-imports

types: ## Run mypy in strict mode
	$(UV) mypy

test: ## Unit and integration tests without db, browser, live or slow tests, with coverage data
	$(UV) pytest -m "not db and not browser and not live and not slow" --cov --cov-report=

test-slow: ## Slow tests only (e.g. the 200,000-row export memory test); not part of check
	@$(call PYTEST_ALLOW_EMPTY,$(UV) pytest -m "slow and not db and not browser and not live")

test-db: ## Database tests (starts the compose db service if needed)
	@if ! $(COMPOSE) ps --status running db 2>/dev/null | grep -q db; then $(COMPOSE) up -d --wait db; fi
	@$(call PYTEST_ALLOW_EMPTY,$(UV) pytest -m db)

test-browser: ## Browser tests (need Google Chrome)
	@$(call PYTEST_ALLOW_EMPTY,$(UV) pytest -m browser)

coverage: ## Enforce the per-module coverage gates on data from `make test`
	$(UV) coverage report --fail-under=85 --include='$(call gate_include,$(GATE_85))'
	$(UV) coverage report --fail-under=80 --include='$(call gate_include,$(GATE_80))'

check: lint types test coverage ## Everything CI's backend-lint and backend-test jobs run

smoke: ## Live smoke test against the real internet (manual only)
	@echo "make smoke is not available until Phase 1 (no live tests exist yet)"

up: ## Start the database
	$(COMPOSE) up -d --wait db

down: ## Stop all compose services
	$(COMPOSE) down

openapi: ## Export the OpenAPI document for the frontend type generator
	@echo "make openapi is not available until Phase 2 (the API does not exist yet)"
