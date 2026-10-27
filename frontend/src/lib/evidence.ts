import { z } from 'zod'

/**
 * Runtime-validated contract for the evidence search endpoint (spec Step 06,
 * task 3/5: original evidence disclosed through the API). The Zod schema is
 * the single source of truth; the TS types are derived from it so the frontend
 * can never drift from what the backend actually returns.
 *
 * The API returns VERBATIM original evidence — this module performs no data
 * transformation (no summarization, no rewriting) beyond schema validation.
 */

export const SearchHitSchema = z.object({
  block_id: z.string(),
  kind: z.string(),
  text: z.string(),
  locator: z.record(z.string(), z.unknown()),
  score: z.number(),
})

export const SearchResponseSchema = z.object({
  query: z.string(),
  results: z.array(SearchHitSchema),
})

export type SearchHit = z.infer<typeof SearchHitSchema>
export type SearchResponse = z.infer<typeof SearchResponseSchema>

/**
 * The same honest result shape as health.ts: a misshapen backend (or an auth
 * denial) never renders as evidence. 401/403 get their own, explicit reason so
 * the UI can say "no permission" instead of "down".
 */
export type SearchResult =
  | { kind: 'ok'; data: SearchResponse }
  | { kind: 'auth_denied'; status: number; detail: string }
  | { kind: 'not_found'; detail: string }
  | { kind: 'down'; reason: string }

function searchPath(workspaceId: string, documentId: string, query: string, limit: number): string {
  return `/api/workspaces/${workspaceId}/documents/${documentId}/search?` +
    new URLSearchParams({ q: query, limit: String(limit) }).toString()
}

/**
 * Call the evidence search endpoint with a bearer token. Verbatim blocks come
 * back untouched; authorization errors are surfaced distinctly (the backend
 * audits the deny — the UI must not pretend it never happened).
 */
export async function fetchSearchEvidence(
  workspaceId: string,
  documentId: string,
  query: string,
  token: string,
  limit = 20,
): Promise<SearchResult> {
  let res: Response
  try {
    res = await fetch(searchPath(workspaceId, documentId, query, limit), {
      headers: {
        Accept: 'application/json',
        Authorization: 'Bearer ' + token,
      },
    })
  } catch (err) {
    return { kind: 'down', reason: 'network error: ' + String(err) }
  }
  if (res.status === 401 || res.status === 403) {
    let detail = 'access denied'
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (body.detail !== undefined) detail = String(body.detail)
    } catch {
      // non-JSON denial body; keep the generic reason
    }
    return { kind: 'auth_denied', status: res.status, detail }
  }
  if (res.status === 404) {
    return { kind: 'not_found', detail: 'workspace or document not found' }
  }
  if (!res.ok) {
    return { kind: 'down', reason: 'HTTP ' + res.status }
  }
  let body: unknown
  try {
    body = await res.json()
  } catch {
    return { kind: 'down', reason: 'invalid JSON' }
  }
  const parsed = SearchResponseSchema.safeParse(body)
  if (!parsed.success) {
    return { kind: 'down', reason: 'schema mismatch' }
  }
  return { kind: 'ok', data: parsed.data }
}
