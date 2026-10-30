import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import SourcesView from './SourcesView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function sources() {
  return {
    sources: [
      {
        id: UUID,
        connector_type: 'rss',
        endpoint: 'https://example.com/feed',
        publisher: 'Example Press',
        enabled: true,
        schedule: '0 */6 * * *',
        document_count: 42,
        cursor: { last_item_id: 'i-9' },
        last_success_at: ISO,
        coverage_status: 'ok',
        policy: {
          collection_allowed: true,
          retention_allowed: true,
          export_allowed: false,
          rate_policy: { requests_per_hour: 60 },
          review_notes: 'checked 2026-01-01',
        },
      },
      {
        id: '33333333-3333-4333-8333-333333333333',
        connector_type: 'archive',
        endpoint: null,
        publisher: null,
        enabled: false,
        schedule: null,
        document_count: 0,
        cursor: null,
        last_success_at: null,
        coverage_status: 'partial',
        policy: null,
      },
    ],
  }
}

describe('SourcesView', () => {
  it('renders each source with policy, cursor and coverage detail', async () => {
    stubOk(sources())
    render(<SourcesView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/rss — Example Press/)).toBeTruthy())
    expect(screen.getByText('yes')).toBeTruthy()
    expect(screen.getByText('0 */6 * * *')).toBeTruthy()
    expect(screen.getByText('42')).toBeTruthy()
    expect(screen.getByText('ok')).toBeTruthy()
    expect(screen.getByText(ISO)).toBeTruthy()
    expect(screen.getByText('{"last_item_id":"i-9"}')).toBeTruthy()
    // Policy rows: tri-state + rate policy + review notes
    expect(screen.getByText('allowed / allowed / denied')).toBeTruthy()
    expect(screen.getByText('{"requests_per_hour":60}')).toBeTruthy()
    expect(screen.getByText('checked 2026-01-01')).toBeTruthy()
    // Second source: nulls fall back to the UI placeholders
    expect(screen.getByText(/archive — 33333333-3333-4333-8333-333333333333/)).toBeTruthy()
    expect(screen.getByText('no')).toBeTruthy()
    expect(screen.getAllByText('—').length).toBeGreaterThan(0)
    expect(screen.getByText('never')).toBeTruthy()
    expect(screen.getByText('null')).toBeTruthy() // cursor ?? null
    expect(screen.getByText('none recorded')).toBeTruthy()
  })

  it('renders the empty state when the workspace has no sources', async () => {
    stubOk({ sources: [] })
    render(<SourcesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No sources in this workspace yet.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<SourcesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<SourcesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
