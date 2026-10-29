import { useCallback, useEffect, useState } from 'react'
import { fetchExperiments, type Experiments } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 10 — Experiments (§24.1): proposals + imported runs. Proposals are
 * propose-only (the knowledge service never executes); runs appear here
 * only after an authorized import.
 */
export default function ExperimentsView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Experiments>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchExperiments(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const { proposals, runs } = state.data
  if (proposals.length === 0 && runs.length === 0) {
    return <ViewEmpty label="No experiment proposals or runs yet." />
  }

  return (
    <div className="view">
      <SectionCard title={`Proposals (${proposals.length})`}>
        {proposals.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          proposals.map((p) => (
            <details key={p.id} className="research-item">
              <summary>
                {p.status} — {p.title}
              </summary>
              <DetailRow label="Baseline" value={JSON.stringify(p.baseline)} />
              <DetailRow label="Intervention" value={JSON.stringify(p.intervention)} />
              <DetailRow label="Workload" value={JSON.stringify(p.workload)} />
              <DetailRow label="Metrics" value={JSON.stringify(p.metrics)} />
              <DetailRow label="Decision rule" value={JSON.stringify(p.decision_rule)} />
              <DetailRow label="Approval reference" value={JSON.stringify(p.approval_reference)} />
              {p.code_revision && <DetailRow label="Code revision" value={p.code_revision} />}
              <DetailRow label="Created" value={p.created_at ?? '—'} />
            </details>
          ))
        )}
      </SectionCard>

      <SectionCard title={`Imported runs (${runs.length})`}>
        {runs.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          runs.map((r) => (
            <div key={r.id} className="research-item">
              <DetailRow label="Proposal" value={r.proposal_id.slice(0, 8)} />
              <DetailRow label="Outcome" value={JSON.stringify(r.outcome)} />
              <DetailRow label="Metrics" value={JSON.stringify(r.metrics_results)} />
              {r.wall_clock_s !== null && <DetailRow label="Wall clock" value={`${r.wall_clock_s}s`} />}
              {r.notes && <DetailRow label="Notes" value={r.notes} />}
              <DetailRow label="Imported" value={r.imported_at ?? '—'} />
            </div>
          ))
        )}
      </SectionCard>
    </div>
  )
}
