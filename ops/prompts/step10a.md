# Step 10 — increment 1 of 4: stable external identities + exact content dedup (spec §14.1)

You are working in /workspace, a green tree (git tree clean, `make check` passes
on the host). READ the real files first — the real code wins, never invent APIs:

- src/ai_observatory/db/models.py — DocumentModel (stable_key,
  canonical_identifiers JSONB), DocumentLocationModel (url,
  external_identifier, kind), DocumentVersionModel (NOTE: it carries
  raw_digest and normalized_digest as String(64) directly — group by those,
  no artifact join needed), SourceModel, ContentBlockModel (text column —
  read its exact name). Note OriginLinkModel already exists with relation
  vocabulary "same_origin|derives_from|unknown" — you will WIDEN it.
- src/ai_observatory/db/records.py — Records(session, artifact_root) with
  create_document/get_document/add_location/publish_version (read the exact
  signatures and what publish_version stores — does the version row already
  carry a content sha256? use it if so).
- tests/integration/conftest.py — fixtures records/db_session/cleanup/
  unique_bytes; the cleanup fixture deletes the spine in FK order (read it and
  EXTEND it for any new tables you add, in the right FK order).
- BUILD_SPEC.md §14.1 (five levels), §14.2 (never destructive merges),
  §14.4 (support accounting vocabulary), §14.5 (required tests).
- src/ai_observatory/db/records.py + one existing integration test
  (tests/integration/test_evidence_live.py) for the live-test style.

Build:

1. Alembic migration (next revision after e5b7a2c91d44):
   - New table `external_identities`: id UUID pk, workspace_id FK RESTRICT,
     document_id FK CASCADE, external_system (String, e.g. "github",
     "arxiv", "doi"), external_id (String), normalized_id (String),
     first_seen_at, last_seen_at, schema_version. Unique
     (workspace_id, external_system, normalized_id).
   - Widen `origin_links.relation` CHECK-free (it's plain String(32)) —
     instead add a new table `origin_evidence`: id, origin_link_id FK
     CASCADE, evidence_kind (String: url_match|external_id_match|
     canonical_url_match|content_hash_match|fingerprint_match|
     translator_declaration), detail JSONB, created_at. (Do NOT change the
     existing relation column's data; widen the VOCABULARY in code only.)
2. src/ai_observatory/dedup/__init__.py + identity.py:
   - RELATIONS = ("ORIGINAL_ANNOUNCEMENT", "TRANSLATION_OF", "MIRROR_OF",
     "SYNDICATED_FROM", "REPORTS_ON", "QUOTES",
     "INDEPENDENT_REPRODUCTION", "INDEPENDENCE_UNKNOWN")
   - normalize_external_id(system, raw) -> str: scheme per system (doi →
     lowercase strip "doi:" prefix; arxiv → lowercase; github → lowercase
     owner/repo; url → strip trailing slash, lowercase host, drop
     common tracking params utm_*) — deterministic, stdlib only.
   - register_identity(session, records, *, workspace, document, system,
     raw_id) -> ExternalIdentityModel (upsert by normalized_id, bump
     last_seen_at; idempotent).
   - match_by_external_id(session, *, workspace, system, raw_id) ->
     DocumentModel | None.
   - exact_content_duplicates(session, *, workspace) -> list[tuple[DocumentVersionModel,
     DocumentVersionModel]]: versions whose artifact sha256 is identical,
     grouped, returned as pairs (deterministic order).
   - exact_normalized_duplicates(session, *, workspace,
     normalizer: Callable[[str], str] | None = None) -> list[...]: same but on
     normalized text (whitespace-collapsed lowercase by default) fetched
     from block text — implement by joining content blocks; default
     normalizer is whitespace collapse + casefold.
   No LLM, no network. Flush not commit.
3. Tests:
   - tests/test_dedup_identity.py (offline, pure functions): normalize
     cases for doi/arxiv/github/url; RELATIONS has exactly the 8 members.
   - tests/integration/test_dedup_identity_live.py (db-marked, live):
     two documents with the same external identity (doi) →
     match_by_external_id finds the document; reprocessing (calling
     register_identity twice) does NOT create a second row and does NOT
     change first_seen_at; two versions with identical artifact bytes →
     exact_content_duplicates returns exactly one pair; a copied document
     (same normalized text, different source) is found by
     exact_normalized_duplicates.

Constraints: no new third-party deps, mypy strict clean, ruff clean+formatted,
existing tests green. When done run: `uv run pytest -q -m "not db"`; then with
AIO_DATABASE_URL exported `uv run pytest -q -m db`; then
`uv run ruff check src tests && uv run mypy src`. Commit:
"step10 increment 1: external identities + exact content dedup (spec 14.1)".
Report: files, test counts, deviations.
