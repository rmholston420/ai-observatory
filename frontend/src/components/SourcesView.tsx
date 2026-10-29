import { useCallback, useEffect, useState } from 'react'
import { fetchSources, type Source } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 2 — Sources (§24.1): connector policies, cursors, coverage.
 * Metadata only — no evidence text is exposed on this endpoint.
 */
export default function SourcesView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Source[]>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchSources(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.sources } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No sources in this workspace yet." />

  return (
    <div className="view">
      {state.data.map((s) => (
        <SectionCard key={s.id} title={`${s.connector_type} — ${s.publisher ?? s.endpoint ?? s.id}`}>
          <DetailRow label="Enabled" value={s.enabled ? 'yes' : 'no'} />
          <DetailRow label="Schedule" value={s.schedule ?? '—'} />
          <DetailRow label="Documents" value={String(s.document_count)} />
          <DetailRow label="Coverage" value={s.coverage_status} />
          <DetailRow label="Last success" value={s.last_success_at ?? 'never'} />
          <DetailRow label="Cursor" value={JSON.stringify(s.cursor ?? null)} />
          {s.policy ? (
            <>
              <DetailRow
                label="Policy: collect/retain/export"
                value={`${s.policy.collection_allowed ? 'allowed' : 'denied'} / ${
                  s.policy.retention_allowed ? 'allowed' : 'denied'
                } / ${s.policy.export_allowed ? 'allowed' : 'denied'}`}
              />
              {s.policy.rate_policy !== null && s.policy.rate_policy !== undefined && (
                <DetailRow label="Rate policy" value={JSON.stringify(s.policy.rate_policy)} />
              )}
              {s.policy.review_notes && (
                <DetailRow label="Review notes" value={s.policy.review_notes} />
              )}
            </>
          ) : (
            <DetailRow label="Policy" value="none recorded" />
          )}
        </SectionCard>
      ))}
    </div>
  )
}
