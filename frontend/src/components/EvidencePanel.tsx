import { useState, type FormEvent } from 'react'
import { fetchSearchEvidence, type SearchResult } from '../lib/evidence'

/**
 * Step 06 evidence view (spec task 3/5): search one document and show the
 * VERBATIM original blocks — text is rendered untouched, with its locator
 * (where in the source it came from) and rank score. No summarization here;
 * the backend is the source of truth and auth denials are shown as denials.
 */
export function EvidencePanel() {
  const [workspaceId, setWorkspaceId] = useState('')
  const [documentId, setDocumentId] = useState('')
  const [query, setQuery] = useState('')
  const [token, setToken] = useState('')
  const [searching, setSearching] = useState(false)
  const [result, setResult] = useState<SearchResult | null>(null)

  const onSearch = async (e: FormEvent) => {
    e.preventDefault()
    if (!workspaceId.trim() || !documentId.trim() || !query.trim()) return
    setSearching(true)
    setResult(null)
    const res = await fetchSearchEvidence(
      workspaceId.trim(),
      documentId.trim(),
      query.trim(),
      token.trim(),
    )
    setResult(res)
    setSearching(false)
  }

  return (
    <section className="evidence-panel">
      <h2>Evidence</h2>
      <p className="panel-sub">
        Search a document and inspect the original text, verbatim.
      </p>
      <form className="evidence-form" onSubmit={(e) => void onSearch(e)}>
        <input
          aria-label="workspace id"
          placeholder="workspace id"
          value={workspaceId}
          onChange={(e) => setWorkspaceId(e.target.value)}
        />
        <input
          aria-label="document id"
          placeholder="document id"
          value={documentId}
          onChange={(e) => setDocumentId(e.target.value)}
        />
        <input
          aria-label="query"
          placeholder="search query"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <input
          aria-label="bearer token"
          type="password"
          placeholder="bearer token (optional)"
          value={token}
          onChange={(e) => setToken(e.target.value)}
        />
        <button type="submit" disabled={searching}>
          {searching ? 'Searching…' : 'Search'}
        </button>
      </form>

      {result !== null && (
        <div className="evidence-result">
          {result.kind === 'ok' && (
            <>
              <p className="evidence-summary">
                {result.data.results.length} hit{result.data.results.length === 1 ? '' : 's'}
                {' '}for “{result.data.query}”
              </p>
              {result.data.results.length === 0 && (
                <p className="evidence-empty">No matching blocks.</p>
              )}
              <ul className="evidence-hits">
                {result.data.results.map((hit) => (
                  <li key={hit.block_id} className="evidence-hit">
                    <div className="hit-meta">
                      <span className="hit-kind">{hit.kind}</span>
                      <span className="hit-score">score {hit.score}</span>
                      <span className="hit-locator">
                        {hit.locator.line_start !== undefined
                          ? `lines ${hit.locator.line_start}–${hit.locator.line_end}`
                          : hit.locator.heading_path !== undefined &&
                              Array.isArray(hit.locator.heading_path) &&
                              (hit.locator.heading_path as string[]).length > 0
                            ? (hit.locator.heading_path as string[]).join(' › ')
                            : 'locator unknown'}
                      </span>
                    </div>
                    <pre className="hit-text">{hit.text}</pre>
                  </li>
                ))}
              </ul>
            </>
          )}
          {result.kind === 'auth_denied' && (
            <p className="down-reason">
              access denied ({result.status}): {result.detail}
            </p>
          )}
          {result.kind === 'not_found' && (
            <p className="down-reason">{result.detail}</p>
          )}
          {result.kind === 'down' && (
            <p className="down-reason">request failed: {result.reason}</p>
          )}
        </div>
      )}
    </section>
  )
}

export default EvidencePanel
