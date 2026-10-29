import { describe, expect, it, vi, afterEach } from 'vitest'
import {
  fetchOverview,
  fetchClaims,
  fetchEvidenceInspector,
  fetchReviewQueue,
  decideChangeSet,
  fetchSources,
  fetchDocuments,
  fetchEntities,
  fetchEncyclopedia,
  fetchResearch,
  fetchExperiments,
  fetchAgentContext,
  fetchOperations,
  fetchSettings,
  ClaimSchema,
} from './ops'

function mockFetch(payload: unknown, ok = true, status = 200): void {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok,
      status,
      json: async () => payload,
    }),
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const OVERVIEW = {
  counts: {
    documents: 10,
    blocks: 300,
    claims: 25,
    entities: 8,
    topic_pages: 12,
    hypotheses: 4,
    experiment_proposals: 3,
  },
  review_queue: {
    claim_extraction_change_sets: 2,
    taxonomy_change_proposals: 1,
    entity_resolution_proposals: 0,
    contradiction_proposals: 1,
    translation_findings: 3,
  },
  coverage: { total: 5, by_status: { covered: 4, pending: 1 } },
  failures: [
    {
      id: 'd-1',
      kind: 'document',
      status: 'failed',
      last_error: 'parse timeout',
      attempts: '1/3',
      created_at: '2026-10-29T01:00:00+00:00',
    },
  ],
}

describe('fetchOverview', () => {
  it('returns the validated overview on 200', async () => {
    mockFetch(OVERVIEW)
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.counts.claims).toBe(25)
    expect(result.data.failures[0]?.last_error).toBe('parse timeout')
  })

  it('maps 401 to auth_denied with detail', async () => {
    mockFetch({ detail: 'nope' }, false, 401)
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('auth_denied')
  })

  it('maps 404 to not_found', async () => {
    mockFetch({}, false, 404)
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('not_found')
  })

  it('maps 500 to down', async () => {
    mockFetch({}, false, 500)
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('down')
  })

  it('maps network failure to down', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('boom')))
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('down')
  })

  it('maps a shape mismatch to down (schema is the contract)', async () => {
    mockFetch({ counts: {} })
    const result = await fetchOverview('ws-1', 'tok')
    expect(result.kind).toBe('down')
  })
})

