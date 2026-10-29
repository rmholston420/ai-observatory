import { useState, type ReactNode } from 'react'
import OverviewView from './OverviewView'
import ClaimsView from './ClaimsView'
import EvidenceView from './EvidenceView'
import ReviewView from './ReviewView'
import SourcesView from './SourcesView'
import DocumentsView from './DocumentsView'
import EntitiesView from './EntitiesView'
import EncyclopediaView from './EncyclopediaView'
import ResearchView from './ResearchView'
import ExperimentsView from './ExperimentsView'
import AgentContextView from './AgentContextView'
import OperationsView from './OperationsView'
import SettingsView from './SettingsView'

export type ViewId =
  | 'overview'
  | 'sources'
  | 'documents'
  | 'claims'
  | 'evidence'
  | 'entities'
  | 'encyclopedia'
  | 'review'
  | 'research'
  | 'experiments'
  | 'agent-context'
  | 'operations'
  | 'settings'

export interface NavItem {
  id: ViewId
  label: string
  description: string
}

/** All 13 views required by §24.1, in spec order. */
export const NAV_ITEMS: NavItem[] = [
  { id: 'overview', label: 'Overview', description: 'Backlog, coverage, failures' },
  { id: 'sources', label: 'Sources', description: 'Policies, cursors, coverage' },
  { id: 'documents', label: 'Documents', description: 'Versions, parse runs' },
  { id: 'claims', label: 'Claims', description: 'Assertions, evidence, status' },
  { id: 'evidence', label: 'Evidence inspector', description: 'Block, translation, claims' },
  { id: 'entities', label: 'Entities', description: 'Names, relationships' },
  { id: 'encyclopedia', label: 'Encyclopedia', description: 'Pages, versions, notes' },
  { id: 'review', label: 'Review queue', description: 'Proposals: approve / reject' },
  { id: 'research', label: 'Research', description: 'Questions, hypotheses' },
  { id: 'experiments', label: 'Experiments', description: 'Proposals, imported runs' },
  { id: 'agent-context', label: 'Agent context', description: 'Packets, token accounting' },
  { id: 'operations', label: 'Operations', description: 'Jobs, schedules, model calls' },
  { id: 'settings', label: 'Settings', description: 'Model profiles, limits' },
]

/**
 * Shared result renderer for every ops view (§24.4): loading, auth denial,
 * not-found, partial failure and success are all distinct states with explicit
 * text. Status is never conveyed by color alone — each state carries a label.
 */
export type ViewState<T> =
  | { kind: 'loading' }
  | { kind: 'auth_denied'; status: number; detail: string }
  | { kind: 'not_found'; detail: string }
  | { kind: 'rejected'; status: number; detail: string }
  | { kind: 'down'; reason: string }
  | { kind: 'ok'; data: T }

export function ViewError({
  state,
  onRetry,
  retryHint,
}: {
  state: Exclude<ViewState<never>, { kind: 'loading' | 'ok' }>
  onRetry?: () => void
  retryHint?: string
}) {
  let title = 'Error'
  let detail = ''
  if (state.kind === 'auth_denied') {
    title = `Access denied (HTTP ${state.status})`
    detail = state.detail
  } else if (state.kind === 'not_found') {
    title = 'Not found'
    detail = state.detail
  } else if (state.kind === 'rejected') {
    title = `Rejected (HTTP ${state.status})`
    detail = state.detail
  } else if (state.kind === 'down') {
    title = 'Backend unreachable'
    detail = state.reason
  }
  return (
    <div role="alert" className="view-error">
      <p className="view-error-title">
        {title}
      </p>
      {detail && <p className="view-error-detail">{detail}</p>}
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          {retryHint ?? 'Retry'}
        </button>
      )}
    </div>
  )
}

export function ViewLoading() {
  return (
    <p role="status" aria-live="polite" className="view-loading">
      Loading…
    </p>
  )
}

export function ViewEmpty({ label }: { label: string }) {
  return <p className="view-empty">{label}</p>
}

