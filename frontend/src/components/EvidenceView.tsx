import { useCallback, useEffect, useState } from 'react'
import { fetchEvidenceInspector, type EvidenceInspector } from '../lib/ops'
import { DetailRow, SectionCard, ViewEmpty, ViewError, ViewLoading, type ViewState } from './OpsShell'

/**
 * View 4 — Evidence inspector (§24.2, the strongest view): original passage,
 * English translation + run (model/revision), alignment spans, source
 * location/version, validation warnings, extracted claim with qualifiers and
 * review decisions. Every field from the spec's list is rendered as text.
 */
export default function EvidenceView({
  workspaceId,
  token,
}: {
  workspaceId: string
  token: string
}) {
  const [blockId, setBlockId] = useState('')
  const [state, setState] = useState<ViewState<EvidenceInspector> | null>(null)

  const load = useCallback(async (id: string) => {
    if (id.length === 0) {
      setState(null)
      return
    }
    setState({ kind: 'loading' })
    setState(await fetchEvidenceInspector(workspaceId, id, token))
  }, [workspaceId, token])

  // Re-fetch when the id or credentials change (but not on first mount with empty id).
  const [submittedId, setSubmittedId] = useState<string | null>(null)
  useEffect(() => {
    if (submittedId !== null) void load(submittedId)
  }, [submittedId, load])

  return (
    <div className="view">
      <form
        className="ops-config evidence-form"
        aria-label="Evidence inspector"
        onSubmit={(e) => {
          e.preventDefault()
          if (blockId.trim()) setSubmittedId(blockId.trim())
        }}
      >
        <label className="ops-field">
          <span>Block ID</span>
          <input
            type="text"
            value={blockId}
            onChange={(e) => setBlockId(e.target.value.trim())}
            placeholder="content block uuid"
            aria-label="Content block ID"
          />
        </label>
        <button type="submit" className="btn" disabled={blockId.trim().length === 0}>
          Inspect
        </button>
      </form>

      {state === null ? (
        <ViewEmpty label="Enter a content block ID to inspect its evidence record." />
      ) : state.kind === 'loading' ? (
        <ViewLoading />
      ) : state.kind !== 'ok' ? (
        <ViewError
          state={state}
          onRetry={() => void load(submittedId ?? '')}
          retryHint="Inspect again"
        />
      ) : (
        <EvidenceDetail data={state.data} />
      )}
    </div>
  )
}

function EvidenceDetail({ data }: { data: EvidenceInspector }) {
  const b = data.block
  const s = data.source
  return (
    <div className="evidence-detail">
      <SectionCard title="Original passage">
        <p className="original-text" lang={b.language ?? undefined}>
          {b.original_text}
        </p>
        <DetailRow
          label="Block"
          value={`${b.kind} · ordinal ${b.ordinal} · ${b.id}`}
        />
        <DetailRow label="Locator" value={JSON.stringify(b.locator)} />
      </SectionCard>

      <SectionCard title="Source">
        <DetailRow label="Document" value={s.title ?? 'unknown'} />
        <DetailRow label="Stable key" value={s.stable_key ?? '—'} />
        <DetailRow
          label="Version digest"
          value={s.version_raw_digest ? s.version_raw_digest.slice(0, 12) + '…' : '—'}
        />
        {s.source_published_at && (
          <DetailRow
            label="Published"
            value={new Date(s.source_published_at).toLocaleString()}
          />
        )}
        {s.source_modified_at && (
          <DetailRow
            label="Modified"
            value={new Date(s.source_modified_at).toLocaleString()}
          />
        )}
      </SectionCard>

      <SectionCard title="Translations">
        {data.translations.length === 0 ? (
          <ViewEmpty label="No translations for this block." />
        ) : (
          <div className="translation-list">
            {data.translations.map((t) => (
              <div key={t.translation_run_id} className="translation">
                <p className="translated-text">{t.english_text}</p>
                <DetailRow label="Status" value={t.status} />
                {t.run && (
                  <DetailRow
                    label="Run"
                    value={
                      [
                        t.run.provider,
                        t.run.model_revision,
                        t.run.prompt_version,
                        t.run.glossary_version,
                      ]
                        .filter((v) => v !== null && v !== '')
                        .join(' · ') || 'no run metadata'
                    }
                  />
                )}
              </div>
            ))}
          </div>
        )}
      </SectionCard>

      <SectionCard title="Alignment">
        {data.alignment.length === 0 ? (
          <ViewEmpty label="No alignment spans touch this block." />
        ) : (
          <ul className="alignment-list">
            {data.alignment.map((a, i) => (
              <li key={i}>
                <span className="align-ref">{JSON.stringify(a.original_ref)}</span>
                {' ↔ '}
                <span className="align-ref">{JSON.stringify(a.translated_ref)}</span>
              </li>
            ))}
          </ul>
        )}
      </SectionCard>

      <SectionCard title="Validation warnings">
        {data.validation_warnings.length === 0 ? (
          <ViewEmpty label="No warnings." />
        ) : (
          <ul className="warning-list">
            {data.validation_warnings.map((w, i) => (
              <li key={i}>
                <span className="warning-severity">
                  {w.severity}
                </span>{' '}
                {w.issue_type}
                {w.review_decision !== null && w.review_decision !== undefined && (
                  <span className="warning-decision">
                    {' '}· decision: {JSON.stringify(w.review_decision)}
                  </span>
                )}
              </li>
            ))}
          </ul>
        )}
      </SectionCard>

      <SectionCard title="Extracted claims">
        {data.extracted_claims.length === 0 ? (
          <ViewEmpty label="No claims extracted from this block." />
        ) : (
          <div className="extracted-list">
            {data.extracted_claims.map((c) => (
              <details className="extracted-claim" key={c.claim_id}>
                <summary>
                  {c.subject} {c.predicate}
                  {c.stance && <span className="extracted-stance"> · {c.stance}</span>}
                  {c.current_status && (
                    <span className="extracted-status"> · {c.current_status}</span>
                  )}
                </summary>
                <DetailRow label="Typed object" value={JSON.stringify(c.typed_object)} />
                <DetailRow label="Qualifiers" value={JSON.stringify(c.qualifiers)} />
                {c.applicability !== null && c.applicability !== undefined && (
                  <DetailRow label="Applicability" value={JSON.stringify(c.applicability)} />
                )}
                {c.span && (
                  <DetailRow
                    label="Evidence span"
                    value={`“${typeof c.span === 'string' ? c.span : String(c.span.text ?? '')}”`}
                  />
                )}
                {c.review_decisions.length > 0 && (
                  <>
                    <h4>Review decisions</h4>
                    <ol className="status-history">
                      {c.review_decisions.map((d, i) => (
                        <li key={i}>
                          <span className="status-event">{d.status}</span>
                          {d.reason && <span className="status-reason"> — {d.reason}</span>}
                          {d.created_at && (
                            <span className="status-time">
                              {new Date(d.created_at).toLocaleString()}
                            </span>
                          )}
                        </li>
                      ))}
                    </ol>
                  </>
                )}
              </details>
            ))}
          </div>
        )}
      </SectionCard>
    </div>
  )
}
