"""Claim ledger (spec §15): claims, assertions, evidence, assessments.

The ledger is deterministic and LLM-free at this layer: assertions
(§15.1), source-span-validated evidence, eight independent assessment
dimensions (§15.4), status EVENTS not overwrites (§15.5), the 5-relation
vocabulary, version schemes (§15.3), benchmark observations with explicit
conditions (§15.2), and the contradiction workflow (§15.6). Flush, no
commit.
"""

from ai_observatory.claims.benchmarks import (
    BENCHMARK_FIELDS,
    completeness_report,
    count_observations,
    record_benchmark,
)
from ai_observatory.claims.contradiction import (
    CONTRADICTION_CLASSIFICATIONS,
    CONTRADICTION_RESOLUTIONS,
    decide_contradiction,
    scan_contradictions,
)
from ai_observatory.claims.correction import (
    CORRECTION_RELATION,
    CorrectionError,
    apply_correction,
    correction_links,
    invalidate_dependents,
    record_correction,
)
from ai_observatory.claims.extractor import (
    ExtractedClaim,
    ExtractionBlock,
    ExtractionResult,
    LocalLLMExtractor,
    StubExtractor,
    build_extraction_prompt,
    decide_change_set,
    parse_claims_payload,
    store_extraction,
    strip_json_fence,
)
from ai_observatory.claims.ledger import (
    ASSESSMENT_DIMENSIONS,
    CLAIM_RELATIONS,
    CLAIM_STATUSES,
    EVIDENCE_STANCES,
    add_assertion,
    add_assessment,
    add_relationship,
    create_claim,
    current_status,
    latest_assessments,
    record_evidence,
    record_status,
)
from ai_observatory.claims.publication import (
    PublicationError,
    allocate_revision,
    claim_snapshot,
    next_revision,
    publish,
    snapshot_descriptor,
    snapshot_query,
)
from ai_observatory.claims.revocation import (
    REVOCATION_SCOPES,
    RevocationError,
    active_revocations,
    document_tombstones,
    evidence_is_reachable,
    revoke,
    snapshot_with_tombstones,
)
from ai_observatory.claims.versions import (
    COMPARABLE_SCHEMES,
    SCHEMES,
    Version,
    comparable,
    compare,
    detect_scheme,
    parse_version,
    satisfies,
)

__all__ = [
    "ASSESSMENT_DIMENSIONS",
    "BENCHMARK_FIELDS",
    "CLAIM_RELATIONS",
    "CLAIM_STATUSES",
    "COMPARABLE_SCHEMES",
    "CONTRADICTION_CLASSIFICATIONS",
    "CONTRADICTION_RESOLUTIONS",
    "CORRECTION_RELATION",
    "CorrectionError",
    "EVIDENCE_STANCES",
    "ExtractedClaim",
    "ExtractionBlock",
    "ExtractionResult",
    "LocalLLMExtractor",
    "PublicationError",
    "REVOCATION_SCOPES",
    "RevocationError",
    "SCHEMES",
    "StubExtractor",
    "Version",
    "add_assessment",
    "add_assertion",
    "add_relationship",
    "active_revocations",
    "allocate_revision",
    "apply_correction",
    "build_extraction_prompt",
    "claim_snapshot",
    "compare",
    "comparable",
    "completeness_report",
    "correction_links",
    "count_observations",
    "create_claim",
    "current_status",
    "decide_change_set",
    "decide_contradiction",
    "detect_scheme",
    "document_tombstones",
    "evidence_is_reachable",
    "invalidate_dependents",
    "latest_assessments",
    "next_revision",
    "parse_claims_payload",
    "parse_version",
    "publish",
    "record_correction",
    "record_benchmark",
    "record_evidence",
    "record_status",
    "revoke",
    "satisfies",
    "scan_contradictions",
    "snapshot_descriptor",
    "snapshot_query",
    "snapshot_with_tombstones",
    "store_extraction",
    "strip_json_fence",
]
