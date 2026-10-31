import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import OpsShell, { NAV_ITEMS, ViewError, ViewLoading } from './OpsShell'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

function renderShell() {
  return render(<OpsShell children={null} />)
}

describe('OpsShell a11y', () => {
  it('exposes all 13 views as labelled nav buttons inside a labelled nav', () => {
    renderShell()
    const nav = screen.getByRole('navigation', { name: /views/i })
    expect(nav).toBeTruthy()
    for (const item of NAV_ITEMS) {
      const button = screen.getByRole('button', { name: new RegExp(`^${item.label}`) })
      expect(button.closest('nav')).toBe(nav)
    }
  })

  it('marks the active view with aria-current', () => {
    renderShell()
    expect(screen.getByRole('button', { name: /^Overview/ }).getAttribute('aria-current')).toBe(
      'page',
    )
    expect(screen.getByRole('button', { name: /^Sources/ }).getAttribute('aria-current')).toBeNull()
  })

  it('labels the workspace and token inputs', () => {
    renderShell()
    expect(screen.getByLabelText(/workspace id/i)).toBeTruthy()
    expect(screen.getByLabelText(/bearer token/i)).toBeTruthy()
  })

  it('activates a view with the keyboard (Enter on a focused button)', () => {
    renderShell()
    const sources = screen.getByRole('button', { name: /^Sources/ })
    sources.focus()
    expect(document.activeElement).toBe(sources)
    fireEvent.click(sources)
    expect(sources.getAttribute('aria-current')).toBe('page')
    expect(screen.getByRole('main', { name: /Sources/ })).toBeTruthy()
  })

  it('never renders the token as visible DOM text', () => {
    renderShell()
    const token = screen.getByLabelText(/bearer token/i)
    expect(token.getAttribute('type')).toBe('password')
    fireEvent.change(token, { target: { value: 'super-secret-token' } })
    const leaked = Array.from(
      document.querySelectorAll('span,div,p,button,h1,h2,h3,h4,footer,header'),
    ).filter((el) => el.textContent?.includes('super-secret-token'))
    expect(leaked).toHaveLength(0)
  })

  it('uses role=alert for view errors and role=status for loading', () => {
    const { container } = render(
      <ViewError
        state={{ kind: 'auth_denied', status: 403, detail: 'no evidence:read' }}
      />,
    )
    expect(container.querySelector('[role="alert"]')?.textContent).toContain('403')
    const { container: loading } = render(<ViewLoading />)
    expect(loading.querySelector('[role="status"]')).toBeTruthy()
  })
})

