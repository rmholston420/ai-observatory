import type { CheckStatus } from '../lib/health'

export type BadgeState = 'ready' | 'degraded' | 'down' | 'unknown'

const LABELS: Record<BadgeState, string> = {
  ready: 'Ready',
  degraded: 'Degraded',
  down: 'Backend down',
  unknown: 'Checking…',
}

/**
 * Maps the /readyz payload to a display state. `degraded` = not_ready (settings
 * valid but a check such as the DB failed); `ready` = fully ready.
 */
export function badgeStateFor(status: 'ready' | 'not_ready' | undefined): BadgeState {
  if (status === 'ready') return 'ready'
  if (status === 'not_ready') return 'degraded'
  return 'unknown'
}

export function checkLabel(status: CheckStatus | undefined): string {
  switch (status) {
    case 'ok':
      return 'ok'
    case 'error':
      return 'error'
    case 'skipped':
      return 'skipped'
    default:
      return '—'
  }
}

export default function StatusBadge({ state }: { state: BadgeState }) {
  return (
    <span className={`status ${state}`} role="status" aria-live="polite">
      <span className="dot" aria-hidden="true" />
      {LABELS[state]}
    </span>
  )
}
