import { describe, expect, it, vi, afterEach } from 'vitest'
import {
  fetchSearchEvidence,
  SearchResponseSchema,
  type SearchResponse,
} from './evidence'

const RESPONSE: SearchResponse = {
  query: 'evaluation results',
  results: [
    {
      block_id: 'b1',
      kind: 'paragraph',
      text: 'The evaluation results showed stable inference and repeatable scoring.',
      locator: { line_start: 7, line_end: 7, byte_start: 96, byte_end: 161, heading_path: ['Evaluation'] },
      score: 2.4,
    },
    {
      block_id: 'b2',
      kind: 'heading',
      text: 'Evaluation',
      locator: { line_start: 5, line_end: 5, byte_start: 74, byte_end: 84, heading_path: [] },
      score: 1.1,
    },
  ],
}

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

describe('fetchSearchEvidence', () => {
  it('returns verbatim blocks on 200', async () => {
    mockFetch(RESPONSE)
    const result = await fetchSearchEvidence('ws-1', 'doc-1', 'evaluation results', 'tok')
    expect(result.kind).toBe('ok')
    if (result.kind !== 'ok') return
    expect(result.data.results.length).toBe(2)
    expect(result.data.results[0].text).toContain('evaluation results')
  })

  it('sends the bearer token and query params', async () => {
    const fn = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => RESPONSE,
    })
    vi.stubGlobal('fetch', fn)
    await fetchSearchEvidence('ws-9', 'doc-9', 'model', 'secret-token', 5)
    expect(fn).toHaveBeenCalledTimes(1)
    const [url, init] = fn.mock.calls[0]
    expect(String(url)).toContain('/api/workspaces/ws-9/documents/doc-9/search?')
    expect(String(url)).toContain('q=model')
    expect(String(url)).toContain('limit=5')
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer secret-token')
  })

  it('surfaces 401/403 distinctly with the backend detail', async () => {
    mockFetch({ detail: 'evidence:read required for evidence.search' }, false, 403)
    const result = await fetchSearchEvidence('ws', 'doc', 'q', 'tok')
    expect(result.kind).toBe('auth_denied')
    if (result.kind !== 'auth_denied') return
    expect(result.status).toBe(403)
    expect(result.detail).toContain('evidence:read')
  })

  it('surfaces 404 as not found', async () => {
    mockFetch({ detail: 'workspace not found' }, false, 404)
    const result = await fetchSearchEvidence('ws', 'doc', 'q', 'tok')
    expect(result.kind).toBe('not_found')
  })

  it('reports a schema mismatch as down, never as evidence', async () => {
    mockFetch({ query: 'x', results: [{ block_id: 1, kind: 2, text: 3 }] })
    const result = await fetchSearchEvidence('ws', 'doc', 'q', 'tok')
    expect(result.kind).toBe('down')
  })

  it('reports a network failure as down', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('ECONNREFUSED')))
    const result = await fetchSearchEvidence('ws', 'doc', 'q', 'tok')
    expect(result.kind).toBe('down')
  })
})

describe('SearchResponseSchema', () => {
  it('accepts the backend shape and rejects a non-verbatim blob', () => {
    expect(SearchResponseSchema.safeParse(RESPONSE).success).toBe(true)
    expect(SearchResponseSchema.safeParse({ query: 'x', results: [] }).success).toBe(true)
    expect(SearchResponseSchema.safeParse({ query: 'x', results: null }).success).toBe(false)
  })
})
