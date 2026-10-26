# AI Observatory — build/verify entry points (BUILD_SPEC.md Step 01).
# `make bootstrap` must work from a fresh clone (no .venv, no node_modules).

UV ?= uv
NPM ?= npm

.PHONY: help bootstrap lint typecheck test-unit test-frontend check clean

help:
	@echo "Targets:"
	@echo "  make bootstrap      install backend (.venv via uv) + frontend (node_modules) deps"
	@echo "  make lint           ruff (backend) + eslint (frontend)"
	@echo "  make typecheck      mypy (backend) + tsc (frontend)"
	@echo "  make test-unit      offline unit tests (pytest + vitest; no network/model/DB)"
	@echo "  make test-frontend  frontend build + unit tests"
	@echo "  make check          lint + typecheck + all unit tests"
	@echo "  make clean          remove build artifacts (keeps deps)"

bootstrap:
	$(UV) sync
	cd frontend && $(NPM) install --no-audit --no-fund

lint:
	$(UV) run ruff check src tests
	$(UV) run ruff format --check src tests
	cd frontend && $(NPM) run lint

typecheck:
	$(UV) run mypy
	cd frontend && $(NPM) run typecheck

test-unit:
	$(UV) run pytest -q
	cd frontend && $(NPM) test

test-frontend:
	cd frontend && $(NPM) run build
	cd frontend && $(NPM) test

check: lint typecheck test-unit

clean:
	rm -rf frontend/dist frontend/coverage .mypy_cache
	$(UV) run ruff cache purge || true
