"""Deduplication and evidence independence (spec §14).

Level "Identity" (spec §14.1): stable external identifiers. Level "Exact
content" (spec §14.1): raw and normalized duplicates. Level "Near
duplicate" (spec §14.1): SimHash candidates. Level "Event" (spec §14.1):
clustering of documents by shared identity / confirmed candidates. Origin
lineage (spec §14.3): relation links backed by evidence rows. Support
accounting (spec §14.4): five separate counts, never a "truth score". No
LLM, no network, no destructive merges (spec §14.2): every function here
only READS or RECORDS identity/evidence/candidate rows — it never alters
or deletes existing records.
"""

from ai_observatory.dedup.clustering import cluster_by_shared_identity
from ai_observatory.dedup.identity import (
    RELATIONS,
    exact_content_duplicates,
    exact_normalized_duplicates,
    match_by_external_id,
    normalize_external_id,
    register_identity,
)
from ai_observatory.dedup.lineage import (
    EVIDENCE_KINDS,
    SupportCounts,
    record_origin_evidence,
    record_origin_relation,
    support_counts,
)
from ai_observatory.dedup.near_duplicate import (
    CANDIDATE_THRESHOLD,
    confirm_candidate,
    hamming_distance,
    scan_near_duplicates,
    simhash,
)
from ai_observatory.dedup.resolution import ResolutionResult, resolve_near_duplicate

__all__ = [
    "CANDIDATE_THRESHOLD",
    "EVIDENCE_KINDS",
    "RELATIONS",
    "ResolutionResult",
    "SupportCounts",
    "cluster_by_shared_identity",
    "confirm_candidate",
    "exact_content_duplicates",
    "exact_normalized_duplicates",
    "hamming_distance",
    "match_by_external_id",
    "normalize_external_id",
    "record_origin_evidence",
    "record_origin_relation",
    "register_identity",
    "resolve_near_duplicate",
    "scan_near_duplicates",
    "simhash",
    "support_counts",
]
