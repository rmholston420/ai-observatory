import { useCallback, useEffect, useState } from 'react'
import StatusBadge, { badgeStateFor, checkLabel } from './components/StatusBadge'
import OpsShell from './components/OpsShell'
import EvidencePanel from './components/EvidencePanel'
import {
  fetchHealthz,
  fetchReadyz,
  type FetchResult,
  type Healthz,
  type Readyz,
} from './lib/health'

const REFRESH_INTERVAL_MS = 10_000

type ReadyState =
  | { kind: 'loading' }
  | { kind: 'result'; result: FetchResult<Readyz> }

type LiveState =
  | { kind: 'loading' }
  | { kind: 'result'; result: FetchResult<Healthz> }

/**
 * Backend readiness panel (single live status in the app). Rendered inside
 * the ops shell's footer so service health is always visible beside views.
 */
function ReadinessPanel() {
  const [ready, setReady] = useState<ReadyState>({ kind: 'loading' })
  const [live, setLive] = useState<LiveState>({ kind: 'loading' })
  const [refreshing, setRefreshing] = useState(false)

  const refresh = useCallback(async () => {
    setRefreshing(true)
    const [r, h] = await Promise.all([fetchReadyz(), fetchHealthz()])
    setReady({ kind: 'result', result: r })
    setLive({ kind: 'result', result: h })
    setRefreshing(false)
  }, [])

  useEffect(() => {
    void refresh()
    const id = setInterval(() => void refresh(), REFRESH_INTERVAL_MS)
    return () => clearInterval(id)
  }, [refresh])

  const readyz: Readyz | undefined =
    ready.kind === 'result' && ready.result.kind === 'ok'
      ? ready.result.data
      : undefined

  const healthz: Healthz | undefined =
    live.kind === 'result' && live.result.kind === 'ok'
      ? live.result.data
      : undefined

  let badge = badgeStateFor(readyz?.status)
  let detail: string
  if (ready.kind === 'loading') {
    detail = 'Querying /readyz…'
  } else if (ready.kind === 'result' && ready.result.kind === 'down') {
    badge = 'down'
    detail = `/readyz unreachable (${ready.result.reason})`
  } else if (readyz !== undefined) {
    detail = `service ${readyz.service} v${readyz.version}`
  } else {
    badge = 'down'
    detail = 'unexpected state'
  }

  return (
    <div className="readiness-panel">
      <h2>Backend</h2>
      <StatusBadge state={badge} />
      <div className="status-details">
        <p>{detail}</p>
        {readyz !== undefined && (
          <ul className="checks">
            <li>settings: {checkLabel(readyz.checks.settings.status)}</li>
            <li>database: {checkLabel(readyz.checks.database.status)}</li>
          </ul>
        )}
        {healthz !== undefined && (
          <p>
            liveness ok ({healthz.service} v{healthz.version})
          </p>
        )}
        {ready.kind === 'result' && ready.result.kind === 'down' && (
          <p className="down-reason">reason: {ready.result.reason}</p>
        )}
      </div>
      <div className="retry">
        <button type="button" onClick={() => void refresh()} disabled={refreshing}>
          {refreshing ? 'Refreshing…' : 'Refresh'}
        </button>
      </div>
    </div>
  )
}

/**
 * App = operational console (§24 Step 20): the ops shell with its 13-view
 * nav (inc 2 ships Overview, Claims, Evidence inspector, Review queue) plus
 * the backend readiness panel and the original evidence demo panel.
 */
function App() {
  return (
    <OpsShell>
      <ReadinessPanel />
      <EvidencePanel />
    </OpsShell>
  )
}

export default App
