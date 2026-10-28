# Step 10 — increment 2 of 4: near-duplicate candidates + event clusters (spec §14.1)

You are working in /workspace, a green tree (git tree clean, `make check` passes
on the host). READ the real files first — the real code wins, never invent APIs:

- src/ai_observatory/dedup/identity.py + __init__.py — increment 1 (RELATIONS,
  normalize_external_id, ExternalIdentityModel usage). Follow its style.
- src/ai_observatory/db/models.py — ExternalIdentityModel (increment 1,
  workspace_id/external_system/external_id/normalized_id), DocumentVersionModel
  (raw_digest, normalized_digest), ContentBlockModel (read its text column
  name), OriginGroupModel (already exists: id/label — USE it as the event
  cluster container, do not create a parallel cluster table).
- tests/integration/conftest.py — cleanup fixture deletes the spine in FK
  order; EXTEND it (new tables' rows must be deleted BEFORE the rows they
  reference).
- BUILD_SPEC.md §14.1 (five levels — this increment covers level 3 "near
  duplicate" and level 4 "development"), §14.2 (candidates never erase
  originals), §14.5 (required tests).

Build:

1. Alembic migration (next revision after f1a2b3c4d5e6):
   - `near_duplicate_candidates`: id UUID pk, workspace_id FK RESTRICT,
     version_a_id + version_b_id FK document_versions (ON DELETE CASCADE),
     fingerprint_a + fingerprint_b String(16) NOT NULL (hex simhash),
     hamming_distance Integer NOT NULL, state String(32) NOT NULL default
     'candidate' (candidate|confirmed|rejected), basis JSONB NOT NULL
     default '{}', created_at, schema_version. Unique
     (workspace_id, version_a_id, version_b_id). Enforce version_a_id <
     version_b_id (by UUID text) in the code that inserts, so each pair has
     exactly one row.
   - `event_cluster_members`: id UUID pk, cluster_id FK origin_groups.id
     (ON DELETE CASCADE), document_id FK documents.id (ON DELETE CASCADE),
     basis JSONB NOT NULL default '{}', created_at, schema_version. Unique
     (cluster_id, document_id).
2. src/ai_observatory/dedup/near_duplicate.py:
   - simhash(text: str, *, shingle: int = 5) -> int: 64-bit SimHash over
     character shingles (word-split not required; use character n-grams of
     the whitespace-normalized, casefolded text). Deterministic stdlib-only
     (hash() is forbidden — it is salted per process; use hashlib.md5/sha256
     on the shingle bytes, truncate to 64 bits).
   - hamming_distance(a: int, b: int) -> int (64-bit).
   - CANDIDATE_THRESHOLD = 3 (hamming ≤ 3 → candidate).
   - scan_near_duplicates(session, *, workspace, threshold: int =
     CANDIDATE_THRESHOLD) -> list[NearDuplicateCandidateModel]: over all
     version pairs in the workspace (compare normalized_digest first — only
     pairs whose digests differ reach the simhash stage; identical digests
     are EXACT duplicates, handled by increment 1, not near-duplicates).
     Reads block text via a single GROUP_CONCAT-style aggregation per
     version (or fetch blocks per version — N is small; keep it O(n²) in
     versions but one query per version for text). INSERT idempotent:
     existing (workspace, a, b) rows are skipped, not re-inserted and not
     re-scored. Flush not commit. Returns newly inserted rows.
   - confirm_candidate(session, *, candidate, state: str) -> candidate:
     state must be in {'confirmed','rejected'} else ValueError.
3. src/ai_observatory/dedup/clustering.py:
   - cluster_by_shared_identity(session, *, workspace) -> list[OriginGroupModel]:
     union-find over documents sharing at least one normalized external
     identity (same external_system + normalized_id) OR linked via a
     confirmed NearDuplicateCandidateModel (either version's document).
     Each connected component with ≥2 documents becomes an OriginGroupModel
     (label = f"event-cluster:{smallest doc stable_key}", idempotent:
     existing members are not re-added; a document already in a cluster is
     not split into a second cluster). Single documents get no cluster.
     Flush not commit.
4. Tests:
   - tests/test_dedup_near.py (offline, pure): simhash of identical text →
     hamming 0; text with one-word change → hamming ≤ 3; entirely different
     text → hamming > 3 (use ≥30 words of different prose to make it
     robust); hamming_distance known-answer case (0x0 vs 0x1 → 1); simhash
     is deterministic across calls and NOT affected by dict hashing (run
     twice in-process, equal).
   - tests/integration/test_dedup_clusters_live.py (db-marked, live):
     (a) two versions with nearly-identical text (identical except one word)
     → scan_near_duplicates returns exactly one candidate (a<b ordering),
     second scan returns zero new rows (idempotent); (b) two versions with
     the same raw bytes (identical digest) → NOT a near-duplicate candidate
     (exact-dedup territory); (c) two unrelated versions → no candidate;
     (d) three documents all sharing the same arxiv external identity →
     cluster_by_shared_identity yields one OriginGroup with three members,
     re-run adds nothing; a fourth document with a unique identity stays
     unclustered. Unique namespaces via unique_bytes fixture.

Constraints: no new third-party deps, stdlib only (hashlib ok), mypy strict
clean, ruff clean+formatted, existing tests green. When done run:
`uv run pytest -q -m "not db"`; then with AIO_DATABASE_URL exported
`uv run pytest -q -m db`; then `uv run ruff check src tests && uv run mypy
src`. Commit: "step10 increment 2: near-duplicate candidates (simhash) +
event clusters via shared identity (spec 14.1)". Report: files, test counts,
deviations.
