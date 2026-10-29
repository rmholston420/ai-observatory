import { useCallback, useEffect, useState } from 'react'
import { fetchEntities, type Entity } from '../lib/ops'
import { SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 6 — Entities (§24.1): names (all scripts/languages) + typed
 * relationships. No evidence text.
 */
export default function EntitiesView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Entity[]>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    const result = await fetchEntities(workspaceId, token)
    setState(result.kind === 'ok' ? { kind: 'ok', data: result.data.entities } : result)
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  if (state.data.length === 0) return <ViewEmpty label="No entities in this workspace yet." />

  return (
    <div className="view">
      {state.data.map((e) => {
        const preferred = e.names.find((n) => n.preferred)?.name ?? e.names[0]?.name ?? e.id
        return (
          <SectionCard key={e.id} title={`${e.entity_type} — ${preferred}`}>
            {e.names.length > 0 && (
              <ul className="entity-names">
                {e.names.map((n, i) => (
                  <li key={i}>
                    {n.name}
                    {n.preferred ? ' (preferred)' : ''}
                    {n.language ? ` [${n.language}]` : ''}
                  </li>
                ))}
              </ul>
            )}
            {e.relationships.length > 0 && (
              <ul className="relationships">
                {e.relationships.map((r, i) => (
                  <li key={i}>
                    {r.direction === 'out' ? '→' : '←'} {r.edge_type} — {r.other_entity.slice(0, 8)}
                    {r.valid_from ? ` (since ${r.valid_from})` : ''}
                  </li>
                ))}
              </ul>
            )}
          </SectionCard>
        )
      })}
    </div>
  )
}
