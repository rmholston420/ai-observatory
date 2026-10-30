import { vi } from 'vitest'

/**
 * Shared fixtures + fetch stubs for the ops-view tests (§24.1, Step 25).
 *
 * Every ops view drives a single `opsGet` call (or, for Evidence/Review, a
 * form-submit) and renders one of the ViewState kinds. These helpers make a
 * view's fetch lifecycle deterministic: stub the global `fetch` to answer a
 * route with a given payload/status, then assert on the rendered state.
 *
 * Keep payloads minimal-but-valid: the views validate through Zod (ops.ts),
 * so a payload missing a required field lands the view on `down` (schema
 * mismatch) instead of `ok`. Use the per-view payload factories below.
 */

export const UUID = '11111111-1111-4111-8111-111111111111'
export const UUID_B = '22222222-2222-4222-8222-222222222222'
export const ISO = '2026-01-01T00:00:00Z'

/** Stub fetch to always answer with an ok JSON payload. */
export function stubOk(payload: unknown) {
  return vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({ ok: true, status: 200, json: async () => payload })),
  )
}

/** Stub fetch to answer with a non-2xx status (401/403/404/422/500). */
export function stubStatus(status: number, detail?: unknown) {
  return vi.stubGlobal(
    'fetch',
    vi.fn(async () => ({
      ok: status >= 200 && status < 300,
      status,
      json: async () => (detail !== undefined ? { detail } : {}),
    })),
  )
}

/** Stub fetch to reject (network down / ECONNREFUSED). */
export function stubDown() {
  return vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('ECONNREFUSED')))
}

/**
 * Stub fetch with a route map: { urlSubstring: { payload?, status?, detail? } }.
 * The first substring that matches the requested URL wins; an unmatched URL
 * answers 404. Useful when one test issues several distinct routes (e.g. a
 * view's GET then a Review POST).
 */
export function stubRoutes(
  routes: Record<string, { payload?: unknown; status?: number; detail?: unknown }>,
) {
  return vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      for (const [sub, r] of Object.entries(routes)) {
        if (url.includes(sub)) {
          const status = r.status ?? 200
          return {
            ok: status >= 200 && status < 300,
            status,
            json: async () => (r.payload !== undefined ? r.payload : { detail: r.detail }),
          }
        }
      }
      return { ok: false, status: 404, json: async () => ({ detail: 'not found' }) }
    }),
  )
}
