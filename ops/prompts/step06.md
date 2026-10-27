# Step 06 — First vertical slice (import → store → parse → search → inspect)

Continue from Step 05. Work ONLY on Step 06 this turn. This is the first
END-TO-END slice — it must genuinely work, not just have types. Read first:
`AGENTS.md`, `BUILD_SPEC.md` Step 06 + §5 + the retrieval sections,
`implementation/STATUS.md` + `HANDOFF.md`.

## The pipeline (must actually execute, in order)
```
import → store → parse → search → inspect evidence
```

## Tasks (all six)
1. **Import one English document** — use the Step 05 safe-fetch/local-import
   path to bring one real English document in as raw evidence.
2. **Parse into blocks** — split into blocks with locators (Step 08 parser
   profile can be stubbed to Markdown/plain-text, but every block must resolve
   to the document version).
3. **Display original evidence in UI** — the frontend shows the original
   evidence (not a paraphrase), addressable per block.
4. **Search using lexical retrieval** — a keyword/lexical search over blocks
   (no embeddings required this step; pgvector is present but lexical is the
   acceptance path).
5. **Return evidence through CLI and API** — a search query returns the
   supporting evidence (block text + locator) via both the API and `ao` CLI.
6. **Create source/version history** — the import creates a source record and a
   document version; re-importing the same content does not create a new
   version (dedup via the artifact spine).

## Acceptance (build tests that PROVE the pipeline end-to-end)
- A test that imports a fixture document, parses it, searches a known term, and
  asserts the returned evidence block is the correct one with a resolvable
  locator. This is a LIVE pipeline test (mark `@pytest.mark.db` if it needs the
  throwaway db `ao_step06`).
- Source/version history: import same content twice → one version; import
  changed content → a new version linked to the source.

## House rules
- **App-level critic is OFF** — never call `/v1/classify`.
- **DB:** `172.17.0.1:8402`, user `ao`, pw `ao_build_pw_2026`; throwaway db
  `ao_step06` for DB-backed tests, dropped after.
- **This step must be REAL.** If a piece of the pipeline can't be made to run
  end-to-end, do NOT fake it — record the blocker in BLOCKERS.md and report it.
  Faking an end-to-end slice is the worst outcome.
- **Write once, verify once**; commit per increment. Mark STATUS.md only when
  the live pipeline test passes.

## Definition of done
The full `import → store → parse → search → inspect` chain runs and is proven
by a passing live test, `make check` green offline (pipeline test marked db),
STATUS/HANDOFF updated, committed. Only stop when the working tree is fully committed and the pipeline test passes; then report exactly what the slice
does and show the test output.