describe('fetchClaims', () => {
  it('returns the claims list', async () => {
    mockFetch({
      claims: [
        {
          id: 'c-1',
          claim_family: 'perf',
          current_status: 'SUPPORTED',
          status_history: [
            {
              status: 'SUPPORTED',
              reason: 'ok',
              actor: 'a-1',
              created_at: '2026-10-29T03:00:00+00:00',
            },
          ],
          assertions: [
            {
              id: 'a-1',
              subject: 'x',
              predicate: 'has_property',
              typed_object: { type: 'literal', value: 'y' },
              qualifiers: {},
              applicability: {},
              assessments: [],
              evidence: [
                {
                  block_id: 'b-1',
                  span: null,
                  stance: 'supports',
                  verification: null,
                  block_text: 'the text',
                },
              ],
            },
          ],
          relationships: [],
          created_at: '2026-10-29T03:00:00+00:00',
        },
      ],
    })
    const result = await fetchClaims('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.claims).toHaveLength(1)
    expect(
      ClaimSchema.safeParse(result.data.claims[0]).success,
    ).toBe(true)
  })
})

describe('fetchEvidenceInspector', () => {
  it('returns the inspector payload', async () => {
    mockFetch({
      block: {
        id: 'b-1',
        kind: 'paragraph',
        original_text: 'text',
        language: 'es',
        locator: { line_start: 1, line_end: 2 },
        ordinal: 3,
      },
      source: {
        document_id: null,
        title: 'doc',
        stable_key: 'sk',
        version_raw_digest: 'd1',
        source_published_at: null,
        source_modified_at: null,
      },
      translations: [
        {
          translation_run_id: 'tr-1',
          english_text: 'text in english',
          status: 'completed',
          run: {
            provider: 'p',
            model_revision: 'm',
            prompt_version: 'v1',
            glossary_version: 'g1',
            status: 'completed',
          },
        },
      ],
      alignment: [],
      validation_warnings: [],
      extracted_claims: [],
    })
    const result = await fetchEvidenceInspector('ws-1', 'b-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.translations[0]?.english_text).toBe('text in english')
  })
})

describe('fetchReviewQueue', () => {
  it('lists pending items per lane', async () => {
    mockFetch({
      claim_extraction: [
        {
          id: 'cs-1',
          kind: 'claim_extraction',
          approval_state: 'pending',
          proposed_changes: {},
          validation: {},
          created_by: 'p-1',
          created_at: '2026-10-29T05:00:00+00:00',
        },
      ],
      taxonomy_change: [],
      entity_resolution: [],
      contradiction: [],
    })
    const result = await fetchReviewQueue('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.claim_extraction).toHaveLength(1)
  })
})

describe('decideChangeSet', () => {
  it('posts accepted and returns the decision', async () => {
    mockFetch({ id: 'cs-1', approval_state: 'accepted', actor: 'p-1' })
    const result = await decideChangeSet('ws-1', 'cs-1', 'accepted', 'ok', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.approval_state).toBe('accepted')
  })

  it('maps 422 double-decision to rejected with body detail', async () => {
    mockFetch({ detail: 'already decided' }, false, 422)
    const result = await decideChangeSet('ws-1', 'cs-1', 'accepted', 'ok', 'tok')
    expect(result.kind).toBe('rejected')
    if (result.kind !== 'rejected') return
    expect(result.detail).toBe('already decided')
  })

  it('maps 403 to auth_denied', async () => {
    mockFetch({ detail: 'claims:mutate required' }, false, 403)
    const result = await decideChangeSet('ws-1', 'cs-1', 'accepted', null, 'tok')
    expect(result.kind).toBe('auth_denied')
  })
})

// ------------------------------------------------------------------- inc 3

describe('inc 3 fetchers', () => {
  it('fetchSources returns the source list', async () => {
    mockFetch({
      sources: [
        {
          id: 's-1',
          connector_type: 'rss',
          endpoint: null,
          publisher: 'acme',
          enabled: true,
          schedule: 'daily',
          document_count: 5,
          cursor: { last_seen: '2026-10-29' },
          last_success_at: null,
          coverage_status: 'covered',
          policy: null,
        },
      ],
    })
    const result = await fetchSources('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.sources[0]?.coverage_status).toBe('covered')
  })

  it('fetchDocuments returns versions with parse runs', async () => {
    mockFetch({
      documents: [
        {
          id: 'd-1',
          stable_key: 'sk-1',
          title: 'doc',
          source_id: 's-1',
          canonical_identifiers: {},
          versions: [
            {
              id: 'v-1',
              raw_digest: 'r1',
              normalized_digest: 'n1',
              source_published_at: null,
              source_modified_at: null,
              rights_policy: null,
              parse_runs: [
                {
                  id: 'r-1',
                  parser: 'md:1',
                  status: 'completed',
                  error: null,
                  block_count: 12,
                  started_at: null,
                  finished_at: null,
                },
              ],
            },
          ],
          created_at: null,
        },
      ],
    })
    const result = await fetchDocuments('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.documents[0]?.versions[0]?.parse_runs[0]?.block_count).toBe(12)
  })

  it('fetchEntities returns names and relationships', async () => {
    mockFetch({
      entities: [
        {
          id: 'e-1',
          entity_type: 'organization',
          names: [{ name: 'Acme', preferred: true, language: 'en', script: 'latn', observed_source: null }],
          relationships: [
            {
              direction: 'out',
              other_entity: 'e-2',
              edge_type: 'publishes',
              applicability: {},
              valid_from: null,
              valid_to: null,
            },
          ],
          created_at: null,
        },
      ],
    })
    const result = await fetchEntities('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.entities[0]?.names[0]?.name).toBe('Acme')
  })

  it('fetchEncyclopedia returns pages with notes', async () => {
    mockFetch({
      pages: [
        {
          id: 'p-1',
          title: 'Topic',
          versions: [
            { id: 'pv-1', revision: 1, supporting_claims: { c1: 'supports' }, freshness: 'fresh', created_at: null },
          ],
          notes: [{ id: 'n-1', note: 'human note', created_at: null, updated_at: null }],
          created_at: null,
        },
      ],
    })
    const result = await fetchEncyclopedia('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.pages[0]?.notes[0]?.note).toBe('human note')
  })

  it('fetchResearch returns questions and hypotheses', async () => {
    mockFetch({
      questions: [
        { id: 'q-1', question: 'why?', motivation: null, status: 'open', created_at: null },
      ],
      hypotheses: [
        {
          id: 'h-1',
          title: 'H1',
          observation: 'obs',
          falsification_test: 'FT',
          status: 'active',
          novelty_label: 'NOVELTY_UNKNOWN',
          closest_known_prior_art: null,
          proposer: null,
          created_at: null,
        },
      ],
    })
    const result = await fetchResearch('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.hypotheses[0]?.falsification_test).toBe('FT')
  })

  it('fetchExperiments returns proposals and runs', async () => {
    mockFetch({
      proposals: [
        {
          id: 'xp-1',
          title: 'X1',
          baseline: {},
          intervention: {},
          workload: {},
          metrics: [],
          decision_rule: {},
          status: 'proposed',
          approval_reference: null,
          code_revision: null,
          created_at: null,
        },
      ],
      runs: [
        {
          id: 'xr-1',
          proposal_id: 'xp-1',
          outcome: 'improved',
          metrics_results: {},
          wall_clock_s: 12,
          notes: null,
          imported_at: null,
        },
      ],
    })
    const result = await fetchExperiments('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.runs[0]?.wall_clock_s).toBe(12)
  })

  it('fetchAgentContext returns packets', async () => {
    mockFetch({
      packets: [
        {
          id: 'cp-1',
          request: {},
          token_accounting: {},
          warnings: [],
          contradiction_count: 0,
          evidence_count: 3,
          created_at: null,
        },
      ],
    })
    const result = await fetchAgentContext('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.packets[0]?.evidence_count).toBe(3)
  })

  it('fetchOperations returns jobs, schedules, model calls', async () => {
    mockFetch({
      jobs: [
        {
          id: 'j-1',
          kind: 'ingest',
          status: 'failed',
          attempts: '3/3',
          last_error: 'boom',
          lease_owner: null,
          finished_at: null,
          created_at: null,
          attempts_detail: [
            { attempt: 1, outcome: 'failed', error: 'boom', started_at: null, finished_at: null },
          ],
        },
      ],
      schedules: [
        {
          id: 'sc-1',
          name: 'daily',
          cron: '0 3 * * *',
          job_kind: 'ingest',
          enabled: true,
          next_run_at: null,
          last_run_at: null,
        },
      ],
      model_calls: [
        {
          id: 'mc-1',
          prompt_version: 'v1',
          tokens_in: 100,
          tokens_out: 50,
          latency_ms: 10,
          error: null,
          created_at: null,
        },
      ],
    })
    const result = await fetchOperations('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.jobs[0]?.last_error).toBe('boom')
    expect(result.data.schedules[0]?.cron).toBe('0 3 * * *')
  })

  it('fetchSettings returns model profiles without secrets', async () => {
    mockFetch({
      model_profiles: [
        {
          id: 'mp-1',
          kind: 'llm',
          name: 'primary',
          base_url: 'http://127.0.0.1:8090/v1',
          model: 'qwen3.8-27b-code',
          dimensions: null,
          active: true,
        },
      ],
    })
    const result = await fetchSettings('ws-1', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.model_profiles[0]?.model).toBe('qwen3.8-27b-code')
  })
})
