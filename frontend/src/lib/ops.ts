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
  // JSONB span: a plain string OR a locator object ({text, start, end}) —
  // the claim ledger stores whichever the extractor produced.
  span: z.union([z.string(), z.record(z.string(), z.unknown())]).nullable(),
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
  // JSONB span: plain string OR locator object ({text, start, end}).
  span: z.union([z.string(), z.record(z.string(), z.unknown())]).nullable(),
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

// ------------------------------------------------------------------- sources

export const SourcePolicySchema = z.object({
  collection_allowed: z.boolean(),
  retention_allowed: z.boolean(),
  export_allowed: z.boolean(),
  rate_policy: z.unknown(),
  review_notes: z.string().nullable(),
})

export const SourceSchema = z.object({
  id: uuid,
  connector_type: z.string(),
  endpoint: z.string().nullable(),
  publisher: z.string().nullable(),
  enabled: z.boolean(),
  schedule: z.string().nullable(),
  document_count: z.number(),
  cursor: z.unknown(),
  last_success_at: iso,
  coverage_status: z.string(),
  policy: SourcePolicySchema.nullable(),
})

export type Source = z.infer<typeof SourceSchema>

export const SourceListSchema = z.object({ sources: z.array(SourceSchema) })
export type SourceList = z.infer<typeof SourceListSchema>

// ----------------------------------------------------------------- documents

export const ParseRunSchema = z.object({
  id: uuid,
  parser: z.string(),
  status: z.string(),
  error: z.string().nullable(),
  block_count: z.number(),
  started_at: iso,
  finished_at: iso,
})

export const DocumentVersionSchema = z.object({
  id: uuid,
  raw_digest: z.string(),
  // null until a normalization run completes for this version.
  normalized_digest: z.string().nullable(),
  source_published_at: iso,
  source_modified_at: iso,
  rights_policy: z.unknown(),
  parse_runs: z.array(ParseRunSchema),
})

export const DocumentSchema = z.object({
  id: uuid,
  stable_key: z.string(),
  title: z.string().nullable(),
  source_id: uuid,
  canonical_identifiers: z.unknown(),
  versions: z.array(DocumentVersionSchema),
  created_at: iso,
})

export type Document = z.infer<typeof DocumentSchema>

export const DocumentListSchema = z.object({ documents: z.array(DocumentSchema) })
export type DocumentList = z.infer<typeof DocumentListSchema>

// ------------------------------------------------------------------ entities

export const EntityNameSchema = z.object({
  name: z.string(),
  preferred: z.boolean(),
  language: z.string().nullable(),
  script: z.string().nullable(),
  observed_source: z.string().nullable(),
})

export const EntityRelationshipSchema = z.object({
  direction: z.enum(['out', 'in']),
  other_entity: uuid,
  edge_type: z.string(),
  applicability: z.unknown(),
  valid_from: iso,
  valid_to: iso,
})

export const EntitySchema = z.object({
  id: uuid,
  entity_type: z.string(),
  names: z.array(EntityNameSchema),
  relationships: z.array(EntityRelationshipSchema),
  created_at: iso,
})

export type Entity = z.infer<typeof EntitySchema>

export const EntityListSchema = z.object({ entities: z.array(EntitySchema) })
export type EntityList = z.infer<typeof EntityListSchema>

// ------------------------------------------------------------ encyclopedia

export const TopicPageVersionInfoSchema = z.object({
  id: uuid,
  revision: z.number(),
  supporting_claims: z.record(z.string(), z.unknown()),
  freshness: z.string().nullable(),
  created_at: iso,
})

export const TopicPageNoteSchema = z.object({
  id: uuid,
  note: z.string(),
  created_at: iso,
  updated_at: iso,
})

export const TopicPageSchema = z.object({
  id: uuid,
  title: z.string(),
  versions: z.array(TopicPageVersionInfoSchema),
  notes: z.array(TopicPageNoteSchema),
  created_at: iso,
})

export type TopicPage = z.infer<typeof TopicPageSchema>

export const EncyclopediaSchema = z.object({ pages: z.array(TopicPageSchema) })
export type Encyclopedia = z.infer<typeof EncyclopediaSchema>

// ----------------------------------------------------------------- research

export const ResearchQuestionSchema = z.object({
  id: uuid,
  question: z.string(),
  motivation: z.string().nullable(),
  status: z.string(),
  created_at: iso,
})

export const ResearchHypothesisSchema = z.object({
  id: uuid,
  title: z.string(),
  observation: z.string(),
  falsification_test: z.string(),
  status: z.string(),
  novelty_label: z.string(),
  closest_known_prior_art: z.string().nullable(),
  proposer: z.unknown(),
  created_at: iso,
})

export type ResearchQuestion = z.infer<typeof ResearchQuestionSchema>
export type ResearchHypothesis = z.infer<typeof ResearchHypothesisSchema>

export const ResearchSchema = z.object({
  questions: z.array(ResearchQuestionSchema),
  hypotheses: z.array(ResearchHypothesisSchema),
})
export type Research = z.infer<typeof ResearchSchema>

// ------------------------------------------------------------ experiments

