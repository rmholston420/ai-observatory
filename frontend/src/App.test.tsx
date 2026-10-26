import { describe, expect, it, vi, afterEach } from 'vitest'
import { render, screen, waitFor, cleanup } from '@testing-library/react'
import App from './App'

const READY_PAYLOAD = {
  status: 'ready',
  service: 'ai-observatory',
  version: '0.1.0',
  timestamp: '2026-10-26T00:00:00Z',
  checks: { settings: { status: 'ok' }, database: { status: 'skipped' } },
}

const LIVE_PAYLOAD = {
  status: 'ok',
  service: 'ai-observatory',
  version: '0.1.0',
  timestamp: '2026-10-26T00:00:00Z',
}

function stubEndpoints(readyz: unknown, healthz: unknown) {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      const payload = url.includes('/readyz') ? readyz : healthz
      return { ok: true, status: 200, json: async () => payload }
    }),
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('App readiness UI', () => {
  it('shows Ready when /readyz and /healthz answer', async () => {
    stubEndpoints(READY_PAYLOAD, LIVE_PAYLOAD)
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toContain('Ready')
    })
    expect(screen.getByText(/settings: ok/i)).toBeDefined()
    expect(screen.getByText(/database: skipped/i)).toBeDefined()
    expect(screen.getByText(/liveness ok/i)).toBeDefined()
  })

  it('shows Degraded when the backend reports not_ready', async () => {
    stubEndpoints(
      {
        ...READY_PAYLOAD,
        status: 'not_ready',
        checks: {
          settings: { status: 'ok' },
          database: { status: 'error', detail: 'boom' },
        },
      },
      LIVE_PAYLOAD,
    )
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toContain('Degraded')
    })
    expect(screen.getByText(/database: error/i)).toBeDefined()
  })

  it('shows Backend down when /readyz is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('ECONNREFUSED')))
    render(<App />)
    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toContain('Backend down')
    })
  })
})
