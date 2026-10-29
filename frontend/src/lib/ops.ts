import { z } from 'zod'

/**
 * Runtime-validated contracts for the operational read API (spec §24, Step 20
 * inc 2: overview, claims, evidence inspector, review queue). The Zod schema is
 * the single source of truth; the TS types are derived from it so the frontend
 * can never drift from what the backend actually returns.
 *
 * Like evidence.ts, auth denials (401/403 — the backend audits the deny) and
 * 404s are surfaced as distinct result kinds, never rendered as data.
 */

const uuid = z.string()
const iso = z.string().nullable()
const unknownish = z.unknown()

// --------------------------------------------------------------------- overview

export const OverviewFailureSchema = z.object({
  id: uuid,
  kind: z.string(),
  status: z.string(),
  last_error: z.string().nullable(),
  attempts: z.string(),
  created_at: iso,
})

export const OverviewSchema = z.object({
  counts: z.object({
    documents: z.number(),
    blocks: z.number(),
    claims: z.number(),
    entities: z.number(),
    topic_pages: z.number(),
    hypotheses: z.number(),
    experiment_proposals: z.number(),
  }),
  review_queue: z.object({
    claim_extraction_change_sets: z.number(),
    taxonomy_change_proposals: z.number(),
    entity_resolution_proposals: z.number(),
    contradiction_proposals: z.number(),
    translation_findings: z.number(),
  }),
  coverage: z.object({
    total: z.number(),
    by_status: z.record(z.string(), z.number()),
  }),
  failures: z.array(OverviewFailureSchema),
})

export type Overview = z.infer<typeof OverviewSchema>
export type OverviewFailure = z.infer<typeof OverviewFailureSchema>

// ----------------------------------------------------------------------- claims

export const ClaimEvidenceItemSchema = z.object({
  block_id: uuid.nullable(),
  span: z.string().nullable(),
  stance: z.string().nullable(),
  verification: z.string().nullable(),
  block_text: z.string().nullable(),
})

export const ClaimAssessmentSchema = z.object({
  dimension: z.string(),
  result: z.string(),
  rationale: z.string().nullable(),
  assessor: z.string().nullable(),
})

export const ClaimAssertionSchema = z.object({
  id: uuid,
  subject: z.string(),
  predicate: z.string(),
  typed_object: unknownish,
  qualifiers: unknownish,
  applicability: unknownish,
  assessments: z.array(ClaimAssessmentSchema),
  evidence: z.array(ClaimEvidenceItemSchema),
})

export const ClaimStatusEventSchema = z.object({
  status: z.string(),
  reason: z.string().nullable(),
  actor: uuid.nullable(),
  created_at: iso,
})

export const ClaimRelationshipSchema = z.object({
  other_claim: uuid,
  relation: z.string(),
})

export const ClaimSchema = z.object({
  id: uuid,
  claim_family: z.string().nullable(),
  current_status: z.string().nullable(),
  status_history: z.array(ClaimStatusEventSchema),
  assertions: z.array(ClaimAssertionSchema),
  relationships: z.array(ClaimRelationshipSchema),
  created_at: iso,
})

export type Claim = z.infer<typeof ClaimSchema>
export type ClaimAssertion = z.infer<typeof ClaimAssertionSchema>
export type ClaimEvidenceItem = z.infer<typeof ClaimEvidenceItemSchema>

export const ClaimListSchema = z.object({
  claims: z.array(ClaimSchema),
})

export type ClaimList = z.infer<typeof ClaimListSchema>

// ---------------------------------------------------------- evidence inspector

export const EvidenceBlockSchema = z.object({
  id: uuid,
  kind: z.string(),
  original_text: z.string(),
  language: z.string().nullable(),
  locator: unknownish,
  ordinal: z.number(),
})

export const EvidenceSourceSchema = z.object({
  document_id: uuid.nullable(),
  title: z.string().nullable(),
  stable_key: z.string().nullable(),
  version_raw_digest: z.string().nullable(),
  source_published_at: iso,
  source_modified_at: iso,
})

export const EvidenceTranslationSchema = z.object({
  translation_run_id: uuid,
  english_text: z.string(),
  status: z.string(),
  run: z
    .object({
      provider: z.string().nullable(),
      model_revision: z.string().nullable(),
      prompt_version: z.string().nullable(),
      glossary_version: z.string().nullable(),
      status: z.string().nullable(),
    })
    .nullable(),
})

export const EvidenceAlignmentSchema = z.object({
  original_ref: unknownish,
  translated_ref: unknownish,
  run_id: uuid,
})

export const EvidenceWarningSchema = z.object({
  severity: z.string(),
  issue_type: z.string(),
  affected_spans: unknownish,
  review_decision: unknownish,
  run_id: uuid,
})

export const ExtractedClaimSchema = z.object({
  claim_id: uuid,
  claim_family: z.string().nullable(),
  subject: z.string(),
  predicate: z.string(),
  typed_object: unknownish,
  qualifiers: unknownish,
  applicability: unknownish,
  stance: z.string().nullable(),
  span: z.string().nullable(),
  current_status: z.string().nullable(),
  review_decisions: z.array(ClaimStatusEventSchema),
})

export const EvidenceInspectorSchema = z.object({
  block: EvidenceBlockSchema,
  source: EvidenceSourceSchema,
  translations: z.array(EvidenceTranslationSchema),
  alignment: z.array(EvidenceAlignmentSchema),
  validation_warnings: z.array(EvidenceWarningSchema),
  extracted_claims: z.array(ExtractedClaimSchema),
})

