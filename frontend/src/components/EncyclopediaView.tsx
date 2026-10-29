import { useCallback, useEffect, useState } from 'react'
import { fetchEncyclopedia, type TopicPage } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 7 — Encyclopedia (§24.1): pages, versions, human notes. Per §20.3 the
 * notes are the ONLY human content; generated page text is never embedded on
 * this page — only version metadata + supporting-claim references.
 */
export default function EncyclopediaView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<TopicPage[]>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchEncyclopedia(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.pages } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No encyclopedia pages in this workspace yet." />

  return (
    <div className="view">
      {state.data.map((p) => (
        <SectionCard key={p.id} title={p.title}>
          {p.versions.length === 0 ? (
            <DetailRow label="Versions" value="none generated yet" />
          ) : (
            p.versions.map((v) => (
              <details key={v.id} className="version-block">
                <summary>
                  revision {v.revision}
                  {v.freshness ? ` — ${v.freshness}` : ''}
                </summary>
                <DetailRow
                  label="Supporting claims"
                  value={
                    Object.keys(v.supporting_claims).length === 0
                      ? 'none'
                      : Object.entries(v.supporting_claims)
                          .map(([k, val]) => `${k}: ${JSON.stringify(val)}`)
                          .join('; ')
                  }
                />
                <DetailRow label="Created" value={v.created_at ?? '—'} />
              </details>
            ))
          )}
          {p.notes.length > 0 && (
            <div className="notes">
              <h4>Human notes</h4>
              {p.notes.map((n) => (
                <blockquote key={n.id} className="note-block">
                  <p>{n.note}</p>
                  <footer>
                    {n.created_at}
                    {n.updated_at && n.updated_at !== n.created_at ? ` (updated ${n.updated_at})` : ''}
                  </footer>
                </blockquote>
              ))}
            </div>
          )}
        </SectionCard>
      ))}
    </div>
  )
}
