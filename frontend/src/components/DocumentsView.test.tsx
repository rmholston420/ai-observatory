import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import DocumentsView from './DocumentsView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function documents() {
  return {
    documents: [
      {
        id: UUID,
        stable_key: 'ex/tibet-history',
        title: 'History of Tibet',
        source_id: '33333333-3333-4333-8333-333333333333',
        canonical_identifiers: { isbn: null },
        versions: [
          {
            id: '44444444-4444-4444-8444-444444444444',
            raw_digest: 'raw-digest-abcdef',
            normalized_digest: 'norm-digest-abc123',
            source_published_at: ISO,
            source_modified_at: null,
            rights_policy: { export_allowed: false },
            parse_runs: [
              {
                id: '55555555-5555-4555-8555-555555555555',
                parser: 'pdf-v1',
                status: 'failed',
                error: 'corrupt xref table',
                block_count: 0,
                started_at: ISO,
                finished_at: null,
              },
            ],
          },
          {
            id: '66666666-6666-4666-8666-666666666666',
            raw_digest: 'raw-digest-xy',
            normalized_digest: 'norm-digest-zw',
            source_published_at: null,
            source_modified_at: ISO,
            rights_policy: null,
            parse_runs: [],
          },
        ],
        created_at: ISO,
      },
      {
        id: '33333333-3333-4333-8333-333333333333',
        stable_key: 'ex/untitled',
        title: null,
        source_id: UUID,
        canonical_identifiers: null,
        versions: [],
        created_at: null,
      },
    ],
  }
}

describe('DocumentsView', () => {
  it('renders document cards and expands version + parse-run detail on demand', async () => {
    stubOk(documents())
    render(<DocumentsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText('History of Tibet')).toBeTruthy())
    expect(screen.getByText('ex/tibet-history')).toBeTruthy()
    expect(screen.getByText('2')).toBeTruthy() // versions count
    expect(screen.getAllByRole('button', { name: /show versions/i })).toHaveLength(2)
    // A titleless document falls back to its stable key as the card title
    expect(screen.getAllByText('ex/untitled').length).toBeGreaterThan(0)
    // Versions are hidden until expanded
    expect(screen.queryByText(/version 44444444/)).toBeNull()

    fireEvent.click(
      screen.getAllByRole('button', { name: /show versions/i })[0],
    )
    await waitFor(() => expect(screen.getByText(/version 44444444/)).toBeTruthy())
    // Parse run detail incl. the failing run's error + block count
    expect(screen.getByText('pdf-v1')).toBeTruthy()
    expect(screen.getByText('failed')).toBeTruthy()
    expect(screen.getAllByText('0').length).toBeGreaterThan(0) // block count
    expect(screen.getByText('corrupt xref table')).toBeTruthy()
    expect(screen.getByText(/→ —/)).toBeTruthy() // null finished_at
    // Collapse again
    fireEvent.click(screen.getByRole('button', { name: /hide versions/i }))
    await waitFor(() => expect(screen.queryByText(/version 44444444/)).toBeNull())
  })

  it('renders the empty state when the workspace has no documents', async () => {
    stubOk({ documents: [] })
    render(<DocumentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No documents in this workspace yet.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<DocumentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<DocumentsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