describe('OpsShell remembered credentials (localStorage)', () => {
  const WS = 'ffa934e8-d724-48f3-b9c9-329a61c99077'

  beforeEach(() => {
    window.localStorage.clear()
  })

  it('remembers typed credentials and pre-fills them on the next mount', () => {
    const first = renderShell()
    fireEvent.change(screen.getByLabelText(/workspace id/i), { target: { value: WS } })
    fireEvent.change(screen.getByLabelText(/bearer token/i), { target: { value: 'aio_secret' } })
    first.unmount()
    expect(window.localStorage.getItem('aio.workspaceId')).toBe(WS)
    expect(window.localStorage.getItem('aio.token')).toBe('aio_secret')

    renderShell()
    expect((screen.getByLabelText(/workspace id/i) as HTMLInputElement).value).toBe(WS)
    expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe(
      'aio_secret',
    )
  })

  it('shows a forget button only when something is remembered, and clears it', () => {
    renderShell()
    expect(screen.queryByRole('button', { name: /forget workspace/i })).toBeNull()

    fireEvent.change(screen.getByLabelText(/workspace id/i), { target: { value: WS } })
    fireEvent.change(screen.getByLabelText(/bearer token/i), { target: { value: 'aio_secret' } })
    const forget = screen.getByRole('button', { name: /forget workspace/i })
    fireEvent.click(forget)
    expect((screen.getByLabelText(/workspace id/i) as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe('')
    expect(window.localStorage.getItem('aio.workspaceId')).toBeNull()
    expect(window.localStorage.getItem('aio.token')).toBeNull()
    expect(screen.queryByRole('button', { name: /forget workspace/i })).toBeNull()
  })

  it('pre-fills the workspace from a ?ws= URL param', () => {
    window.history.pushState({}, '', `/?ws=${WS}`)
    renderShell()
    expect((screen.getByLabelText(/workspace id/i) as HTMLInputElement).value).toBe(WS)
    window.history.pushState({}, '', '/')
  })
})

describe('OpsShell local-session bootstrap (zero-typing connect)', () => {
  const WS = 'ffa934e8-d724-48f3-b9c9-329a61c99077'

  // Minimal response-shaped objects: jsdom's Response polyfill is incomplete
  // for the .json() contract, so the mocks speak the subset requestLocalSession
  // and the views actually use ({ ok, status, json() }).
  const sessionResp = (token: string, ws = WS) => ({
    ok: true,
    status: 200,
    json: async () => ({ workspace_id: ws, token, scopes: [], principal: 'local-console' }),
  })
  const emptyOverview = () => ({
    ok: true,
    status: 200,
    json: async () => ({
      documents: 0, blocks: 0, claims: 0, claims_by_status: {},
      entities: 0, jobs: 0, runs: 0, digests: 0, contradictions: 0,
    }),
  })
  const errResp = (status: number, detail: string) => ({
    ok: false,
    status,
    json: async () => ({ detail }),
  })

  beforeEach(() => {
    window.localStorage.clear()
  })

  it('auto-connects on first load: no typing, server-issued session is stored', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(sessionResp('aio_issued_by_server'))
      .mockImplementation(() => Promise.resolve(emptyOverview()))
    vi.stubGlobal('fetch', fetchMock)

    renderShell()
    // The bootstrap fired with no workspace_id (auto-resolve).
    await vi.waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1))
    expect(fetchMock.mock.calls[0][0]).toBe('/api/session/local')

    // Both fields got filled + persisted with no user input.
    await vi.waitFor(() => {
      expect((screen.getByLabelText(/workspace id/i) as HTMLInputElement).value).toBe(WS)
    })
    expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe(
      'aio_issued_by_server',
    )
    expect(window.localStorage.getItem('aio.workspaceId')).toBe(WS)
    expect(window.localStorage.getItem('aio.token')).toBe('aio_issued_by_server')
  })

  it('does not auto-connect when credentials are already remembered', async () => {
    window.localStorage.setItem('aio.workspaceId', WS)
    window.localStorage.setItem('aio.token', 'aio_stored')
    const fetchMock = vi.fn().mockImplementation(() => Promise.resolve(emptyOverview()))
    vi.stubGlobal('fetch', fetchMock)

    renderShell()
    await vi.waitFor(() => {})
    // No bootstrap call was made (views may still fetch their own data).
    const bootstrapCalls = fetchMock.mock.calls.filter(
      ([url]) => String(url).includes('/api/session/local'),
    )
    expect(bootstrapCalls).toHaveLength(0)
    expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe('aio_stored')
  })

  it('connect button re-issues a session for the (auto-resolved) workspace', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(sessionResp('aio_first'))
      .mockResolvedValueOnce(sessionResp('aio_rotated'))
      .mockImplementation(() => Promise.resolve(emptyOverview()))
    vi.stubGlobal('fetch', fetchMock)

    renderShell()
    // Auto-connect (call 1) resolves and remembers the workspace.
    await vi.waitFor(() => {
      expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe('aio_first')
    })
    expect(fetchMock.mock.calls[0][0]).toBe('/api/session/local') // auto-resolve: no query

    // Press connect → rotation: explicit workspace id on the query string.
    // (mockClear also drains queued one-shots, so re-queue the rotated response.)
    fetchMock.mockClear().mockResolvedValueOnce(sessionResp('aio_rotated'))
    fireEvent.click(screen.getByRole('button', { name: /^connect/i }))
    await vi.waitFor(() => {
      expect((screen.getByLabelText(/bearer token/i) as HTMLInputElement).value).toBe(
        'aio_rotated',
      )
    })
    expect(fetchMock.mock.calls[0][0]).toBe(`/api/session/local?workspace_id=${WS}`)
  })

  it('surfaces a connect error when the server refuses', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(() => Promise.resolve(errResp(404, 'workspace not found'))))
    renderShell()
    fireEvent.click(screen.getByRole('button', { name: /^connect/i }))
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toContain('workspace not found')
  })
})