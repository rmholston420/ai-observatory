import { useCallback, useEffect, useState } from 'react'
import {
  fetchOverview,
  type Overview,
  type OverviewFailure,
} from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

export default function OverviewView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<Overview>>({ kind: 'loading' })

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchOverview(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const data = state.data

  return (
    <div className="view">
      <SectionCard title="Backlog">
        <dl className="count-grid">
          <CountRow label="Documents" value={data.counts.documents} />
          <CountRow label="Blocks" value={data.counts.blocks} />
          <CountRow label="Claims" value={data.counts.claims} />
          <CountRow label="Entities" value={data.counts.entities} />
          <CountRow label="Topic pages" value={data.counts.topic_pages} />
          <CountRow label="Hypotheses" value={data.counts.hypotheses} />
          <CountRow label="Experiment proposals" value={data.counts.experiment_proposals} />
        </dl>
      </SectionCard>

      <SectionCard title="Review queue (pending)">
        <dl className="count-grid">
          <CountRow
            label="Claim extraction change sets"
            value={data.review_queue.claim_extraction_change_sets}
          />
          <CountRow
            label="Taxonomy change proposals"
            value={data.review_queue.taxonomy_change_proposals}
          />
          <CountRow
            label="Entity resolution proposals"
            value={data.review_queue.entity_resolution_proposals}
          />
          <CountRow
            label="Contradiction proposals"
            value={data.review_queue.contradiction_proposals}
          />
          <CountRow
            label="Translation findings"
            value={data.review_queue.translation_findings}
          />
        </dl>
      </SectionCard>

      <SectionCard title="Coverage">
        <DetailRow
          label="Sources"
          value={String(data.coverage.total)}
        />
        {Object.keys(data.coverage.by_status).length === 0 ? (
          <ViewEmpty label="No coverage states recorded yet." />
        ) : (
          <dl className="count-grid">
            {Object.entries(data.coverage.by_status).map(([status, count]) => (
              <CountRow key={status} label={status} value={count} />
            ))}
          </dl>
        )}
      </SectionCard>

      <SectionCard title="Failed jobs">
        {data.failures.length === 0 ? (
          <ViewEmpty label="No failed or dead jobs." />
        ) : (
          <ul className="failure-list">
            {data.failures.map((f) => (
              <FailureRow key={f.id} failure={f} />
            ))}
          </ul>
        )}
      </SectionCard>
    </div>
  )
}

function CountRow({ label, value }: { label: string; value: number }) {
  return (
    <div className="count-row">
      <dt>{label}</dt>
      <dd>
        {value}
      </dd>
    </div>
  )
}

function FailureRow({ failure }: { failure: OverviewFailure }) {
  return (
    <li className="failure-item">
      <span className="failure-kind">{failure.kind}</span>
      <span className="failure-status">
        {failure.status}
      </span>
      <span className="failure-attempts">
        {failure.attempts} attempts
      </span>
      {failure.last_error && <span className="failure-error">{failure.last_error}</span>}
    </li>
  )
}
