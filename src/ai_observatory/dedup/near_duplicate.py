"""Near-duplicate candidates for document versions (spec §14.1, level 3).

SimHash over character shingles with a Hamming-distance threshold.
Candidates are PROPOSALS only (spec §14.2): this module only reads version
text and records candidate rows — it never alters or deletes originals.
Stdlib-only and deterministic: no ``hash()`` (salted per process), only
``hashlib`` truncated to 64 bits.
"""

from __future__ import annotations

import hashlib
import itertools
from uuid import UUID as _Uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    ContentBlockModel,
    DocumentVersionModel,
    NearDuplicateCandidateModel,
    ParseRunModel,
    WorkspaceModel,
)

CANDIDATE_THRESHOLD = 3  # hamming <= 3 -> candidate
_BITS = 64


def _normalize_for_shingles(text: str) -> str:
    return " ".join(text.casefold().split())


def simhash(text: str, *, shingle: int = 5) -> int:
    """64-bit SimHash over character shingles of the normalized text.

    The text is casefolded and whitespace-collapsed first, then split into
    character n-grams of length ``shingle``. Each shingle's weight is 1;
    every bit position sums +1 / -1 per shingle bit and the sign decides the
    hash bit. Deterministic across processes (md5 of shingle bytes, not the
    salted builtin ``hash``). Empty or short text hashes to 0.
    """
    normalized = _normalize_for_shingles(text)
    if len(normalized) < shingle:
        return 0
    counts: list[int] = [0] * _BITS
    for start in range(len(normalized) - shingle + 1):
        digest = hashlib.md5(normalized[start : start + shingle].encode("utf-8")).digest()
        fingerprint = int.from_bytes(digest[:8], "big")
        for bit in range(_BITS):
            counts[bit] += 1 if (fingerprint >> bit) & 1 else -1
    fingerprint = 0
    for bit in range(_BITS):
        if counts[bit] > 0:
            fingerprint |= 1 << bit
    return fingerprint


def hamming_distance(a: int, b: int) -> int:
    """Hamming distance of two 64-bit fingerprints."""
    return (a ^ b).bit_count()


def _version_text(session: Session, version_id: object) -> str:
    """Block text of a version's latest parse run, ordinal order."""
    latest_run_id = session.scalar(
        select(ParseRunModel.id)
        .where(ParseRunModel.input_version_id == version_id)
        .order_by(ParseRunModel.created_at.desc())
        .limit(1)
    )
    if latest_run_id is None:
        return ""
    texts = list(
        session.scalars(
            select(ContentBlockModel.original_text)
            .where(ContentBlockModel.parse_run_id == latest_run_id)
            .order_by(ContentBlockModel.ordinal)
        )
    )
    return " ".join(t[:20000] for t in texts)


def _canonical(a: _Uuid, b: _Uuid) -> tuple[_Uuid, _Uuid]:
    """Order a pair so the smaller UUID (by text) is first."""
    ta, tb = str(a), str(b)
    return (a, b) if ta <= tb else (b, a)


def scan_near_duplicates(
    session: Session,
    *,
    workspace: WorkspaceModel,
    threshold: int = CANDIDATE_THRESHOLD,
) -> list[NearDuplicateCandidateModel]:
    """Record near-duplicate candidate rows for version pairs in the workspace.

    Pairs whose ``normalized_digest`` is IDENTICAL are exact duplicates
    (increment 1 territory) and are skipped; pairs with different digests
    reach the simhash stage. Existing (workspace, a, b) rows are skipped —
    not re-inserted, not re-scored. Flushes, does not commit; returns the
    newly inserted rows.
    """
    versions = list(
        session.scalars(
            select(DocumentVersionModel)
            .where(DocumentVersionModel.workspace_id == workspace.id)
            .order_by(DocumentVersionModel.id)
        )
    )
    fingerprints: dict[object, int] = {}

    def fingerprint_of(version: DocumentVersionModel) -> int:
        if version.id not in fingerprints:
            fingerprints[version.id] = simhash(_version_text(session, version.id))
        return fingerprints[version.id]

    existing: set[tuple[_Uuid, _Uuid]] = {
        (row.version_a_id, row.version_b_id)
        for row in session.scalars(
            select(NearDuplicateCandidateModel).where(
                NearDuplicateCandidateModel.workspace_id == workspace.id
            )
        )
    }
    created: list[NearDuplicateCandidateModel] = []
    for va, vb in itertools.combinations(versions, 2):
        if va.normalized_digest and va.normalized_digest == vb.normalized_digest:
            continue  # exact duplicate: handled by increment 1
        fa, fb = fingerprint_of(va), fingerprint_of(vb)
        if fa == 0 or fb == 0:
            continue  # unparsed text is no evidence of duplication
        distance = hamming_distance(fa, fb)
        if distance > threshold:
            continue
        a, b = _canonical(va.id, vb.id)
        if (a, b) in existing:
            continue
        candidate = NearDuplicateCandidateModel(
            workspace_id=workspace.id,
            version_a_id=a,
            version_b_id=b,
            fingerprint_a=format(fa, "016x"),
            fingerprint_b=format(fb, "016x"),
            hamming_distance=distance,
            basis={
                "shingle": 5,
                "threshold": threshold,
                "normalized_digest_a": va.normalized_digest,
                "normalized_digest_b": vb.normalized_digest,
            },
        )
        session.add(candidate)
        existing.add((a, b))
        created.append(candidate)
    session.flush()
    return created


def confirm_candidate(
    session: Session, *, candidate: NearDuplicateCandidateModel, state: str
) -> NearDuplicateCandidateModel:
    """Move a candidate to a terminal review state.

    ``state`` must be ``'confirmed'`` or ``'rejected'`` — anything else
    (including ``'candidate'``) raises ``ValueError``. Flushes, does not
    commit, returns the candidate.
    """
    if state not in ("confirmed", "rejected"):
        raise ValueError(f"state must be 'confirmed' or 'rejected', got {state!r}")
    candidate.state = state
    session.flush()
    return candidate
