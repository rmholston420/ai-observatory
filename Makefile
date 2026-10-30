# AI Observatory — build/verify entry points (BUILD_SPEC.md Step 01).
# `make bootstrap` must work from a fresh clone (no .venv, no node_modules).

UV ?= uv
NPM ?= npm

# Host Postgres (B-02 resolution): the build sandbox connects to the host
# container `ao_pg` over the Docker bridge. Override with AIO_DATABASE_URL.
AIO_DATABASE_URL ?= postgresql+psycopg://ao:ao_build_pw_2026@172.17.0.1:8402/ai_observatory

.PHONY: help bootstrap lint typecheck test-unit test-frontend check test-db migrate migrate-down backup restore-test evaluate soak clean

help:
	@echo "Targets:"
	@echo "  make bootstrap      install backend (.venv via uv) + frontend (node_modules) deps"
	@echo "  make lint           ruff (backend) + eslint (frontend)"
	@echo "  make typecheck      mypy (backend) + tsc (frontend)"
	@echo "  make test-unit      offline unit tests (pytest + vitest; no network/model/DB)"
	@echo "  make test-frontend  frontend build + unit tests"
	@echo "  make check          lint + typecheck + all unit tests (offline; zero DB access)"
	@echo "  make migrate        alembic upgrade head against AIO_DATABASE_URL (host DB)"
	@echo "  make migrate-down   alembic downgrade -1 (one revision back)"
	@echo "  make test-db        integration tests against the real host DB (marked db)"
	@echo "  make evaluate       run evaluation suites (make evaluate SUITE=hard-gates|context|retrieval|multilingual|all)"
	@echo "  make soak           bounded real-source evaluation run (all suites, spec §22)"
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
	$(UV) run pytest -q -m "not db"
	cd frontend && $(NPM) test

migrate:
	AIO_DATABASE_URL=$(AIO_DATABASE_URL) $(UV) run alembic upgrade head

migrate-down:
	AIO_DATABASE_URL=$(AIO_DATABASE_URL) $(UV) run alembic downgrade -1

test-db:
	AIO_DATABASE_URL=$(AIO_DATABASE_URL) $(UV) run pytest tests/integration -m db -q

test-frontend:
	cd frontend && $(NPM) run build
	cd frontend && $(NPM) test

check: lint typecheck test-unit

backup:
	@AIO_DATABASE_URL="$$(python3 ops/db_url.py)"; \
	ts=$$(date +%Y%m%d-%H%M%S); \
	dst="var/backups/aio-$$ts"; \
	AIO_DATABASE_URL="$$AIO_DATABASE_URL" $(UV) run ao backup create --dest "$$dst"; \
	echo "backup written to $$dst"

restore-test:
	@test -n "$$AIO_BACKUP_MANIFEST" || { echo "set AIO_BACKUP_MANIFEST=<path>/manifest.json"; exit 2; }; \
	AIO_DATABASE_URL="$$(python3 ops/db_url.py)"; \
	AIO_DATABASE_URL="$$AIO_DATABASE_URL" $(UV) run ao backup restore \
		--manifest "$$AIO_BACKUP_MANIFEST" \
		--server "$$AIO_DATABASE_URL" \
		--db aio_restore_test

evaluate:
	@AIO_DATABASE_URL="$$(python3 ops/db_url.py)"; \
	AIO_DATABASE_URL="$$AIO_DATABASE_URL" $(UV) run ao evaluate run "$$(if [ -n "$$SUITE" ]; then echo "$$SUITE"; else echo all; fi)"

soak:
	@echo "soak: bounded real-source evaluation run (spec §22)"; \
	AIO_DATABASE_URL="$$(python3 ops/db_url.py)"; \
	AIO_DATABASE_URL="$$AIO_DATABASE_URL" $(UV) run ao evaluate run all

clean:
	rm -rf frontend/dist frontend/coverage .mypy_cache
	$(UV) run ruff cache purge || true
