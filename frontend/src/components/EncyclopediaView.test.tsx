import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import EncyclopediaView from './EncyclopediaView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function pages() {
  return {
    pages: [
      {
        id: UUID,
        title: 'Self-governance of Tibet',
        versions: [
          {
            id: '44444444-4444-4444-8444-444444444444',
            revision: 3,
            supporting_claims: { '11111111-1111-4111-8111-111111111111': { stance: 'supports' } },
            freshness: 'stale',
            created_at: ISO,
          },
          {
            id: '55555555-5555-4555-8555-555555555555',
            revision: 2,
            supporting_claims: {},
            freshness: null,
            created_at: null,
          },
        ],
        notes: [
          {
            id: '66666666-6666-4666-8666-666666666666',
            note: 'Cross-check the 1959 date against the primary source.',
            created_at: ISO,
            updated_at: ISO,
          },
          {
            id: '77777777-7777-4777-8777-777777777777',
            note: 'Second note.',
            created_at: ISO,
            updated_at: null,
          },
        ],
        created_at: ISO,
      },
      {
        id: '33333333-3333-4333-8333-333333333333',
        title: 'Page with no versions',
        versions: [],
        notes: [],
        created_at: ISO,
      },
    ],
  }
}

describe('EncyclopediaView', () => {
  it('renders pages with version metadata and human notes', async () => {
    stubOk(pages())
    render(<EncyclopediaView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText('Self-governance of Tibet')).toBeTruthy())
    expect(screen.getByText(/revision 3 — stale/)).toBeTruthy()
    expect(screen.getByText(/revision 2/)).toBeTruthy()
    // Supporting claims: populated + empty variants
    expect(screen.getByText(/11111111-1111-4111-8111-111111111111: {"stance":"supports"}/)).toBeTruthy()
    expect(screen.getByText('none')).toBeTruthy()
    // Human notes: updated vs not
    expect(screen.getByText('Cross-check the 1959 date against the primary source.')).toBeTruthy()
    expect(screen.getAllByText(ISO).length).toBeGreaterThan(0)
    expect(screen.getByText('Second note.')).toBeTruthy()
    // Page without versions shows the placeholder row
    expect(screen.getByText('Page with no versions')).toBeTruthy()
    expect(screen.getByText('none generated yet')).toBeTruthy()
  })

  it('renders the empty state when the workspace has no pages', async () => {
    stubOk({ pages: [] })
    render(<EncyclopediaView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No encyclopedia pages in this workspace yet.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<EncyclopediaView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<EncyclopediaView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
