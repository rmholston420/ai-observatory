import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor, fireEvent } from '@testing-library/react'
import OverviewView from './OverviewView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function payload(overrides: {
  emptyCoverage?: boolean
  noFailures?: boolean
} = {}) {
  return {
    counts: {
      documents: 3,
      blocks: 10,
      claims: 5,
      entities: 2,
      topic_pages: 1,
      hypotheses: 2,
      experiment_proposals: 1,
    },
    review_queue: {
      claim_extraction_change_sets: 4,
      taxonomy_change_proposals: 1,
      entity_resolution_proposals: 1,
      contradiction_proposals: 1,
      translation_findings: 0,
    },
    coverage: {
      total: 7,
      by_status: overrides.emptyCoverage ? {} : { ok: 5, partial: 2 },
    },
    failures: overrides.noFailures
      ? []
      : [
          {
            id: UUID,
            kind: 'collect',
            status: 'failed',
            last_error: 'boom',
            attempts: '3/5',
            created_at: ISO,
          },
        ],
  }
}

describe('OverviewView', () => {
  it('renders the backlog, review queue, coverage and failed-job counts', async () => {
    stubOk(payload())
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText('Backlog')).toBeTruthy())
    // Backlog counts
    expect(screen.getByText('Documents')).toBeTruthy()
    expect(screen.getByText('Experiment proposals')).toBeTruthy()
    // Review queue
    expect(screen.getByText(/Review queue/)).toBeTruthy()
    expect(screen.getByText('Claim extraction change sets')).toBeTruthy()
    expect(screen.getByText('Translation findings')).toBeTruthy()
    // Coverage: total + per-status rows
    expect(screen.getByText('Sources')).toBeTruthy()
    expect(screen.getAllByText('ok').length).toBeGreaterThan(0)
    // Failed jobs
    expect(screen.getByText('collect')).toBeTruthy()
    expect(screen.getByText('3/5 attempts')).toBeTruthy()
    expect(screen.getByText('boom')).toBeTruthy()
  })

  it('shows empty-state labels when coverage and failures are empty', async () => {
    stubOk(payload({ emptyCoverage: true, noFailures: true }))
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText('Backlog')).toBeTruthy())
    expect(screen.getByText('No coverage states recorded yet.')).toBeTruthy()
    expect(screen.getByText('No failed or dead jobs.')).toBeTruthy()
  })

  it('renders the auth-denied state with a working retry', async () => {
    stubStatus(403, 'claims:read required')
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Access denied (HTTP 403)'),
    )
    expect(screen.getByRole('alert').textContent).toContain('claims:read required')
    // retry re-fires the fetch and lands on the same denial
    const fetchMock = vi.mocked(fetch)
    fetchMock.mockClear()
    fireEvent.click(screen.getByRole('button', { name: /retry/i }))
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
  })

  it('renders the not-found state for an unknown workspace', async () => {
    stubStatus(404)
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })

  it('renders the down state (with status detail) for other HTTP errors', async () => {
    // opsGet maps any non-ok, non-401/403/404 response to `down: HTTP <status>`.
    stubStatus(500, 'internal')
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
    expect(screen.getByRole('alert').textContent).toContain('HTTP 500')
  })

  it('renders down when the body is valid HTTP but not JSON', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        status: 200,
        json: async () => {
          throw new Error('not json')
        },
      })),
    )
    render(<OverviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('invalid JSON'),
    )
  })
})
