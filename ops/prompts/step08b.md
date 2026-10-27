# Step 08 — increment 2/2: profile selection, parser-upgrade parse runs, quarantine + limits

READ THE REAL FILES FIRST — they are the API reference; if this prompt
conflicts with them, REAL CODE WINS:
- src/ai_observatory/pipeline/evidence.py — `import_and_parse(session, records, *, workspace, source, target, allowed_roots, title=None, media_type=None) -> ImportParseResult`. NOTE THE REAL CURRENT BEHAVIOR: it selects `get_profile(MARKDOWN_PROFILE_NAME)` at a fixed line (~160), and when the version already exists it RETURNS EARLY (`reused_version=True`) WITHOUT creating a parse run.
- src/ai_observatory/parsing/__init__.py — `get_profile(name, version=None)`; `MARKDOWN_PROFILE_NAME`, `HTML_PROFILE_NAME`, `HTML_PROFILE_VERSION`
- src/ai_observatory/parsing/base.py — `ParsedDocument.config_hash` (sha256 of `name@version`, 16 hex chars)
- src/ai_observatory/db/models.py — `ParseRunModel` (parser_name, parser_version, config_hash, status, error, started_at, finished_at), `ContentBlockModel`
- src/ai_observatory/db/artifacts.py — `ArtifactStore.quarantine(artifact)` (sets integrity_state=corrupted + quarantined_at)
- tests for import_and_parse (find them; copy their offline SQLite pattern)

## Deliverables (one at a time; `make check` after each)

1. **Profile selection** (parsing/__init__.py or a new small module):
   - `select_profile(media_type: str | None) -> ParseProfile` — pure,
     deterministic: media types starting with `text/html` or `application/xhtml`
     → HtmlProfile; everything else (including None) → MarkdownProfile.
   - `import_and_parse` gains an optional `parser_profile: str | None = None`
     kwarg: when given, `get_profile(parser_profile)` is used (KeyError
     propagates — fail loudly, per the registry contract); when None,
     `select_profile(media_type)` decides. Replace the hardcoded
     `get_profile(MARKDOWN_PROFILE_NAME)` line.
2. **Parser upgrades create NEW parse runs** — the acceptance rule.
   Change the early-return path in `import_and_parse`: when the version is
   reused, check for an existing COMPLETED parse run on that version whose
   config_hash equals the would-be profile's config_hash
   (`get_profile(...).config_hash` without parsing). If one exists → return
   the reused result as today (no new run). If NOT (profile changed, or a
   previous run failed) → run the parse for the selected profile and record a
   NEW ParseRunModel + blocks (multiple parse runs per version are normal —
   they share input_version_id; blocks hang off their own parse run).
   Never delete old runs.
3. **Quarantine + resource limits** (spec: malformed documents do not crash
   workers; a bounded parse surface):
   - Module-level defaults + optional ctor/kwarg params (no new env plumbing
     needed): `MAX_PARSE_BYTES = 5 * 1024 * 1024`, `MAX_BLOCKS = 20000`.
   - Before parsing: if `len(body) > MAX_PARSE_BYTES` → do NOT parse; record
     a ParseRunModel with status="quarantined", error="size-limit", and
     return an ImportParseResult that makes the quarantine VISIBLE (add a
     `quarantined: bool = False` + `quarantine_reason: str | None = None`
     field to ImportParseResult — check its real shape first).
   - During/after parsing: if the profile raises ValueError (undecodable) or
     returns > MAX_BLOCKS blocks → status="quarantined" with the reason
     string, NO content blocks recorded, and the result carries the same
     visible quarantine fields. The function must NOT raise for these two
     conditions — the worker must survive them.
   - A quarantined version stays in the artifact store (do not call
     ArtifactStore.quarantine on the artifact itself — that flags BYTES
     integrity, not parseability; the parse-run row is the record).
4. **Tests** — extend the existing import_and_parse test file (copy its
   offline pattern):
   - select_profile: html → HtmlProfile, text/markdown/None → MarkdownProfile.
   - `parser_profile="html"` kwarg overrides for an HTML body; unknown name
     → KeyError.
   - **upgrade rule**: import same file twice with default profile → 1 parse
     run; then import again with `parser_profile="html"` (or the other way)
     → 2 parse runs on the SAME version, old run untouched, new run
     completed with its own blocks; importing the same profile again → still
     2 (idempotent).
   - **quarantine**: body > MAX_PARSE_BYTES (use a small injected limit,
     don't write 5MB) → result.quarantined True, parse run status
     "quarantined", no crash; undecodable bytes for the markdown profile →
     quarantined, no crash; > MAX_BLOCKS (tiny injected limit on a list-heavy
     doc) → quarantined, no blocks recorded, no crash.
   - normal happy path unchanged: 1 completed run, blocks recorded.

Gate: `make check` green before committing. One commit.
