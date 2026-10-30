import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import AgentContextView from './AgentContextView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function packets() {
  return {
    packets: [
      {
        id: UUID,
        request: { kind: 'evidence' },
        token_accounting: { prompt_tokens: 1200, completion_tokens: 300 },
        warnings: ['evidence block 2 truncated'],
        contradiction_count: 1,
        evidence_count: 7,
        created_at: ISO,
      },
      {
        id: '33333333-3333-4333-8333-333333333333',
        request: null,
        token_accounting: { prompt_tokens: 0, completion_tokens: 0 },
        warnings: [],
        contradiction_count: 0,
        evidence_count: 0,
        created_at: null,
      },
    ],
  }
}

describe('AgentContextView', () => {
  it('renders packets with token accounting, warnings and contradiction counts', async () => {
    stubOk(packets())
    render(<AgentContextView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText('packet 11111111')).toBeTruthy())
    expect(screen.getByText('7')).toBeTruthy()
    expect(screen.getByText('{"prompt_tokens":1200,"completion_tokens":300}')).toBeTruthy()
    expect(screen.getByText('evidence block 2 truncated')).toBeTruthy()
    expect(screen.getByText(ISO)).toBeTruthy()
    // Second packet: empty warnings list, null created_at
    expect(screen.getByText('packet 33333333')).toBeTruthy()
    expect(screen.getAllByText('0').length).toBeGreaterThan(0)
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
  })

  it('renders the empty state when no packets have been built', async () => {
    stubOk({ packets: [] })
    render(<AgentContextView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No context packets built yet.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<AgentContextView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<AgentContextView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