export const ExperimentProposalSchema = z.object({
  id: uuid,
  title: z.string(),
  baseline: z.unknown(),
  intervention: z.unknown(),
  workload: z.unknown(),
  metrics: z.unknown(),
  decision_rule: z.unknown(),
  status: z.string(),
  approval_reference: z.unknown(),
  code_revision: z.string().nullable(),
  created_at: iso,
})

export const ExperimentRunSchema = z.object({
  id: uuid,
  proposal_id: uuid,
  outcome: z.unknown(),
  metrics_results: z.unknown(),
  wall_clock_s: z.number().nullable(),
  notes: z.string().nullable(),
  imported_at: iso,
})

export type ExperimentProposal = z.infer<typeof ExperimentProposalSchema>
export type ExperimentRun = z.infer<typeof ExperimentRunSchema>

export const ExperimentsSchema = z.object({
  proposals: z.array(ExperimentProposalSchema),
  runs: z.array(ExperimentRunSchema),
})
export type Experiments = z.infer<typeof ExperimentsSchema>

// ------------------------------------------------------------ agent context

export const ContextPacketSchema = z.object({
  id: uuid,
  request: z.unknown(),
  token_accounting: z.unknown(),
  warnings: z.unknown(),
  contradiction_count: z.number(),
  evidence_count: z.number(),
  created_at: iso,
})

export type ContextPacket = z.infer<typeof ContextPacketSchema>

export const AgentContextSchema = z.object({ packets: z.array(ContextPacketSchema) })
export type AgentContext = z.infer<typeof AgentContextSchema>

// ---------------------------------------------------------------- operations

export const JobAttemptSchema = z.object({
  attempt: z.number(),
  outcome: z.string(),
  error: z.string().nullable(),
  started_at: iso,
  finished_at: iso,
})

export const JobSchema = z.object({
  id: uuid,
  kind: z.string(),
  status: z.string(),
  attempts: z.string(),
  last_error: z.string().nullable(),
  lease_owner: uuid.nullable(),
  finished_at: iso,
  created_at: iso,
  attempts_detail: z.array(JobAttemptSchema),
})

export const ScheduleSchema = z.object({
  id: uuid,
  name: z.string(),
  cron: z.string(),
  job_kind: z.string(),
  enabled: z.boolean(),
  next_run_at: iso,
  last_run_at: iso,
})

export const ModelCallSchema = z.object({
  id: uuid,
  prompt_version: z.string().nullable(),
  tokens_in: z.number(),
  tokens_out: z.number(),
  latency_ms: z.number().nullable(),
  error: z.string().nullable(),
  created_at: iso,
})

export type Job = z.infer<typeof JobSchema>
export type Schedule = z.infer<typeof ScheduleSchema>
export type ModelCall = z.infer<typeof ModelCallSchema>

export const OperationsSchema = z.object({
  jobs: z.array(JobSchema),
  schedules: z.array(ScheduleSchema),
  model_calls: z.array(ModelCallSchema),
})
export type Operations = z.infer<typeof OperationsSchema>

// ------------------------------------------------------------------ settings

export const ModelProfileSchema = z.object({
  id: uuid,
  kind: z.string(),
  name: z.string(),
  base_url: z.string(),
  model: z.string(),
  dimensions: z.number().nullable(),
  active: z.boolean(),
})

export type ModelProfile = z.infer<typeof ModelProfileSchema>

export const SettingsSchema = z.object({ model_profiles: z.array(ModelProfileSchema) })
export type Settings = z.infer<typeof SettingsSchema>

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

export function fetchSources(workspaceId: string, token: string): Promise<OpsResult<SourceList>> {
  return opsGet(workspaceId, '/sources', SourceListSchema, token)
}

export function fetchDocuments(
  workspaceId: string,
  token: string,
  limit = 100,
): Promise<OpsResult<DocumentList>> {
  return opsGet(workspaceId, `/documents?limit=${limit}`, DocumentListSchema, token)
}

export function fetchEntities(
  workspaceId: string,
  token: string,
  limit = 100,
): Promise<OpsResult<EntityList>> {
  return opsGet(workspaceId, `/entities?limit=${limit}`, EntityListSchema, token)
}

export function fetchEncyclopedia(
  workspaceId: string,
  token: string,
): Promise<OpsResult<Encyclopedia>> {
  return opsGet(workspaceId, '/encyclopedia', EncyclopediaSchema, token)
}

export function fetchResearch(workspaceId: string, token: string): Promise<OpsResult<Research>> {
  return opsGet(workspaceId, '/research', ResearchSchema, token)
}

export function fetchExperiments(
  workspaceId: string,
  token: string,
): Promise<OpsResult<Experiments>> {
  return opsGet(workspaceId, '/experiments', ExperimentsSchema, token)
}

export function fetchAgentContext(
  workspaceId: string,
  token: string,
  limit = 50,
): Promise<OpsResult<AgentContext>> {
  return opsGet(workspaceId, `/agent-context?limit=${limit}`, AgentContextSchema, token)
}

export function fetchOperations(
  workspaceId: string,
  token: string,
  limit = 100,
): Promise<OpsResult<Operations>> {
  return opsGet(workspaceId, `/operations?limit=${limit}`, OperationsSchema, token)
}

export function fetchSettings(workspaceId: string, token: string): Promise<OpsResult<Settings>> {
  return opsGet(workspaceId, '/settings', SettingsSchema, token)
}
