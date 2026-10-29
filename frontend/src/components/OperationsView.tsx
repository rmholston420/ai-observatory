import { useCallback, useEffect, useState } from 'react'
import { fetchOperations, type Operations } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 12 — Operations (§24.1): jobs (with per-attempt detail), schedules,
 * model-call metadata (tokens/latency, never payloads). Diagnosis view.
 */
export default function OperationsView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Operations>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchOperations(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const { jobs, schedules, model_calls } = state.data
  if (jobs.length === 0 && schedules.length === 0 && model_calls.length === 0) {
    return <ViewEmpty label="No operations recorded yet." />
  }

  return (
    <div className="view">
      <SectionCard title={`Jobs (${jobs.length})`}>
        {jobs.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          jobs.map((j) => (
            <details key={j.id} className="research-item">
              <summary>
                {j.status} — {j.kind} ({j.attempts})
              </summary>
              {j.last_error && <DetailRow label="Last error" value={j.last_error} />}
              {j.lease_owner && <DetailRow label="Lease owner" value={j.lease_owner.slice(0, 8)} />}
              <DetailRow label="Finished" value={j.finished_at ?? '—'} />
              {j.attempts_detail.map((a) => (
                <div key={a.attempt} className="attempt-row">
                  <DetailRow label={`Attempt ${a.attempt}`} value={a.outcome} />
                  {a.error && <DetailRow label="Error" value={a.error} />}
                </div>
              ))}
            </details>
          ))
        )}
      </SectionCard>

      <SectionCard title={`Schedules (${schedules.length})`}>
        {schedules.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          schedules.map((s) => (
            <div key={s.id} className="research-item">
              <DetailRow label="Name" value={s.name} />
              <DetailRow label="Cron" value={s.cron} />
              <DetailRow label="Job kind" value={s.job_kind} />
              <DetailRow label="Enabled" value={s.enabled ? 'yes' : 'no'} />
              <DetailRow label="Next / last run" value={`${s.next_run_at ?? '—'} / ${s.last_run_at ?? '—'}`} />
            </div>
          ))
        )}
      </SectionCard>

      <SectionCard title={`Model calls (${model_calls.length})`}>
        {model_calls.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          model_calls.map((m) => (
            <div key={m.id} className="research-item">
              <DetailRow label="Prompt version" value={m.prompt_version ?? '—'} />
              <DetailRow label="Tokens" value={`${m.tokens_in} in / ${m.tokens_out} out`} />
              {m.latency_ms !== null && <DetailRow label="Latency" value={`${m.latency_ms} ms`} />}
              {m.error && <DetailRow label="Error" value={m.error} />}
            </div>
          ))
        )}
      </SectionCard>
    </div>
  )
}
