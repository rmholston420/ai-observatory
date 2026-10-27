# Step 07 — increment 1/4: connector framework + RSS/Atom + GitHub releases

Step 06 is COMPLETE and the tree is GREEN. You are building Step 07 (scheduled
collection), increment 1 ONLY. Scope: a small connector framework, the RSS/Atom
connector, the GitHub-releases connector, and conditional-response dedup. Do NOT
build the arXiv / web-page / HuggingFace connectors or the scheduler loop —
those are later increments.

## READ THE REAL FILES FIRST — they are the API reference

If your plan conflicts with the real code, THE REAL CODE WINS. Do not guess
signatures; read:

- `src/ai_observatory/fetch/store.py` — `store_fetched_bytes(session, source, *, url, policy, limits, store, verify=True) -> StoreResult` (ok / observation_id / artifact_id / sha256 / reason). Never raises for refusal/limit/transport.
- `src/ai_observatory/fetch/policy.py` — `FetchPolicy`, `PolicyError`.
- `src/ai_observatory/fetch/limits.py` — `ResponseLimits`, `LimitExceeded`.
- `src/ai_observatory/db/records.py` — `Records(session, artifact_root)`; `create_source(workspace, *, connector_type, endpoint, ...)`, `create_document(workspace, source, *, stable_key, canonical_identifiers, title)`, `get_document(workspace, stable_key)`, `add_location(document, *, url, external_identifier, kind)`, `publish_version(document, *, raw_bytes, source_published_at, source_modified_at, media_type) -> DocumentVersionModel` (duplicate digests on the same document are IDEMPOTENT — it returns the existing row).
- `src/ai_observatory/db/models.py` — `SourceModel` (has `connector_type`, `endpoint`), `ConnectorStateModel` (`source_id` unique, `cursor`, `etag`, `last_modified`, `last_success_at`, `backfill_window`, `coverage_status`).
- `src/ai_observatory/jobs/service.py` + `jobs/worker.py` — existing job/worker substrate (you do NOT need to build a scheduler in this increment; connectors are synchronous callables a future scheduler invokes).
- `tests/integration/conftest.py` + `tests/integration/test_fetch_live.py` — live-test fixtures (`db_session`, `records`, `cleanup`, `unique_bytes`, `tmp_path`).

`feedparser` (RSS/Atom) and `httpx` are ALREADY pinned dependencies — use them.
Do NOT add new dependencies to pyproject.toml.

## What to build

1. `src/ai_observatory/collect/__init__.py` exporting the public names.
2. `src/ai_observatory/collect/base.py`:
   - `CollectionItem` dataclass: `stable_key`, `title` (optional), `raw_bytes`, `media_type`, `url` (optional), `published_at` (optional datetime), `modified_at` (optional), `external_identifier` (optional).
   - `CollectionResult` dataclass: `collected` (int items published), `skipped` (int unchanged/duplicates), `errors` (list[str]).
   - `Connector` protocol/ABC: `name: str` and `def collect(self, session, records, source, state) -> list[CollectionItem]` plus `def apply_headers(self, request_headers: dict[str,str], state) -> None` (injects `If-None-Match`/`If-Modified-Since` from `ConnectorStateModel`). A `CollectContext` or plain args — your choice, keep it simple and mypy-clean.
   - `def run_connector(session, records, source, connector, store, policy, limits) -> CollectionResult` — orchestrator: fetch via `store_fetched_bytes` for the source's `endpoint`, parse items with the connector, then for each item: `get_document` by stable_key → create if missing (+`add_location`) → `publish_version` (idempotent on duplicate digest). Count collected vs skipped (skipped = publish_version returned an existing row). Update `ConnectorStateModel` (`last_success_at`, `coverage_status="ok"`). On fetch failure return `CollectionResult` with the error string and `coverage_status="error"` — NEVER raise for a failed fetch (spec: failed collection is visible).
3. `src/ai_observatory/collect/feeds.py`: `RssAtomConnector` — parse the fetched body with `feedparser`; map entries to `CollectionItem` (stable_key = guid or link or entry title; raw_bytes = entry content/summary; published_at from entry date). `name = "rss-atom"`.
4. `src/ai_observatory/collect/github_releases.py`: `GithubReleasesConnector` — fetch `https://api.github.com/repos/{owner}/{repo}/releases` (owner/repo parsed from the source `endpoint`, e.g. `owner/repo`); map releases to `CollectionItem` (stable_key = tag_name; raw_bytes = release body JSON; published_at from published_at). Respect `etag` via `apply_headers`. `name = "github-releases"`.
5. Tests (OFFLINE, in `tests/` NOT `tests/integration/`):
   - `tests/test_collect_base.py` — `run_connector` against an in-memory/SQLite-or-stub session: dedup (same item twice → collected=1, skipped=1), fetch-failure → CollectionResult with error (no raise), new document gets a location.
   - `tests/test_collect_feeds.py` — feed `run_connector`/`RssAtomConnector` with a fixture feed string (no network): items mapped correctly, stable keys stable.
   - `tests/test_collect_github.py` — GitHub mapping with a fixture JSON payload (no network).

## Gate (must be green before you stop)

- `uv run ruff check --fix .` and `uv run ruff format .` clean
- `uv run mypy` clean
- `uv run pytest -q -m "not db"` all pass
- Python 3.12, PEP 695 generics required by ruff UP047/UP049 if you add generics (TypeVar name must NOT start with underscore).
- `from typing import Protocol` (NOT collections.abc) if you use Protocol.

Do not commit — leave the tree modified; the supervisor commits after the gate.
