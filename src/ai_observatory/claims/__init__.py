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
    "EVIDENCE_STANCES",
    "SCHEMES",
    "Version",
    "add_assessment",
    "add_assertion",
    "add_relationship",
    "compare",
    "comparable",
    "completeness_report",
    "count_observations",
    "create_claim",
    "current_status",
    "decide_contradiction",
    "detect_scheme",
    "latest_assessments",
    "parse_version",
    "record_benchmark",
    "record_evidence",
    "record_status",
    "satisfies",
    "scan_contradictions",
]