export type EvidenceInspector = z.infer<typeof EvidenceInspectorSchema>
export type ExtractedClaim = z.infer<typeof ExtractedClaimSchema>

// ---------------------------------------------------------------- review queue

export const ReviewChangeSetSchema = z.object({
  id: uuid,
  kind: z.literal('claim_extraction'),
  approval_state: z.string(),
  proposed_changes: unknownish,
  validation: unknownish,
  created_by: uuid.nullable(),
  created_at: iso,
})

export const ReviewTaxonomySchema = z.object({
  id: uuid,
  kind: z.literal('taxonomy_change'),
  change_kind: z.string(),
  payload: unknownish,
  impact_analysis: unknownish,
  decision: z.null(),
  created_at: iso,
})

export const ReviewResolutionSchema = z.object({
  id: uuid,
  kind: z.literal('entity_resolution'),
  candidate_ids: z.array(uuid),
  evidence: unknownish,
  decision: z.null(),
  created_at: iso,
})

export const ReviewContradictionSchema = z.object({
  id: uuid,
  kind: z.literal('contradiction'),
  subject: z.string(),
  predicate: z.string(),
  assertion_a: uuid,
  assertion_b: uuid,
  classification: z.string(),
  resolution_status: z.string(),
  resolution_rationale: z.string().nullable(),
  created_at: iso,
})

export const ReviewQueueSchema = z.object({
  claim_extraction: z.array(ReviewChangeSetSchema),
  taxonomy_change: z.array(ReviewTaxonomySchema),
  entity_resolution: z.array(ReviewResolutionSchema),
  contradiction: z.array(ReviewContradictionSchema),
})

export type ReviewQueue = z.infer<typeof ReviewQueueSchema>
export type ReviewChangeSet = z.infer<typeof ReviewChangeSetSchema>

export const ReviewDecisionSchema = z.object({
  id: uuid,
  approval_state: z.string(),
  actor: uuid,
})

export type ReviewDecision = z.infer<typeof ReviewDecisionSchema>

// -------------------------------------------------------------------- fetching

export type OpsResult<T> =
  | { kind: 'ok'; data: T }
  | { kind: 'auth_denied'; status: number; detail: string }
  | { kind: 'not_found'; detail: string }
  | { kind: 'rejected'; status: number; detail: string }
  | { kind: 'down'; reason: string }

function opsPath(workspaceId: string, suffix: string): string {
  return `/api/workspaces/${workspaceId}/ops${suffix}`
}

async function opsGet<T>(
  workspaceId: string,
  suffix: string,
  schema: z.ZodType<T>,
  token: string,
): Promise<OpsResult<T>> {
  let res: Response
  try {
    res = await fetch(opsPath(workspaceId, suffix), {
      headers: { Accept: 'application/json', Authorization: 'Bearer ' + token },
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
    return { kind: 'not_found', detail: 'workspace not found' }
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
  const parsed = schema.safeParse(body)
  if (!parsed.success) {
    return { kind: 'down', reason: 'schema mismatch' }
  }
  return { kind: 'ok', data: parsed.data }
}

export function fetchOverview(workspaceId: string, token: string): Promise<OpsResult<Overview>> {
  return opsGet(workspaceId, '/overview', OverviewSchema, token)
}

export function fetchClaims(workspaceId: string, token: string): Promise<OpsResult<ClaimList>> {
  return opsGet(workspaceId, '/claims', ClaimListSchema, token)
}

export function fetchEvidenceInspector(
  workspaceId: string,
  blockId: string,
  token: string,
): Promise<OpsResult<EvidenceInspector>> {
  return opsGet(workspaceId, `/evidence/${blockId}`, EvidenceInspectorSchema, token)
}

export function fetchReviewQueue(
  workspaceId: string,
  token: string,
): Promise<OpsResult<ReviewQueue>> {
  return opsGet(workspaceId, '/review-queue', ReviewQueueSchema, token)
}

/**
 * Decide a claim-extraction change set (§24.3): the authorized principal is
 * recorded server-side. 422 (invalid decision / double decision) surfaces as
 * `rejected` so the UI can show the reason without retrying.
 */
export async function decideChangeSet(
  workspaceId: string,
  changeSetId: string,
  decision: 'accepted' | 'rejected',
  rationale: string | null,
  token: string,
): Promise<OpsResult<ReviewDecision>> {
  let res: Response
  try {
    res = await fetch(opsPath(workspaceId, `/review-queue/claims/${changeSetId}/decision`), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        Accept: 'application/json',
        Authorization: 'Bearer ' + token,
      },
      body: JSON.stringify({ decision, ...(rationale ? { rationale } : {}) }),
    })
  } catch (err) {
    return { kind: 'down', reason: 'network error: ' + String(err) }
  }
  if (res.status === 401 || res.status === 403) {
    let detail = 'claims:mutate required'
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (body.detail !== undefined) detail = String(body.detail)
    } catch {
      // non-JSON denial body
    }
    return { kind: 'auth_denied', status: res.status, detail }
  }
  if (!res.ok) {
    let detail = 'HTTP ' + res.status
    try {
      const body = (await res.json()) as { detail?: unknown }
      if (body.detail !== undefined) detail = String(body.detail)
    } catch {
      // non-JSON error body
    }
    return { kind: 'rejected', status: res.status, detail }
  }
  let body: unknown
  try {
    body = await res.json()
  } catch {
    return { kind: 'down', reason: 'invalid JSON' }
  }
  const parsed = ReviewDecisionSchema.safeParse(body)
  if (!parsed.success) {
    return { kind: 'down', reason: 'schema mismatch' }
  }
  return { kind: 'ok', data: parsed.data }
}
