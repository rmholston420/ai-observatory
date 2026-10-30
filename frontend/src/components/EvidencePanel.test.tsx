import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import EvidencePanel from './EvidencePanel'
import { stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

const WORKSPACE = 'ws-1'
const DOCUMENT = 'doc-1'
const QUERY = 'self-governance'

function fillForm({ workspace = WORKSPACE, document = DOCUMENT, query = QUERY, token = '' } = {}) {
  fireEvent.change(screen.getByLabelText('workspace id'), { target: { value: workspace } })
  fireEvent.change(screen.getByLabelText('document id'), { target: { value: document } })
  fireEvent.change(screen.getByLabelText('query'), { target: { value: query } })
  if (token) fireEvent.change(screen.getByLabelText('bearer token'), { target: { value: token } })
  const form = screen.getByRole('button', { name: /search/i }).closest('form')
  if (!form) throw new Error('form not found')
  fireEvent.submit(form)
}

function hits(count: number) {
  return {
    query: QUERY,
    results: Array.from({ length: count }, (_, i) => ({
      block_id: `b-${i}`,
      kind: 'paragraph',
      text: `Verbatim block ${i} about ${QUERY}.`,
      locator:
        i % 2 === 0
          ? { line_start: 10 + i, line_end: 12 + i }
          : { heading_path: ['Part I', `Section ${i}`] },
      score: 0.9 - i * 0.1,
    })),
  }
}

describe('EvidencePanel', () => {
  it('renders hit counts, verbatim text, scores and line locators', async () => {
    stubOk(hits(2))
    render(<EvidencePanel />)
    fillForm()
    await waitFor(() => expect(screen.getByText(/2 hits for/)).toBeTruthy())
    expect(screen.getByText('Verbatim block 0 about self-governance.')).toBeTruthy()
    expect(screen.getByText('score 0.9')).toBeTruthy()
    expect(screen.getByText('lines 10–12')).toBeTruthy()
    // Odd hits use heading-path locators joined with ›
    expect(screen.getByText('Part I › Section 1')).toBeTruthy()
  })

  it('shows the no-matches label when the query has zero hits', async () => {
    stubOk({ query: QUERY, results: [] })
    render(<EvidencePanel />)
    fillForm()
    await waitFor(() => expect(screen.getByText('No matching blocks.')).toBeTruthy())
    expect(screen.getByText(/0 hits for/)).toBeTruthy()
  })

  it('renders the auth-denied reason (with status) instead of data', async () => {
    stubStatus(401, 'evidence:read required')
    render(<EvidencePanel />)
    fillForm()
    await waitFor(() =>
      expect(
        screen.getByText('access denied (401): evidence:read required'),
      ).toBeTruthy(),
    )
  })

  it('renders the not-found reason for a 404', async () => {
    stubStatus(404)
    render(<EvidencePanel />)
    fillForm()
    await waitFor(() =>
      expect(screen.getByText('workspace or document not found')).toBeTruthy(),
    )
  })

  it('renders the down reason when the network rejects', async () => {
    stubDown()
    render(<EvidencePanel />)
    fillForm()
    await waitFor(() =>
      expect(screen.getByText(/request failed:/)).toBeTruthy(),
    )
  })

  it('does not fetch when required fields are blank', async () => {
    stubOk(hits(1))
    render(<EvidencePanel />)
    fireEvent.change(screen.getByLabelText('query'), { target: { value: '   ' } })
    fireEvent.submit(screen.getByRole('button', { name: /search/i }).closest('form') as Element)
    // No result section rendered, fetch never called
    await new Promise((r) => setTimeout(r, 0))
    expect(screen.queryByText(/hit/)).toBeNull()
    expect(vi.mocked(fetch)).not.toHaveBeenCalled()
  })
})
