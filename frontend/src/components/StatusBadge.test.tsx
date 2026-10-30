import { describe, expect, it } from 'vitest'
import { render, screen } from '@testing-library/react'
import StatusBadge, { badgeStateFor, checkLabel } from './StatusBadge'

describe('badgeStateFor', () => {
  it('maps ready/not_ready/undefined to the display states', () => {
    expect(badgeStateFor('ready')).toBe('ready')
    expect(badgeStateFor('not_ready')).toBe('degraded')
    expect(badgeStateFor(undefined)).toBe('unknown')
  })
})

describe('checkLabel', () => {
  it('labels each check status distinctly and defaults to —', () => {
    expect(checkLabel('ok')).toBe('ok')
    expect(checkLabel('error')).toBe('error')
    expect(checkLabel('skipped')).toBe('skipped')
    expect(checkLabel(undefined)).toBe('—')
  })
})

describe('StatusBadge', () => {
  it('renders the label for every state (status is never color-only)', () => {
    for (const state of ['ready', 'degraded', 'down', 'unknown'] as const) {
      const { unmount } = render(<StatusBadge state={state} />)
      const badge = screen.getByRole('status')
      expect(badge.className).toContain(state)
      expect(badge.textContent).toBeTruthy()
      unmount()
    }
    // Spot-check the concrete labels
    const { unmount } = render(<StatusBadge state="degraded" />)
    expect(screen.getByRole('status').textContent).toContain('Degraded')
    unmount()
  })
})
