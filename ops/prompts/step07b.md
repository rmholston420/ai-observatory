# Step 07 — increment 2/3: watched repo files + arXiv + web-page + Hugging Face connectors

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/collect/base.py  (Connector ABC, CollectionItem, run_collection)
- src/ai_observatory/collect/feeds.py  (a complete connector example)
- src/ai_observatory/collect/github_releases.py  (pagination + observe override)
- tests/test_collect.py  (the offline test pattern you must follow)

## What already exists (do not re-build)
The connector framework (increment 1, commit 2a78c98) is DONE and gate-green:
- `Connector` ABC: implement `parse_items(body: bytes, url: str) -> list[CollectionItem]`.
  Optional overrides: `request_urls(state, endpoint) -> list[str]`,
  `conditional_headers(state) -> dict[str,str]`,
  `observe(state, headers, url, *, item_count=None) -> None`.
- `run_collection(session, records, source, connector, policy, limits, *, fetcher=fetch_bytes) -> CollectionResult`
  handles fetching, 304/dedup, cursor, and visible failure. NEVER call it wrong;
  read base.py.
- **CRITICAL (AO-F18):** `store_fetched_bytes` (fetch/store.py) returns a
  `StoreResult` — NOT bytes. It belongs to the import path. Collection
  connectors NEVER use it: the orchestrator already stores item bodies via
  `records.publish_version`. Your job is ONLY `parse_items` (and optional
  overrides) + tests.
- New deps are FORBIDDEN. `feedparser`, `trafilatura`, `httpx`, stdlib are available.

## The 4 connectors to add (one module each under src/ai_observatory/collect/)
1. **watched_repo_files** — endpoint `owner/repo:path1,path2,...`. One request
   per file via the GitHub contents API
   (`https://api.github.com/repos/{o}/{r}/contents/{path}?ref=main`) with
   `Accept: application/vnd.github.raw+1`. Each 200 body is ONE verbatim
   evidence document, stable_key `repo-file:{owner}/{repo}:{path}`.
2. **arxiv_metadata** — endpoint is an arXiv query string
   (e.g. `cat:cs.LG` or `all:transformers`). Fetch
   `http://export.arxiv.org/api/query?search_query={query}&max_results=50`
   (Atom XML — use `feedparser`, same as feeds.py). One item per entry:
   stable_key = arXiv id (strip the `http://arxiv.org/abs/` prefix from guid),
   title = entry title, raw_bytes = the entry's raw summary + title + id
   (deterministic text), external_identifier = arXiv id, published_at/modified_at
   from entry dates.
3. **web_page** — endpoint is a page URL. `request_urls` returns `[endpoint]`.
   `parse_items` extracts the main text: try `trafilatura.extract(html,
   include_comments=False)`; on falsy result fall back to a minimal
   stdlib regex strip of `<script>/<style>` tags and `<p>` text. ONE item:
   stable_key `web:{sha256(url)[:16]}`, media_type `text/plain`, title =
   extracted `<title>` or the URL.
4. **huggingface** — endpoint `datasets/{org}/{name}` or `models/{org}/{name}`.
   Fetch `https://huggingface.co/api/{kind}/{org}/{name}` (JSON metadata,
   always present for a valid repo). One item: stable_key
   `hf:{kind}:{org}/{name}`, raw_bytes = `json.dumps(data, sort_keys=True)`
   utf-8, title = `data.get("name")` or the endpoint, media_type
   `application/json`, external_identifier = `{kind}/{org}/{name}`.

## Tests (mandatory — offline only, mirror tests/test_collect.py)
One test file `tests/test_collect_increment2.py` using the same
`make_sqlite_engine` + injectable-fetcher pattern (canned bodies per URL; a
`SafeFetchError` for failures). Per connector: (a) parse_items on a realistic
payload; (b) full `run_collection` cycle collects N documents; (c) identical
rerun is all-skipped (no duplicate versions); (d) for watched_repo_files:
multiple files → multiple documents; a 404 for one file → visible error +
partial coverage; (e) web_page: trafilatura path AND fallback path.

## Definition of done (all must hold)
- `uv run pytest -q -m "not db"` green (existing + new)
- `uv run ruff check src tests` and `uv run ruff format --check src tests` clean
- `uv run mypy` clean (if a third-party module lacks stubs, add a
  `[[tool.mypy.overrides]]` entry in pyproject.toml like feedparser)
- Commit with message starting `step07 increment 2:`.

Work in small steps: one connector + its tests at a time, run the gate after
each. If a payload shape differs from reality, prefer the simplest
deterministic mapping and note it in the module docstring — do NOT invent
extra abstraction layers.
