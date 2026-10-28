"""Embedding profiles (spec §17.4).

A profile pins the exact model/weights/tokenizer/normalization that
produced a set of embeddings. The load-bearing rule (spec §17.4):

    Never mix embeddings from different profiles in one search operation.

Enforcement here:

- ``record_profile`` is idempotent on the model/weights/tokenizer triple
  (re-recording the same profile returns the existing row).
- ``dimension`` MUST match the stored vector column width; a mismatch is
  rejected pre-write (spec §17.5 — never silently truncate).
- ``active_profile`` returns the single active profile; searching requires
  one profile, and every vector operation receives it.
- ``same_profile`` implements the "never mix" rule: two embeddings may
  only be compared if their profile ids are equal.

The full §17.4 field set lives in the ``descriptor`` JSONB column
(added by the step14 migration); ``dimensions`` / ``normalization`` stay
the canonical indexable summary. Flush, no commit.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ai_observatory.db.models import (
    DEFAULT_EMBEDDING_DIMENSIONS,
    EmbeddingProfileModel,
    ModelProfileModel,
)


class ProfileError(RuntimeError):
    """Raised for malformed or conflicting embedding profiles."""


NORMALIZATIONS = ("none", "l2")


def _descriptor(
    *,
    model_id: str,
    weights_revision: str,
    tokenizer_revision: str,
    pooling: str,
    query_instruction: str | None,
    document_instruction: str | None,
    maximum_tokens: int | None,
    distance_metric: str,
    serving_backend: str,
    quantization: str | None,
) -> dict[str, Any]:
    return {
        "model_id": model_id,
        "weights_revision": weights_revision,
        "tokenizer_revision": tokenizer_revision,
        "pooling": pooling,
        "query_instruction": query_instruction,
        "document_instruction": document_instruction,
        "maximum_tokens": maximum_tokens,
        "distance_metric": distance_metric,
        "serving_backend": serving_backend,
        "quantization": quantization,
    }


def record_profile(
    session: Session,
    *,
    model_id: str,
    weights_revision: str,
    tokenizer_revision: str,
    dimension: int | None = None,
    normalization: str = "l2",
    pooling: str = "last_token",
    query_instruction: str | None = None,
    document_instruction: str | None = None,
    maximum_tokens: int | None = None,
    distance_metric: str = "cosine",
    serving_backend: str = "llama.cpp",
    quantization: str | None = None,
    base_url: str = "http://172.17.0.1:8091",
) -> EmbeddingProfileModel:
    """Record (or fetch) an embedding profile. Idempotent on the model triple."""
    if not model_id or not model_id.strip():
        raise ProfileError("model_id is required")
    dim = dimension or DEFAULT_EMBEDDING_DIMENSIONS
    if dim <= 0:
        raise ProfileError("dimension must be positive")
    if normalization not in NORMALIZATIONS:
        raise ProfileError(f"unknown normalization: {normalization!r}")

    desc = _descriptor(
        model_id=model_id,
        weights_revision=weights_revision,
        tokenizer_revision=tokenizer_revision,
        pooling=pooling,
        query_instruction=query_instruction,
        document_instruction=document_instruction,
        maximum_tokens=maximum_tokens,
        distance_metric=distance_metric,
        serving_backend=serving_backend,
        quantization=quantization,
    )

    # Idempotency: same (model_id, weights_revision, tokenizer_revision)
    # returns the existing profile; a dimension change for the same model
    # triple is a hard error (§17.5 — never silently truncate).
    for prof in session.scalars(
        select(EmbeddingProfileModel).order_by(EmbeddingProfileModel.created_at)
    ).all():
        d = prof.descriptor if isinstance(prof.descriptor, dict) else {}
        if (
            d.get("model_id") == model_id
            and d.get("weights_revision") == weights_revision
            and d.get("tokenizer_revision") == tokenizer_revision
        ):
            if prof.dimensions != dim:
                raise ProfileError(
                    f"profile dimension mismatch: recorded {prof.dimensions}, "
                    f"requested {dim} — refusing to mix widths (§17.5)"
                )
            return prof

    mp = ModelProfileModel(
        kind="embedding",
        name=f"emb-{model_id}-{weights_revision}-{tokenizer_revision}",
        base_url=base_url,
        model=model_id,
        dimensions=dim,
        active=True,
    )
    session.add(mp)
    session.flush()
    prof = EmbeddingProfileModel(
        model_profile_id=mp.id,
        dimensions=dim,
        normalization=normalization,
        descriptor=desc,
        active=True,
    )
    session.add(prof)
    session.flush()
    return prof


def active_profile(session: Session) -> EmbeddingProfileModel | None:
    return session.scalar(
        select(EmbeddingProfileModel)
        .where(EmbeddingProfileModel.active.is_(True))
        .order_by(EmbeddingProfileModel.created_at.desc())
        .limit(1)
    )


def require_active_profile(session: Session) -> EmbeddingProfileModel:
    prof = active_profile(session)
    if prof is None:
        raise ProfileError("no active embedding profile")
    return prof


def same_profile(
    a: EmbeddingProfileModel | uuid.UUID, b: EmbeddingProfileModel | uuid.UUID
) -> bool:
    """§17.4 'never mix' rule: true only for identical profile ids."""
    aid = a.id if isinstance(a, EmbeddingProfileModel) else a
    bid = b.id if isinstance(b, EmbeddingProfileModel) else b
    return aid == bid


def profile_metadata(prof: EmbeddingProfileModel) -> dict[str, Any]:
    d = prof.descriptor if isinstance(prof.descriptor, dict) else {}
    return {
        "profile_id": str(prof.id),
        "model_id": d.get("model_id"),
        "weights_revision": d.get("weights_revision"),
        "tokenizer_revision": d.get("tokenizer_revision"),
        "dimension": prof.dimensions,
        "normalization": prof.normalization,
        "pooling": d.get("pooling"),
        "query_instruction": d.get("query_instruction"),
        "document_instruction": d.get("document_instruction"),
        "maximum_tokens": d.get("maximum_tokens"),
        "distance_metric": d.get("distance_metric"),
        "serving_backend": d.get("serving_backend"),
        "quantization": d.get("quantization"),
    }
