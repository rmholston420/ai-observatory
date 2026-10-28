"""Deduplication and evidence independence (spec §14).

Level "Identity" (spec §14.1): stable external identifiers. Level "Exact
content" (spec §14.1): raw and normalized duplicates. Level "Near
duplicate" (spec §14.1): SimHash candidates. Level "Event" (spec §14.1):
clustering of documents by shared identity / confirmed candidates. No LLM,
no network, no destructive merges (spec §14.2): every function here only
READS or RECORDS identity/evidence/candidate rows — it never alters or
deletes existing records.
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
from ai_observatory.dedup.near_duplicate import (
    CANDIDATE_THRESHOLD,
    confirm_candidate,
    hamming_distance,
    scan_near_duplicates,
    simhash,
)

__all__ = [
    "CANDIDATE_THRESHOLD",
    "RELATIONS",
    "cluster_by_shared_identity",
    "confirm_candidate",
    "exact_content_duplicates",
    "exact_normalized_duplicates",
    "hamming_distance",
    "match_by_external_id",
    "normalize_external_id",
    "register_identity",
    "scan_near_duplicates",
    "simhash",
]
