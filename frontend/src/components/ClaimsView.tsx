import { useCallback, useEffect, useState } from 'react'
import { fetchClaims, type Claim, type ClaimList } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

export default function ClaimsView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [state, setState] = useState<ViewState<ClaimList>>({ kind: 'loading' })
  const [selectedId, setSelectedId] = useState<string | null>(null)

  const load = useCallback(async () => {
    setState({ kind: 'loading' })
    setState(await fetchClaims(workspaceId, token))
  }, [workspaceId, token])

  useEffect(() => {
    void load()
  }, [load])

  if (state.kind === 'loading') return <ViewLoading />
  if (state.kind !== 'ok') return <ViewError state={state} onRetry={() => void load()} />
  const claims = state.data.claims
  const selected = claims.find((c) => c.id === selectedId) ?? claims[0] ?? null

  return (
    <div className="view two-pane">
      <nav className="pane-list" aria-label="Claims">
        <h2>Claims</h2>
        {claims.length === 0 ? (
          <ViewEmpty label="No claims in this workspace." />
        ) : (
          <ul>
            {claims.map((c) => (
              <li key={c.id}>
                <button
                  type="button"
                  className={selected && c.id === selected.id ? 'list-item active' : 'list-item'}
                  onClick={() => setSelectedId(c.id)}
                  aria-current={selected && c.id === selected.id ? 'true' : undefined}
                >
                  <span className="list-subject">
                    {c.assertions[0]?.subject ?? '(no assertions)'}{' '}
                    {c.assertions[0]?.predicate ?? ''}
                  </span>
                  <span className="list-status">
                    {c.current_status ?? 'no status'}
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </nav>

      <div className="pane-detail">
        {selected === null ? (
          <ViewEmpty label="Select a claim to inspect." />
        ) : (
          <ClaimDetail claim={selected} />
        )}
      </div>
    </div>
  )
}

function ClaimDetail({ claim }: { claim: Claim }) {
  return (
    <div className="claim-detail">
      <h2>
        Claim {claim.claim_family ? `· ${claim.claim_family}` : ''}
      </h2>
      <DetailRow
        label="Current status"
        value={claim.current_status ?? 'none'}
      />

      <SectionCard title="Assertions">
        {claim.assertions.length === 0 ? (
          <ViewEmpty label="No assertions." />
        ) : (
          <div className="assertion-list">
            {claim.assertions.map((a) => (
              <details className="assertion" key={a.id}>
                <summary>
                  {a.subject} {a.predicate}
                </summary>
                <DetailRow label="Typed object" value={JSON.stringify(a.typed_object)} />
                <DetailRow label="Qualifiers" value={JSON.stringify(a.qualifiers)} />
                {a.applicability !== null && a.applicability !== undefined && (
                  <DetailRow label="Applicability" value={JSON.stringify(a.applicability)} />
                )}
                <h4>Evidence</h4>
                {a.evidence.length === 0 ? (
                  <ViewEmpty label="No evidence linked." />
                ) : (
                  <ul className="evidence-list">
                    {a.evidence.map((ev, i) => (
                      <li key={i} className="evidence-item">
                        <span className="evidence-stance">
                          {ev.stance ?? 'unclassified'}
                        </span>
                        {ev.span && (
                          <span className="evidence-span">
                            “
                            {typeof ev.span === 'string'
                              ? ev.span
                              : String(ev.span.text ?? '')}
                            ”
                          </span>
                        )}
                        {ev.block_text && (
                          <span className="evidence-text">{ev.block_text}</span>
                        )}
                        {ev.block_id && (
                          <span className="evidence-block-id">
                            block {ev.block_id.slice(0, 8)}…
                          </span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                {a.assessments.length > 0 && (
                  <>
                    <h4>Assessments</h4>
                    <ul className="assessments">
                      {a.assessments.map((ass, i) => (
                        <li key={i}>
                          <span className="assess-dimension">{ass.dimension}</span>: {ass.result}
                          {ass.rationale && (
                            <span className="assess-rationale"> — {ass.rationale}</span>
                          )}
                        </li>
                      ))}
                    </ul>
                  </>
                )}
              </details>
            ))}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Status history (review decisions)">
        {claim.status_history.length === 0 ? (
          <ViewEmpty label="No status events yet." />
        ) : (
          <ol className="status-history">
            {claim.status_history.map((s, i) => (
              <li key={i}>
                <span className="status-event">{s.status}</span>
                {s.reason && <span className="status-reason"> — {s.reason}</span>}
                {s.created_at && (
                  <span className="status-time">{new Date(s.created_at).toLocaleString()}</span>
                )}
              </li>
            ))}
          </ol>
        )}
      </SectionCard>

      {claim.relationships.length > 0 && (
        <SectionCard title="Relationships">
          <ul className="relationships">
            {claim.relationships.map((r, i) => (
              <li key={i}>
                {r.relation} → claim {r.other_claim.slice(0, 8)}…
              </li>
            ))}
          </ul>
        </SectionCard>
      )}
    </div>
  )
}