export function DetailRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="detail-row">
      <span className="detail-label">{label}</span>
      <span className="detail-value">{value}</span>
    </div>
  )
}

export function SectionCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="card" aria-label={title}>
      <h3 className="card-title">{title}</h3>
      {children}
    </section>
  )
}

/**
 * App shell (inc 2): workspace/token inputs (kept in memory; tokens are
 * never persisted) + keyboard-operable view nav + the active view. Backend
 * readiness is rendered by the app's ReadinessPanel (single source, so the
 * UI shows exactly one live status).
 */
export default function OpsShell({ children }: { children: ReactNode }) {
  const [workspaceId, setWorkspaceId] = useState('')
  const [token, setToken] = useState('')
  const [active, setActive] = useState<ViewId>('overview')

  const activeItem = NAV_ITEMS.find((n) => n.id === active) ?? NAV_ITEMS[0]

  return (
    <div className="ops-shell">
      <header className="ops-header">
        <h1>AI Observatory</h1>
        <span className="ops-subtitle">operational console</span>
      </header>

      <form
        className="ops-config"
        aria-label="Workspace and token"
        onSubmit={(e) => e.preventDefault()}
      >
        <label className="ops-field">
          <span>Workspace ID</span>
          <input
            type="text"
            value={workspaceId}
            onChange={(e) => setWorkspaceId(e.target.value.trim())}
            placeholder="uuid"
            aria-label="Workspace ID"
          />
        </label>
        <label className="ops-field">
          <span>Token</span>
          <input
            type="password"
            value={token}
            onChange={(e) => setToken(e.target.value.trim())}
            placeholder="bearer token"
            aria-label="Bearer token"
            autoComplete="off"
          />
        </label>
      </form>

      <nav className="ops-nav" aria-label="Views">
        <ul>
          {NAV_ITEMS.map((item) => (
            <li key={item.id}>
              <button
                type="button"
                className={item.id === active ? 'nav-item active' : 'nav-item'}
                onClick={() => setActive(item.id)}
                aria-current={item.id === active ? 'page' : undefined}
              >
                <span className="nav-label">{item.label}</span>
                <span className="nav-desc">{item.description}</span>
              </button>
            </li>
          ))}
        </ul>
      </nav>

      <main className="ops-main" aria-label={activeItem.label}>
        {workspaceId.length === 0 || token.length === 0 ? (
          <ViewEmpty label="Enter a workspace ID and token above to load this view." />
        ) : (
          <ViewHost active={active} workspaceId={workspaceId} token={token} />
        )}
      </main>
      {children}
    </div>
  )
}

/**
 * Renders the active view with its own fetch lifecycle. The host is a plain
 * component (not a hook consumer) so each view can be tested in isolation.
 */
export function ViewHost({
  active,
  workspaceId,
  token,
}: {
  active: ViewId
  workspaceId: string
  token: string
}) {
  switch (active) {
    case 'overview':
      return <OverviewView workspaceId={workspaceId} token={token} />
    case 'sources':
      return <SourcesView workspaceId={workspaceId} token={token} />
    case 'documents':
      return <DocumentsView workspaceId={workspaceId} token={token} />
    case 'claims':
      return <ClaimsView workspaceId={workspaceId} token={token} />
    case 'evidence':
      return <EvidenceView workspaceId={workspaceId} token={token} />
    case 'entities':
      return <EntitiesView workspaceId={workspaceId} token={token} />
    case 'encyclopedia':
      return <EncyclopediaView workspaceId={workspaceId} token={token} />
    case 'review':
      return <ReviewView workspaceId={workspaceId} token={token} />
    case 'research':
      return <ResearchView workspaceId={workspaceId} token={token} />
    case 'experiments':
      return <ExperimentsView workspaceId={workspaceId} token={token} />
    case 'agent-context':
      return <AgentContextView workspaceId={workspaceId} token={token} />
    case 'operations':
      return <OperationsView workspaceId={workspaceId} token={token} />
    case 'settings':
      return <SettingsView workspaceId={workspaceId} token={token} />
  }
}
