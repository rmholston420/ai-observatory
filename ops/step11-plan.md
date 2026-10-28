# Step 11 — Claim ledger: increment plan

Schema already exists (Step 02): claims, claim_assertions, claim_evidence,
claim_assessments, claim_relationships, claim_status_events,
benchmark_observations. No service layer yet.

Blockers resolved by evidence:
- B-03: the OpenAI-compatible client sends the WIRE id `qwen3.8-27b-code`
  (config keeps `openai/` display prefix). Every live adapter in this repo
  (Step 09 translator) already uses the wire id against the same endpoint
  class — confirmed live there.
- B-04: plan against 98304 tokens (runtime n_ctx).

## Inc 1 — ledger core (deterministic, no LLM)
- claims/ledger.py: create_claim, add_assertion (typed object validation:
  entity_ref|literal, per §15.1 shape), record_evidence (SPAN MUST BE
  FOUND IN THE CITED BLOCK's text — source-span validation, stance
  vocabulary, idempotent on uq_evidence_pair), add_assessment (8
  dimensions §15.4, stored independently), record_status (7 states §15.5,
  EVENTS not overwrites, non-linear allowed), add_relationship
  (5 relations, canonical a<b ordering, idempotent).
- claims/versions.py: §15.3 — scheme detection (semver, date, sha,
  release-name, unknown), comparison ONLY when scheme supports it,
  version_expression evaluation for semver + date; unknown stays visible.
- Offline tests (in-memory DB) + live acceptance tests.

## Inc 2 — benchmarks + contradiction proposals (deterministic)
- claims/benchmarks.py: §15.2 — BENCHMARK_FIELDS (17); record requires
  every field explicit or explicit-null (never inferred); observation
  links to assertions; completeness report (explicit/unknown per field).
- claims/contradiction.py: §15.6 — candidate related claims (same subject
  + predicate), match on version/units/conditions, classify real vs
  condition-dependent disagreement, proposal with evidence, both claims
  preserved, resolution only with explicit rationale.
- Offline + live tests.

## Inc 3 — extraction adapter (LLM, B-03/B-04 closed)
- claims/extractor.py: ClaimExtractor protocol + LocalLLMExtractor
  (httpx → 172.17.0.1:8090 wire id qwen3.8-27b-code, prompt budget
  planned against 98304, JSON schema in prompt, spans returned by the
  model are VALIDATED against the block text before insertion —
  hallucinated spans rejected), StubExtractor.
- Extraction produces PROPOSALS (change_sets / claim_status_events
  pending review), never direct assertions — review workflow:
  list/decide (accept → real rows, reject → rationale kept).
- Live test against the real endpoint on a real parsed document.

Gate after each increment: offline + live + make check green, commit.
