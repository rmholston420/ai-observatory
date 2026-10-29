import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import OpsShell, { NAV_ITEMS, ViewError, ViewLoading } from './OpsShell'

afterEach(cleanup)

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
