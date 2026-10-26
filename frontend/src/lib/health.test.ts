import { describe, expect, it, vi } from 'vitest'
import {
  fetchHealthz,
  fetchReadyz,
  HealthzSchema,
  ReadyzSchema,
  type Healthz,
  type Readyz,
} from './health'

const READY_OK: Readyz = {
  status: 'ready',
  service: 'ai-observatory',
  version: '0.1.0',
  timestamp: '2026-10-26T00:00:00Z',
  checks: { settings: { status: 'ok' }, database: { status: 'skipped' } },
}

const READY_NOT: Readyz = {
  status: 'not_ready',
  service: 'ai-observatory',
  version: '0.1.0',
  timestamp: '2026-10-26T00:00:00Z',
  checks: {
    settings: { status: 'ok' },
    database: { status: 'error', error_type: 'OperationalError', detail: 'nope' },
  },
}

const LIVE_OK: Healthz = {
  status: 'ok',
  service: 'ai-observatory',
  version: '0.1.0',
  timestamp: '2026-10-26T00:00:00Z',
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

describe('schemas', () => {
  it('accepts the documented readyz shapes', () => {
    expect(ReadyzSchema.safeParse(READY_OK).success).toBe(true)
    expect(ReadyzSchema.safeParse(READY_NOT).success).toBe(true)
  })

  it('rejects a misshapen payload', () => {
    expect(ReadyzSchema.safeParse({ status: 'maybe' }).success).toBe(false)
    expect(HealthzSchema.safeParse({ status: 'nope' }).success).toBe(false)
  })
})

describe('fetchReadyz / fetchHealthz', () => {
  it('returns ok with validated data on 200', async () => {
    mockFetch(READY_OK)
    const r = await fetchReadyz()
    expect(r.kind).toBe('ok')
    if (r.kind === 'ok') expect(r.data).toEqual(READY_OK)

    mockFetch(LIVE_OK)
    const h = await fetchHealthz()
    expect(h.kind).toBe('ok')
    if (h.kind === 'ok') expect(h.data).toEqual(LIVE_OK)
  })

  it('returns down on network failure', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('ECONNREFUSED')))
    const r = await fetchReadyz()
    expect(r.kind).toBe('down')
    if (r.kind === 'down') expect(r.reason).toContain('ECONNREFUSED')
  })

  it('returns down on non-2xx', async () => {
    mockFetch({}, false, 503)
    const r = await fetchReadyz()
    expect(r.kind).toBe('down')
    if (r.kind === 'down') expect(r.reason).toBe('HTTP 503')
  })

  it('returns down on schema mismatch (backend drift)', async () => {
    mockFetch({ status: 'weird' })
    const r = await fetchReadyz()
    expect(r.kind).toBe('down')
  })
})
