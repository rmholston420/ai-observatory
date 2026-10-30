import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen, waitFor } from '@testing-library/react'
import SettingsView from './SettingsView'
import { UUID, stubDown, stubOk, stubStatus } from '../test-utils'
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function profiles() {
  return {
    model_profiles: [
      {
        id: UUID,
        kind: 'llm',
        name: 'code-27b',
        base_url: 'http://127.0.0.1:8090/v1',
        model: 'qwen3.8-27b-code',
        dimensions: null,
        active: true,
      },
      {
        id: UUID + 'b',
        kind: 'embedding',
        name: 'embed-0.6b',
        base_url: 'http://127.0.0.1:8091/v1',
        model: 'qwen3-embedding-0.6b',
        dimensions: 1024,
        active: false,
      },
    ],
  }
}

describe('SettingsView', () => {
  it('renders each model profile with its metadata (active marker + dimensions)', async () => {
    stubOk(profiles())
    render(<SettingsView workspaceId="ws" token="t" />)
    await waitFor(() => expect(screen.getByText(/code-27b \(active\)/)).toBeTruthy())
    expect(screen.getByText(/embed-0\.6b/)).toBeTruthy()
    expect(screen.getAllByText('qwen3.8-27b-code').length).toBe(1)
    expect(screen.getByText('http://127.0.0.1:8090/v1')).toBeTruthy()
    // Only the embedding profile carries a dimensions field.
    expect(screen.getByText('Dimensions')).toBeTruthy()
    expect(screen.getByText('1024')).toBeTruthy()
  })

  it('shows the empty state when no profiles are configured', async () => {
    stubOk({ model_profiles: [] })
    render(<SettingsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByText('No model profiles configured.')).toBeTruthy(),
    )
  })

  it('renders the not-found state for an unknown workspace', async () => {
    stubStatus(404)
    render(<SettingsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('workspace not found'),
    )
  })

  it('renders the auth-denied state with the server detail', async () => {
    stubStatus(401, 'invalid token')
    render(<SettingsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Access denied (HTTP 401)'),
    )
    expect(screen.getByRole('alert').textContent).toContain('invalid token')
  })

  it('renders the backend-down state when the network rejects', async () => {
    stubDown()
    render(<SettingsView workspaceId="ws" token="t" />)
    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toContain('Backend unreachable'),
    )
  })
})
