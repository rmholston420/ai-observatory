import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import ReviewView from './ReviewView'
import { ISO, UUID, UUID_B, stubDown, stubOk, stubRoutes, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const CS_ID = UUID

function queue(overrides: {
  emptyAll?: boolean
  noRationale?: boolean
} = {}) {
  const empty = overrides.emptyAll
  return {
    claim_extraction: empty
      ? []
      : [
          {
            id: CS_ID,
            kind: 'claim_extraction',
            approval_state: 'pending',
            proposed_changes: [{ op: 'insert', claim: 'x' }],
            validation: { passed: true },
            created_by: UUID_B,
            created_at: ISO,
          },
        ],
    taxonomy_change: empty
      ? []
      : [
          {
            id: UUID_B,
            kind: 'taxonomy_change',
            change_kind: 'merge_topics',
            payload: { a: 1 },
            impact_analysis: { pages: 3 },
            decision: null,
            created_at: ISO,
          },
        ],
    entity_resolution: empty
      ? []
      : [
          {
            id: UUID,
            kind: 'entity_resolution',
            candidate_ids: [UUID, UUID_B],
            evidence: { sim: 0.9 },
            decision: null,
            created_at: ISO,
          },
        ],
    contradiction: empty
      ? []
      : [
          {
            id: UUID,
            kind: 'contradiction',
            subject: 'Tibet',
            predicate: 'governance',
            assertion_a: UUID,
            assertion_b: UUID_B,
            classification: 'direct',
            resolution_status: 'open',
            resolution_rationale: overrides.noRationale ? null : 'dates conflict',
            created_at: ISO,
          },
        ],
  }
}

describe('ReviewView', () => {
  it('renders all four proposal families with full change-set detail', async () => {
    stubOk(queue())
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/pending/)).toBeTruthy())
    expect(screen.getByText(/Claim extraction change sets \(1\)/)).toBeTruthy()
    expect(screen.getByText(/Taxonomy change proposals \(1\)/)).toBeTruthy()
    expect(screen.getByText(/Entity resolution proposals \(1\)/)).toBeTruthy()
    expect(screen.getByText(/Contradiction proposals \(1\)/)).toBeTruthy()
    // Change set card: proposed + validation JSON, proposed-by, rationale input
    expect(screen.getByText(/"op": "insert"/)).toBeTruthy()
    expect(screen.getByText(/"passed": true/)).toBeTruthy()
    expect(screen.getByLabelText('Decision rationale')).toBeTruthy()
    // Read-only families
    expect(screen.getByText(/merge_topics/)).toBeTruthy()
    expect(screen.getByText(/candidates 11111111, 22222222/)).toBeTruthy()
    expect(screen.getByText(/Tibet governance · direct/)).toBeTruthy()
    expect(screen.getByText('dates conflict')).toBeTruthy()
  })

  it('accepts a change set with a rationale and shows the server feedback', async () => {
    stubRoutes({
      '/review-queue/claims': {
        payload: {
          id: CS_ID,
          approval_state: 'accepted',
          actor: UUID_B,
        },
      },
      '/review-queue': { payload: queue() },
    })
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByLabelText('Decision rationale')).toBeTruthy())
    fireEvent.change(screen.getByLabelText('Decision rationale'), {
      target: { value: 'matches evidence' },
    })
    fireEvent.click(screen.getByRole('button', { name: /accept/i }))
    await waitFor(() =>
      expect(
        screen.getByRole('status').textContent,
      ).toContain('Decided (accepted) by 22222222…'),
    )
    const fetchMock = vi.mocked(fetch)
    await waitFor(() =>
      // GET queue + POST decision + post-decision reload
      expect(fetchMock).toHaveBeenCalledTimes(3),
    )
    const post = fetchMock.mock.calls.find((c) => (c[1] as { method?: string })?.method === 'POST')
    const body = JSON.parse(String(post?.[1]?.body))
    expect(body).toEqual({ decision: 'accepted', rationale: 'matches evidence' })
  })

  it('rejects a change set without a rationale (omitted from the body)', async () => {
    stubRoutes({
      '/review-queue/claims': {
        payload: { id: CS_ID, approval_state: 'rejected', actor: UUID_B },
      },
      '/review-queue': { payload: queue() },
    })
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByLabelText('Decision rationale')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /reject/i }))
    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toContain('Decided (rejected)'),
    )
    const fetchMock = vi.mocked(fetch)
    const post = fetchMock.mock.calls.find((c) => (c[1] as { method?: string })?.method === 'POST')
    const body = JSON.parse(String(post?.[1]?.body))
    expect(body).toEqual({ decision: 'rejected' })
  })

  it('surfaces an auth denial on the decision endpoint as feedback, not data', async () => {
    stubRoutes({
      '/review-queue/claims': { status: 403, detail: 'claims:mutate required' },
      '/review-queue': { payload: queue() },
    })
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByLabelText('Decision rationale')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /accept/i }))
    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toContain(
        'Access denied: claims:mutate required',
      ),
    )
  })

  it('surfaces a 422 (double decision) as a rejected feedback line', async () => {
    stubRoutes({
      '/review-queue/claims': { status: 422, detail: 'already decided' },
      '/review-queue': { payload: queue() },
    })
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByLabelText('Decision rationale')).toBeTruthy())
    fireEvent.click(screen.getByRole('button', { name: /accept/i }))
    await waitFor(() =>
      expect(screen.getByRole('status').textContent).toContain('Rejected: already decided'),
    )
  })

  it('shows empty-state labels when every family is empty', async () => {
    stubOk(queue({ emptyAll: true, noRationale: true }))
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No pending claim extraction proposals.')).toBeTruthy(),
    )
    expect(screen.getByText('No pending taxonomy proposals.')).toBeTruthy()
    expect(screen.getByText('No pending entity resolution proposals.')).toBeTruthy()
    expect(screen.getByText('No open contradictions.')).toBeTruthy()
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<ReviewView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
