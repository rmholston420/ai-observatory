import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import EntitiesView from './EntitiesView'
import { ISO, UUID, UUID_B, stubDown, stubOk, stubStatus } from '../test-utils'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function entities() {
  return {
    entities: [
      {
        id: UUID,
        entity_type: 'person',
        names: [
          {
            name: 'བླ་མ་',
            preferred: true,
            language: 'bo',
            script: 'Tibetan',
            observed_source: 'doc:1',
          },
          { name: 'Lama', preferred: false, language: 'en', script: 'Latin', observed_source: 'doc:2' },
        ],
        relationships: [
          {
            direction: 'out',
            other_entity: UUID_B,
            edge_type: 'authored',
            applicability: null,
            valid_from: ISO,
            valid_to: null,
          },
        ],
        created_at: ISO,
      },
      {
        id: UUID_B,
        entity_type: 'place',
        names: [
          {
            name: 'Lhasa',
            preferred: true,
            language: 'en',
            script: 'Latin',
            observed_source: null,
          },
        ],
        relationships: [
          {
            direction: 'in',
            other_entity: UUID,
            edge_type: 'located_in',
            applicability: null,
            valid_from: null,
            valid_to: null,
          },
        ],
        created_at: ISO,
      },
      {
        id: '33333333-3333-4333-8333-333333333333',
        entity_type: 'thing',
        names: [],
        relationships: [],
        created_at: ISO,
      },
    ],
  }
}

describe('EntitiesView', () => {
  it('renders each entity with preferred name, languages and relationships', async () => {
    stubOk(entities())
    render(<EntitiesView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/person — བླ་མ་/)).toBeTruthy())
    expect(screen.getByText(/place — Lhasa/)).toBeTruthy()
    // Preferred marker + language tag on the first entity
    expect(screen.getAllByText(/\(preferred\)/).length).toBeGreaterThan(0)
    expect(screen.getByText(/\[bo\]/)).toBeTruthy()
    // Relationship rows: out-direction (→) and in-direction (←) arrows
    expect(screen.getByText(/→ authored —/)).toBeTruthy()
    expect(screen.getByText(/← located_in —/)).toBeTruthy()
    // The "out" relationship carries a valid_from → "(since …)" suffix.
    expect(screen.getByText(/\(since \d{4}/)).toBeTruthy()
    // Empty-names entity falls back to its id as the card title.
    expect(screen.getByText(/thing — 33333333-3333/)).toBeTruthy()
  })

  it('renders empty state when the workspace has no entities', async () => {
    stubOk({ entities: [] })
    render(<EntitiesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No entities in this workspace yet.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for an unknown workspace', async () => {
    stubStatus(404)
    render(<EntitiesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<EntitiesView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
