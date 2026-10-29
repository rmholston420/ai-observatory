# Step 17 — Living encyclopedia (§20)

**Design anchors (BUILD_SPEC.md §20)**
- §20.1 page structure: 15 fixed sections (Title, Scope, Definition,
  Current approaches, Mechanisms, Implementation notes, Trade-offs,
  Failure modes, Evidence summary, Disagreements, Recent changes,
  Project implications, Open questions, Source coverage, Freshness and
  review state).
- §20.2 citation contract: every factual paragraph references supporting
  claim/evidence IDs; generated content may not cite a nonexistent claim,
  an inaccessible artifact as if readable, an unrelated source, or another
  generated page as its sole evidence.
- §20.3 human edits: separate human-note blocks; never overwrite silently.
- §20.4 refresh: recompile when a supporting claim changes, a translation
  changes materially, new relevant evidence arrives, a source is retracted,
  a taxonomy assignment changes, or the review interval expires. Never
  rebuild the whole encyclopedia for one document.
- §20.5 export: `wiki/{topics,entities,research,changes,manifests}` with
  stable IDs + snapshot metadata. Export is a view, not the DB.

**Existing substrate (verified on disk, 2026-10-29)**
- Tables `topic_pages` (id, workspace, title, created_at/by) and
  `topic_page_versions` (content_artifact_id, supporting_claims JSONB,
  freshness JSONB, revision, uq per page+revision) already exist in the
  spine migration (c83ce720201b) — §7.6 "filled by later steps".
- Compile inputs: `taxonomy.assignments_of` (concept→claims/entities),
  `claims.ledger.current_status` + CLAIM_STATUSES, `ClaimAssertionModel`
  (subject/predicate/typed_object/applicability), `ClaimEvidenceModel`
  (stance, verification, span, block refs), `contradiction.scan_contradictions`
  / `ContradictionProposalModel`, `publication.snapshot_descriptor`,
  `Records.publish_version`, `ArtifactStore.put` (content-addressed).
- `entities/taxonomy.py`: `create_concept`, `concept_in_workspace`,
  `assign`, `assignments_of`, `propose_change`, `apply_change`.

**Package**: `src/ai_observatory/encyclopedia/` (new — spec §7 tree lists
`synthesis/`; using `encyclopedia/` since pages+synthesis+export+refresh
are one subsystem; note in plan).

## Inc 1 — Topic templates + page lifecycle (§20.1, §20.3 storage)
- `templates.py`: `PAGE_SECTIONS` (exact 17, ordered), `empty_template()`
  (all sections present, honest empty markers — a missing section is a
  validation error later, never an implicit blank), `render_template`
  (pure: section map → markdown skeleton with stable `<!-- section: X -->`
  anchors).
- `pages.py`: `create_page` (idempotent per workspace+casefolded title,
  returns existing), `page_versions`, `latest_version`,
  `add_human_note` / `list_human_notes` / `remove_human_note` (new table
  `topic_page_notes`: page FK CASCADE, section, note, created/updated by,
  optimistic: note has its own id — edits REPLACE the row's note text,
  never delete-and-recreate, so note IDs are stable references).
- Migration: `topic_page_notes` + unique (page_id, section, note_id n/a)
  — unique per (page, section, created_by, note) NOT required; notes are
  appendable rows.
- Tests: 8 offline (template shape/order, idempotent create, note add/
  list/remove, note stable id on edit, workspace scoping) + 1 live.

## Inc 2 — Claim-grounded synthesis + citation validation (§20.2)
- `synthesis.py`: `compile_page(session, ws, page, *, concept=None)` —
  deterministic: gather assigned claims (via taxonomy concept or page's
  recorded concept), render each section from ledger data only:
  - Definition/Current approaches/Mechanisms ← assertions grouped by
    predicate family, each paragraph carries `claims:[cids] evidence:[eids]`
    support metadata (JSON sidecar, not prose).
  - Disagreements ← open contradiction proposals touching page claims
    (NEVER auto-resolved; visible per §20.1 + acceptance).
  - Evidence summary ← per-claim stance/verification counts.
  - Source coverage ← distinct sources via evidence→block→document→source.
  - Freshness ← compile timestamp + snapshot descriptor.
  - Sections with NO supporting claim get the honest "no admitted
    evidence" marker — never fabricated prose.
