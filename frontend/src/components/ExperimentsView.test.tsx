import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import ExperimentsView from './ExperimentsView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function experiments() {
  return {
    proposals: [
      {
        id: UUID,
        title: 'E1: prompt v2 vs v1 on extraction F1',
        baseline: { prompt: 'v1' },
        intervention: { prompt: 'v2' },
        workload: { documents: 10 },
        metrics: { primary: 'f1' },
        decision_rule: { threshold: 0.01 },
        status: 'proposed',
        approval_reference: 'ref-123',
        code_revision: 'abc1234',
        created_at: ISO,
      },
    ],
    runs: [
      {
        id: '33333333-3333-4333-8333-333333333333',
        proposal_id: UUID,
        outcome: { accepted: true },
        metrics_results: { f1: 0.87 },
        wall_clock_s: 42.5,
        notes: null,
        imported_at: ISO,
      },
    ],
  }
}

describe('ExperimentsView', () => {
  it('renders proposals with full plan fields and imported runs', async () => {
    stubOk(experiments())
    render(<ExperimentsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/Proposals \(1\)/)).toBeTruthy())
    expect(screen.getByText(/E1: prompt v2 vs v1 on extraction F1/)).toBeTruthy()
    expect(screen.getByText(/proposed — E1/)).toBeTruthy()
    expect(screen.getByText('{"prompt":"v1"}')).toBeTruthy()
    expect(screen.getByText('{"prompt":"v2"}')).toBeTruthy()
    expect(screen.getByText('abc1234')).toBeTruthy()
    // Runs
    expect(screen.getByText(/Imported runs \(1\)/)).toBeTruthy()
    expect(screen.getByText('{"accepted":true}')).toBeTruthy()
    expect(screen.getByText('42.5s')).toBeTruthy()
  })

  it('renders the single empty state when there are no proposals or runs', async () => {
    stubOk({ proposals: [], runs: [] })
    render(<ExperimentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No experiment proposals or runs yet.')).toBeTruthy(),
    )
  })

  it('renders per-section "none" when only one family is empty', async () => {
    stubOk({ proposals: [], runs: experiments().runs })
    render(<ExperimentsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/Proposals \(0\)/)).toBeTruthy())
    expect(screen.getAllByText('none').length).toBeGreaterThan(0)
    expect(screen.getByText(/Imported runs \(1\)/)).toBeTruthy()
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<ExperimentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<ExperimentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
