import { useCallback, useEffect, useState } from 'react'
import { fetchDocuments, type Document } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 3 — Documents (§24.1): versions, digests, parse runs.
 * Ingestion diagnosis lives here: a failing parse run with its error and
 * block count is visible without touching SQL.
 */
export default function DocumentsView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Document[]>>({ kind: 'loading' })
  const [expanded, setExpanded] = useState<string | null>(null)

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchDocuments(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.documents } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No documents in this workspace yet." />

  return (
    <div className="view">
      {state.data.map((d) => {
        const open = expanded === d.id
        return (
          <SectionCard key={d.id} title={d.title ?? d.stable_key}>
            <DetailRow label="Stable key" value={d.stable_key} />
            <DetailRow label="Created" value={d.created_at ?? '—'} />
            <DetailRow label="Versions" value={String(d.versions.length)} />
            <button
              type="button"
              className="btn"
              aria-expanded={open}
              onClick={() => setExpanded(open ? null : d.id)}
            >
              {open ? 'Hide' : 'Show'} versions
            </button>
            {open &&
              d.versions.map((v) => (
                <details key={v.id} className="version-block">
                  <summary>
                    version {v.id.slice(0, 8)} — raw {v.raw_digest.slice(0, 12)} / normalized{' '}
                    {v.normalized_digest ? v.normalized_digest.slice(0, 12) : 'pending'}
                  </summary>
                  <DetailRow
                    label="Published / modified"
                    value={`${v.source_published_at ?? '—'} / ${v.source_modified_at ?? '—'}`}
                  />
                  {v.parse_runs.map((r) => (
                    <div key={r.id} className="parse-run">
                      <DetailRow label="Parser" value={r.parser} />
                      <DetailRow label="Status" value={r.status} />
                      <DetailRow label="Blocks" value={String(r.block_count)} />
                      {r.error && <DetailRow label="Error" value={r.error} />}
                      <DetailRow
                        label="Window"
                        value={`${r.started_at ?? '—'} → ${r.finished_at ?? '—'}`}
                      />
                    </div>
                  ))}
                </details>
              ))}
          </SectionCard>
        )
      })}
    </div>
  )
}
