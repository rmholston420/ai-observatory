import { useCallback, useEffect, useState } from 'react'
import { fetchAgentContext, type ContextPacket } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 11 — Agent context (§24.1): built context packets + token accounting.
 * The endpoint is gate-checked (packets embed evidence); denials render as
 * the distinct auth_denied state, never as data.
 */
export default function AgentContextView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<ContextPacket[]>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchAgentContext(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.packets } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No context packets built yet." />

  return (
    <div className="view">
      {state.data.map((p) => (
        <SectionCard key={p.id} title={`packet ${p.id.slice(0, 8)}`}>
          <DetailRow label="Evidence selected" value={String(p.evidence_count)} />
          <DetailRow label="Contradictions" value={String(p.contradiction_count)} />
          <DetailRow label="Token accounting" value={JSON.stringify(p.token_accounting)} />
          {Array.isArray(p.warnings) && p.warnings.length > 0 && (
            <ul className="warning-list">
              {p.warnings.map((w, i) => (
                <li key={i}>{typeof w === 'string' ? w : JSON.stringify(w)}</li>
              ))}
            </ul>
          )}
          <DetailRow label="Created" value={p.created_at ?? '—'} />
        </SectionCard>
      ))}
    </div>
  )
}
