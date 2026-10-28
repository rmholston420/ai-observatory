# Step 09 closure checklist (spec §13 multilingual pipeline)

Acceptance line → verification action (host-side, independent).

1. Language detection at document and block level, recorded tag/script/
   mixed/detector+version/uncertainty/manual override
   → `make test-db` (assess tests) + live smoke: en/de/ru/zh/ja, code
   excluded, empty → und. [DONE inc1 — 22 tests, live smoke passed]
2. Unsupported language: retain original, mark untranslated, enqueue review,
   keep discoverable, no unsupported English facts
   → assess.py retains `und` rows untranslated; review queue picks them up
   (inc4 tests). [VERIFY at closure]
3. §13.4 Translator Protocol, transport adapters separate, no OpenAI-only
   assumption
   → translator.py Protocol + LocalLLMTranslator (configurable base_url) +
   StubTranslator; tests use Stub only. [DONE inc3]
4. §13.5 protected content: code, identifiers, flags, package/API names,
   paths, URLs, versions, hashes, equations, numbers+units
   → protect.py regex classes; live roundtrip tests incl. special chars.
   [DONE inc2 — 13 tests]
5. §13.6 versioned glossary, append-only, active snapshot pinned by run
   → live tests: revision supersede, idempotent same-revision, snapshot
   latest-only, language filter, workspace isolation. [DONE inc2 — 6 live]
6. §13.7 deterministic validation: protected-token preservation, number+unit
   consistency, section completeness, truncation, table dims, code-block
   integrity, version integrity, output language
   → validate.py per-check tests (positive+negative). [INC4]
7. §13.8 review states NOT_REQUIRED…SUPERSEDED; no self-confidence as
   calibrated probability
   → review.py state machine + apply_review_decision live tests; code has
   no confidence-score field anywhere. [INC4]
8. Translation runs + per-block alignment recorded (runs, translated_blocks,
   alignments, findings)
   → live tests: run spine rows, idempotent re-complete, partial status.
   [DONE inc3 — 6 live]
9. Gate: `make check` green (offline) + `make test-db` green (live).

Scoreboard on closure: inc1 313a53a, inc2 a72fe37, inc3 4ebb6f1, inc4 TBD.
