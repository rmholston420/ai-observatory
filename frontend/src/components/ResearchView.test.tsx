import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import ResearchView from './ResearchView'
import { ISO, UUID, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function research() {
  return {
    questions: [
      {
        id: UUID,
        question: 'What governed Tibet between 1959 and 1965?',
        motivation: 'the sources disagree on the dates',
        status: 'open',
        created_at: ISO,
      },
    ],
    hypotheses: [
      {
        id: '33333333-3333-4333-8333-333333333333',
        title: 'H1: administrative continuity',
        observation: 'office holders continued across the date',
        falsification_test: 'find an office with a documented gap',
        status: 'active',
        novelty_label: 'new',
        closest_known_prior_art: null,
        proposer: 'pipeline',
        created_at: ISO,
      },
    ],
  }
}

describe('ResearchView', () => {
  it('renders questions and hypotheses with the falsification test first', async () => {
    stubOk(research())
    render(<ResearchView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText(/Questions \(1\)/)).toBeTruthy(),
    )
    expect(screen.getByText(/Hypotheses \(1\)/)).toBeTruthy()
    // Question rows
    expect(screen.getByText('open')).toBeTruthy()
    expect(screen.getByText('What governed Tibet between 1959 and 1965?')).toBeTruthy()
    expect(screen.getByText('the sources disagree on the dates')).toBeTruthy()
    // Hypothesis rows: falsification test, novelty, prior-art omitted when null
    expect(screen.getByText('active')).toBeTruthy()
    expect(screen.getByText('find an office with a documented gap')).toBeTruthy()
    expect(screen.getByText('H1: administrative continuity')).toBeTruthy()
    expect(screen.queryByText('Closest prior art')).toBeNull()
  })

  it('renders the single empty state when there are no questions or hypotheses', async () => {
    stubOk({ questions: [], hypotheses: [] })
    render(<ResearchView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No research questions or hypotheses yet.')).toBeTruthy(),
    )
  })

  it('renders per-section "none" when only one family is empty', async () => {
    stubOk({ questions: [], hypotheses: research().hypotheses })
    render(<ResearchView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/Questions \(0\)/)).toBeTruthy())
    expect(screen.getAllByText('none').length).toBeGreaterThan(0)
    expect(screen.getByText(/Hypotheses \(1\)/)).toBeTruthy()
  })

  it('renders the not-found state for a 404', async () => {
    stubStatus(404)
    render(<ResearchView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<ResearchView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