- `citations.py`: `validate_citations(packet, session, ws)` — §20.2 four
  refusals as errors: nonexistent claim id; artifact id with no row /
  quarantined (inaccessible as if readable); source not reachable from a
  cited claim's evidence chain (unrelated source); sole evidence = another
  `topic_page_versions` artifact (generated citing generated).
- `publish_page_version` (writes artifact + version row with
  supporting_claims manifest + freshness; revision monotonic; refuses to
  publish a page that fails citation validation).
- Tests: 10 offline (each section's grounding, honest empties, all four
  citation refusals, revision monotonic, no-claim section honesty) + 3 live.

## Inc 3 — Generated/human separation render (§20.3)
- `render.py`: `render_page(session, ws, page)` → final markdown =
  generated version content with human-note blocks spliced under their
  section anchors (`> [Human note, <by>, <updated>] …`), note blocks are
  NEVER inside the generated artifact (separation by construction);
  `human_notes_only` export. Regeneration (inc 4) leaves notes untouched
  by construction — test asserts note text + ids byte-identical across a
  recompile.
- Tests: 6 offline + 1 live (note survives two recompiles).

## Inc 4 — Dependency-based refresh (§20.4)
- `refresh.py`: `dependency_manifest(page)` — sorted list of
  {kind: claim|evidence|contradiction|translation|source|assignment,
  id, digest}: per supporting claim its status + assertion/evidence
  digests + open contradictions + source revocations + taxonomy
  assignments. `compile:{topic_id}:{sha256(manifest)}` identity per §9.4.
  `stale_pages(ws)` → pages whose stored manifest hash ≠ current.
  `refresh_page(ws, page)` → recompile+publish only stale pages;
  `refresh_workspace(ws)` → all stale (still per-page, never
  whole-encyclopedia rewrite). Retracted source / changed status / new
  evidence / assignment change each flip staleness — one event, one page.
- Tests: 8 offline (manifest determinism, each of the 6 invalidation
  triggers, non-stale page untouched, two pages sharing a claim both
  stale) + 2 live.

## Inc 5 — Markdown export (§20.5)
- `export.py`: `export_wiki(session, ws, out_dir)` →
  `wiki/topics/<slug>-<id8>.md` (rendered page), `wiki/entities/` (entity
  pages: names + relationships + assigned claims),
  `wiki/changes/` (recent page versions: manifest, freshness, support),
  `wiki/manifests/<page_id>.json` (snapshot metadata: page id, revision,
  manifest hash, snapshot descriptor, exported_at), `wiki/README.md`
  (index + "export is a view" disclaimer). Stable IDs in filenames +
  frontmatter. Deterministic for a fixed snapshot (sorted, no wall clock
  inside artifacts — exported_at only in manifest).
- Tests: 6 offline (tree shape, stable ids, determinism, disclaimer,
  entity page grounding, manifest parity) + 1 live.

## Gates
- `make check` GATE_EXIT=0 after each increment (offline).
- Live acceptance on PG after inc 5: seed → compile → note → recompile
  (note survives) → change one claim → only that page refreshes → export
  tree valid. Recorded in STATUS.md.

## Acceptance mapping (spec)
- "Factual paragraphs have valid support" → inc 2 sidecar + validation.
- "Contradictions remain visible" → inc 2 Disagreements section.
- "Human notes survive regeneration" → DONE: `test_human_notes_survive_regeneration`
  (offline) + `test_acceptance_note_survives_refresh_on_postgres` (live PG),
  both in `0944b63`.
- "One source change refreshes only affected pages" → DONE: inc 3 trigger tests
  (`test_refresh_due_pages_touched_only`) + live acceptance.

## Gate / test status
- [x] final: gate green (ruff + mypy + offline suite) + all 5 acceptance criteria
  verified. Step 17 DONE `0944b63`/`34cecc7`.
