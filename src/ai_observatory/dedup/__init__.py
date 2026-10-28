"""Deduplication and evidence independence (spec §14).

Level "Identity" (spec §14.1): stable external identifiers. Level "Exact
content" (spec §14.1): raw and normalized duplicates. No LLM, no network, no
destructive merges (spec §14.2): every function here only READS or RECORDS
identity/evidence rows — it never alters or deletes existing records.
"""

from ai_observatory.dedup.identity import (
    RELATIONS,
    exact_content_duplicates,
    exact_normalized_duplicates,
    match_by_external_id,
    normalize_external_id,
    register_identity,
)

__all__ = [
    "RELATIONS",
    "exact_content_duplicates",
    "exact_normalized_duplicates",
    "match_by_external_id",
    "normalize_external_id",
    "register_identity",
]
