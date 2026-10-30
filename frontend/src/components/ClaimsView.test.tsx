import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import ClaimsView from './ClaimsView'
import { ISO, UUID, UUID_B, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function fullClaim() {
  return {
    id: UUID,
    claim_family: 'sovereignty',
    current_status: 'contested',
    status_history: [
      { status: 'candidate', reason: 'initial extraction', actor: null, created_at: ISO },
      { status: 'contested', reason: null, actor: UUID_B, created_at: null },
    ],
    assertions: [
      {
        id: UUID_B,
        subject: 'Tibet',
        predicate: 'has',
        typed_object: { type: 'place', name: 'self-governance' },
        qualifiers: { since: '1959' },
        applicability: { region: 'Tibet' },
        assessments: [
          {
            dimension: 'verifiability',
            result: 'weak',
            rationale: 'single source',
            assessor: 'pipeline',
          },
        ],
        evidence: [
          {
            block_id: UUID,
            span: 'Tibet has self-governance',
            stance: 'supports',
            verification: 'quoted',
            block_text: 'Tibet has maintained self-governance since 1959.',
          },
        ],
      },
    ],
    relationships: [{ other_claim: UUID_B, relation: 'contradicts' }],
    created_at: ISO,
  }
}

function sparseClaim() {
  return {
    id: UUID_B,
    claim_family: null,
    current_status: null,
    status_history: [],
    assertions: [],
    relationships: [],
    created_at: null,
  }
}

describe('ClaimsView', () => {
  it('renders the list, the first claim detail with evidence, assessments and history', async () => {
    stubOk({ claims: [fullClaim(), sparseClaim()] })
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Tibet has/ })).toBeTruthy(),
    )
    expect(screen.getByRole('button', { name: /no assertions/ })).toBeTruthy()
    // Default selection is the first claim
    expect(screen.getByText(/Claim · sovereignty/)).toBeTruthy()
    expect(screen.getAllByText('contested').length).toBeGreaterThan(0)
    expect(screen.getAllByText(/Tibet has/).length).toBeGreaterThan(0)
    expect(screen.getByText(/{"type":"place","name":"self-governance"}/)).toBeTruthy()
    expect(screen.getByText(/"region":"Tibet"/)).toBeTruthy() // applicability rendered
    expect(screen.getByText('supports')).toBeTruthy()
    expect(screen.getByText('Tibet has maintained self-governance since 1959.')).toBeTruthy()
    expect(screen.getByText(/verifiability/)).toBeTruthy()
    expect(screen.getByText(/weak/)).toBeTruthy()
    expect(screen.getByText(/single source/)).toBeTruthy()
    // Status history rows (reason rendered, optional reason omitted)
    expect(screen.getByText('candidate')).toBeTruthy()
    expect(screen.getByText(/initial extraction/)).toBeTruthy()
    // Relationships
    expect(screen.getByText(/contradicts/)).toBeTruthy()
  })

  it('switches the detail pane when another claim is selected', async () => {
    stubOk({ claims: [fullClaim(), sparseClaim()] })
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /Tibet has/ })).toBeTruthy(),
    )
    fireEvent.click(screen.getByRole('button', { name: /no assertions/ }))
    await waitFor(() => expect(screen.getByText('No assertions.')).toBeTruthy())
    expect(screen.getByText('No status events yet.')).toBeTruthy()
    expect(screen.getByText('Claim')).toBeTruthy()
    // sparse claim: null status → 'none', no family
    expect(screen.getByText('none')).toBeTruthy()
  })

  it('renders an empty-state list when the workspace has no claims', async () => {
    stubOk({ claims: [] })
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No claims in this workspace.')).toBeTruthy(),
    )
    expect(screen.getByText('Select a claim to inspect.')).toBeTruthy()
  })

  it('renders the auth-denied state for a 403', async () => {
    stubStatus(403, 'claims:read required')
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Access denied (HTTP 403)'),
    )
    expect(screen.getByRole('alert').textContent).toContain('claims:read required')
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<ClaimsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
