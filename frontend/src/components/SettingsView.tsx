import { useCallback, useEffect, useState } from 'react'
import { fetchSettings, type ModelProfile } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 13 — Settings (§24.1): model profiles + limits. The API exposes
 * base_url (an operator-visible endpoint) but never credentials — this view
 * renders exactly what the backend is willing to show.
 */
export default function SettingsView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<ModelProfile[]>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchSettings(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.model_profiles } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No model profiles configured." />

  return (
    <div className="view">
      {state.data.map((p) => (
        <SectionCard key={p.id} title={`${p.kind} — ${p.name}${p.active ? ' (active)' : ''}`}>
          <DetailRow label="Model" value={p.model} />
          <DetailRow label="Base URL" value={p.base_url} />
          {p.dimensions !== null && <DetailRow label="Dimensions" value={String(p.dimensions)} />}
        </SectionCard>
      ))}
    </div>
  )
}
