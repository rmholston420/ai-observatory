import { z } from 'zod'

/**
 * Runtime-validated contracts for the backend health endpoints. The Zod
 * schema is the single source of truth; the TS types are derived from it so
 * the frontend can never drift from what the backend actually returns.
 */

export const HealthzSchema = z.object({
  status: z.literal('ok'),
  service: z.string(),
  version: z.string(),
  timestamp: z.string(),
})

export const CheckSchema = z.object({
  status: z.enum(['ok', 'error', 'skipped']),
  error_type: z.string().optional(),
  detail: z.string().optional(),
})

export const ReadyzSchema = z.object({
  status: z.enum(['ready', 'not_ready']),
  service: z.string(),
  version: z.string(),
  timestamp: z.string(),
  checks: z.object({
    settings: CheckSchema,
    database: CheckSchema,
  }),
})

export type Healthz = z.infer<typeof HealthzSchema>
export type Readyz = z.infer<typeof ReadyzSchema>
export type CheckStatus = z.infer<typeof CheckSchema>['status']

/** Endpoint path relative to the page origin (dev proxy / same-origin build). */
export const HEALTHZ_PATH = '/healthz'
export const READYZ_PATH = '/readyz'

/**
 * Fetch and validate an endpoint. Returns the parsed payload on 2xx, or a
 * `down` result on network failure / non-2xx / schema mismatch. This keeps the
 * UI honest: a misshapen backend never renders as "ready".
 */
export type FetchResult<T> =
  | { kind: 'ok'; data: T; httpStatus: number }
  | { kind: 'down'; reason: string }

async function fetchJson<T>(
  path: string,
  schema: z.ZodType<T>,
): Promise<FetchResult<T>> {
  let res: Response
  try {
    res = await fetch(path, { headers: { Accept: 'application/json' } })
  } catch (err) {
    return { kind: 'down', reason: 'network error: ' + String(err) }
  }
  if (!res.ok) {
    return { kind: 'down', reason: 'HTTP ' + res.status }
  }
  let body: unknown
  try {
    body = await res.json()
  } catch (err) {
    return { kind: 'down', reason: 'invalid JSON: ' + String(err) }
  }
  const parsed = schema.safeParse(body)
  if (!parsed.success) {
    return { kind: 'down', reason: 'schema mismatch' }
  }
  return { kind: 'ok', data: parsed.data, httpStatus: res.status }
}

export function fetchHealthz(): Promise<FetchResult<Healthz>> {
  return fetchJson<Healthz>(HEALTHZ_PATH, HealthzSchema)
}

export function fetchReadyz(): Promise<FetchResult<Readyz>> {
  return fetchJson<Readyz>(READYZ_PATH, ReadyzSchema)
}
