import { useCallback, useEffect, useState } from 'react'
import {
  decideChangeSet,
  fetchReviewQueue,
  type ReviewQueue,
  type ReviewChangeSet,
} from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

type DecisionFeedback = { id: string; ok: boolean; message: string }

/**
 * View 8 — Review queue (§24.3): every pending proposal family. Claim
 * extraction change sets carry the full §24.3 field list (proposed change,
 * supporting evidence, validation) plus approve/reject; the authorized
 * principal is recorded server-side (shown in the feedback line). The other
 * three families are read-only here (their decision endpoints arrive with
 * their own write scope work).
 */
export default function ReviewView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<ReviewQueue>>({ kind: 'loading' })
  const [feedback, setFeedback] = useState<DecisionFeedback | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchReviewQueue(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  const decide = useCallback(
    async (id: string, decision: 'accepted' | 'rejected', rationale: string) => {
      setBusy(true)
      setFeedback(null)
      const res = await decideChangeSet(workspaceId, id, decision, rationale || null, token)
      setBusy(false)
      if (res.kind === 'ok') {
        setFeedback({
          id,
          ok: true,
          message: `Decided (${res.data.approval_state}) by ${res.data.actor.slice(0, 8)}…`,
        })
        void load()
      } else if (res.kind === 'auth_denied') {
        setFeedback({ id, ok: false, message: `Access denied: ${res.detail}` })
      } else if (res.kind === 'rejected') {
        setFeedback({ id, ok: false, message: `Rejected: ${res.detail}` })
      } else if (res.kind === 'not_found') {
        setFeedback({ id, ok: false, message: `Not found: ${res.detail}` })
      } else {
        setFeedback({ id, ok: false, message: `Error: ${res.reason}` })
      }
    },
    [workspaceId, token, load],
  )

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const data = state.data

  return (
    <div className="view">
      <ReviewSection
        title="Claim extraction change sets"
        count={data.claim_extraction.length}
        empty="No pending claim extraction proposals."
      >
        {data.claim_extraction.map((cs) => (
          <ChangeSetCard
            key={cs.id}
            cs={cs}
            busy={busy}
            feedback={feedback?.id === cs.id ? feedback : null}
            onDecide={(decision, rationale) => void decide(cs.id, decision, rationale)}
          />
        ))}
      </ReviewSection>

      <ReviewSection
        title="Taxonomy change proposals"
        count={data.taxonomy_change.length}
        empty="No pending taxonomy proposals."
      >
        {data.taxonomy_change.map((t) => (
          <details className="proposal" key={t.id}>
            <summary>
              {t.change_kind} · {t.id.slice(0, 8)}…
            </summary>
            <DetailRow label="Payload" value={JSON.stringify(t.payload)} />
            <DetailRow label="Impact analysis" value={JSON.stringify(t.impact_analysis)} />
          </details>
        ))}
      </ReviewSection>

      <ReviewSection
        title="Entity resolution proposals"
        count={data.entity_resolution.length}
        empty="No pending entity resolution proposals."
      >
        {data.entity_resolution.map((r) => (
          <details className="proposal" key={r.id}>
            <summary>
              candidates {r.candidate_ids.map((c) => c.slice(0, 8)).join(', ')}
            </summary>
            <DetailRow label="Evidence" value={JSON.stringify(r.evidence)} />
          </details>
        ))}
      </ReviewSection>

      <ReviewSection
        title="Contradiction proposals"
        count={data.contradiction.length}
        empty="No open contradictions."
      >
        {data.contradiction.map((c) => (
          <details className="proposal" key={c.id}>
            <summary>
              {c.subject} {c.predicate} · {c.classification}
            </summary>
            <DetailRow label="Assertion A" value={c.assertion_a} />
            <DetailRow label="Assertion B" value={c.assertion_b} />
            {c.resolution_rationale && (
              <DetailRow label="Rationale" value={c.resolution_rationale} />
            )}
          </details>
        ))}
      </ReviewSection>
    </div>
  )
}

function ReviewSection({
  title,
  count,
  empty,
  children,
}: {
  title: string
  count: number
  empty: string
  children: React.ReactNode
}) {
  return (
    <SectionCard title={`${title} (${count})`}>
      {count === 0 ? <ViewEmpty label={empty} /> : <div className="proposal-list">{children}</div>}
    </SectionCard>
  )
}

function ChangeSetCard({
  cs,
  busy,
  feedback,
  onDecide,
}: {
  cs: ReviewChangeSet
  busy: boolean
  feedback: DecisionFeedback | null
  onDecide: (decision: 'accepted' | 'rejected', rationale: string) => void
}) {
  const [rationale, setRationale] = useState('')
  return (
    <details className="proposal" open>
      <summary>
        {cs.id.slice(0, 8)}… · {cs.approval_state}
      </summary>
      <div className="proposal-body">
        <h4>Proposed changes</h4>
        <pre className="json-block">{JSON.stringify(cs.proposed_changes, null, 2)}</pre>
        <h4>Validation</h4>
        <pre className="json-block">{JSON.stringify(cs.validation, null, 2)}</pre>
        {cs.created_by && <DetailRow label="Proposed by" value={cs.created_by.slice(0, 8) + '…'} />}
        <label className="ops-field">
          <span>Rationale (optional)</span>
          <input
            type="text"
            value={rationale}
            onChange={(e) => setRationale(e.target.value.trim())}
            aria-label="Decision rationale"
          />
        </label>
        <div className="decision-actions">
          <button
            type="button"
            className="btn btn-accept"
            disabled={busy}
            onClick={() => onDecide('accepted', rationale)}
          >
            Accept
          </button>
          <button
            type="button"
            className="btn btn-reject"
            disabled={busy}
            onClick={() => onDecide('rejected', rationale)}
          >
            Reject
          </button>
        </div>
        {feedback && (
          <p
            className={feedback.ok ? 'feedback ok' : 'feedback error'}
            role="status"
            aria-live="polite"
          >
            {feedback.message}
          </p>
        )}
      </div>
    </details>
  )
}
