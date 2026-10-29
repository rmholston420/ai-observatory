import { describe, expect, it, vi, afterEach } from 'vitest'
import {
  fetchOverview,
  fetchClaims,
  fetchEvidenceInspector,
  fetchReviewQueue,
  decideChangeSet,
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
