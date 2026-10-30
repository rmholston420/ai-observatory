import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import OperationsView from './OperationsView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function operations() {
  return {
    jobs: [
      {
        id: UUID,
        kind: 'collect',
        status: 'failed',
        attempts: '2/5',
        last_error: 'source 503',
        lease_owner: '33333333-3333-4333-8333-333333333333',
        finished_at: ISO,
        created_at: ISO,
        attempts_detail: [
          {
            attempt: 1,
            outcome: 'retry',
            error: 'timeout',
            started_at: ISO,
            finished_at: null,
          },
          { attempt: 2, outcome: 'failed', error: null, started_at: null, finished_at: null },
        ],
      },
    ],
    schedules: [
      {
        id: '44444444-4444-4444-8444-444444444444',
        name: 'nightly-collect',
        cron: '0 3 * * *',
        job_kind: 'collect',
        enabled: false,
        next_run_at: null,
        last_run_at: ISO,
      },
    ],
    model_calls: [
      {
        id: '55555555-5555-4555-8555-555555555555',
        prompt_version: 'p2',
        tokens_in: 100,
        tokens_out: 40,
        latency_ms: 1250,
        error: null,
        created_at: ISO,
      },
    ],
  }
}

describe('OperationsView', () => {
  it('renders jobs with attempts, schedules and model calls', async () => {
    stubOk(operations())
    render(<OperationsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/Jobs \(1\)/)).toBeTruthy())
    // Job summary: status — kind (attempts)
    expect(screen.getByText('failed — collect (2/5)')).toBeTruthy()
    expect(screen.getByText('source 503')).toBeTruthy()
    expect(screen.getByText('33333333')).toBeTruthy() // lease owner (8 chars)
    expect(screen.getByText(ISO)).toBeTruthy()
    // Attempt detail rows (with and without error)
    expect(screen.getByText('Attempt 1')).toBeTruthy()
    expect(screen.getByText('timeout')).toBeTruthy()
    expect(screen.getByText('Attempt 2')).toBeTruthy()
    expect(screen.getByText('failed')).toBeTruthy()
    // Schedule rows (null next_run_at → —)
    expect(screen.getByText(/Schedules \(1\)/)).toBeTruthy()
    expect(screen.getByText('nightly-collect')).toBeTruthy()
    expect(screen.getByText('0 3 * * *')).toBeTruthy()
    expect(screen.getByText('no')).toBeTruthy()
    expect(screen.getByText(/— \/ /)).toBeTruthy()
    // Model call rows
    expect(screen.getByText(/Model calls \(1\)/)).toBeTruthy()
    expect(screen.getByText('p2')).toBeTruthy()
    expect(screen.getByText('100 in / 40 out')).toBeTruthy()
    expect(screen.getByText('1250 ms')).toBeTruthy()
  })

  it('renders the single empty state when nothing has been recorded', async () => {
    stubOk({ jobs: [], schedules: [], model_calls: [] })
    render(<OperationsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No operations recorded yet.')).toBeTruthy(),
    )
  })

  it('renders per-section "none" when only some families are empty', async () => {
    stubOk({ jobs: operations().jobs, schedules: [], model_calls: [] })
    render(<OperationsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/Jobs \(1\)/)).toBeTruthy())
    expect(screen.getAllByText('none').length).toBeGreaterThan(0)
    expect(screen.getByText(/Schedules \(0\)/)).toBeTruthy()
    expect(screen.getByText(/Model calls \(0\)/)).toBeTruthy()
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<OperationsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<OperationsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
