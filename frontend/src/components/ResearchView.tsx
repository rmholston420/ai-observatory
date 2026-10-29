import { useCallback, useEffect, useState } from 'react'
import { fetchResearch, type Research } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 9 — Research (§24.1): open questions + hypotheses. Hypotheses must
 * carry their falsification test (spec §21.5) — it is rendered first.
 */
export default function ResearchView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Research>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchResearch(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const { questions, hypotheses } = state.data
  if (questions.length === 0 && hypotheses.length === 0) {
    return <ViewEmpty label="No research questions or hypotheses yet." />
  }

  return (
    <div className="view">
      <SectionCard title={`Questions (${questions.length})`}>
        {questions.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          questions.map((q) => (
            <div key={q.id} className="research-item">
              <DetailRow label="Status" value={q.status} />
              <DetailRow label="Question" value={q.question} />
              {q.motivation && <DetailRow label="Motivation" value={q.motivation} />}
              <DetailRow label="Created" value={q.created_at ?? '—'} />
            </div>
          ))
        )}
      </SectionCard>

      <SectionCard title={`Hypotheses (${hypotheses.length})`}>
        {hypotheses.length === 0 ? (
          <p className="view-empty">none</p>
        ) : (
          hypotheses.map((h) => (
            <div key={h.id} className="research-item">
              <DetailRow label="Status" value={h.status} />
              <DetailRow label="Novelty" value={h.novelty_label} />
              <DetailRow label="Falsification test" value={h.falsification_test} />
              <DetailRow label="Observation" value={h.observation} />
              {h.closest_known_prior_art && (
                <DetailRow label="Closest prior art" value={h.closest_known_prior_art} />
              )}
              <DetailRow label="Title" value={h.title} />
              <DetailRow label="Created" value={h.created_at ?? '—'} />
            </div>
          ))
        )}
      </SectionCard>
    </div>
  )
}
