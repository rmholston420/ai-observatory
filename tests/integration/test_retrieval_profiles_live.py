"""Step 14 inc 1 LIVE tests (Postgres :8402 + real embedder :8091).

- Profile descriptor persists round-trip through JSONB on real Postgres;
  idempotency + dimension-mismatch guard hold on the live DB.
- LlamaCppEmbeddingProvider against the real B-01 server (:8091):
  1024-dim vectors, deterministic per text, query/doc asymmetry, and
  cosine similarity ranks a semantically related pair above an unrelated one.

Marked ``db`` (skipped by ``make test-unit``).
"""

from __future__ import annotations

import math

import pytest
from sqlalchemy import select

from ai_observatory.db.models import EmbeddingProfileModel
from ai_observatory.retrieval.embeddings import (
    LlamaCppEmbeddingProvider,
    cosine_similarity,
)
from ai_observatory.retrieval.profiles import (
    ProfileError,
    active_profile,
    profile_metadata,
    record_profile,
    same_profile,
)

pytestmark = pytest.mark.db

MODEL_ID = "qwen3-embedding-0.6b"


def test_profile_descriptor_roundtrip_on_postgres(db_session):
    session = db_session
    p = record_profile(
        session,
        model_id=MODEL_ID,
        weights_revision="live-rev",
        tokenizer_revision="live-tok",
        query_instruction="query: ",
        maximum_tokens=512,
    )
    session.commit()
    fetched = session.scalar(select(EmbeddingProfileModel).where(EmbeddingProfileModel.id == p.id))
    assert fetched is not None
    assert isinstance(fetched.descriptor, dict)
    assert fetched.descriptor["model_id"] == MODEL_ID
    md = profile_metadata(fetched)
    assert md["dimension"] == 1024
    assert md["query_instruction"] == "query: "
    assert md["maximum_tokens"] == 512
    # idempotent on the same triple
    again = record_profile(
        session,
        model_id=MODEL_ID,
        weights_revision="live-rev",
        tokenizer_revision="live-tok",
    )
    assert again.id == p.id
    # dimension mismatch for the same triple is a hard error (§17.5)
    with pytest.raises(ProfileError, match="dimension mismatch"):
        record_profile(
            session,
            model_id=MODEL_ID,
            weights_revision="live-rev",
            tokenizer_revision="live-tok",
            dimension=768,
        )
    # active profile is resolvable and the never-mix guard works by id
    assert active_profile(session) is not None
    assert same_profile(fetched, fetched)


def test_real_embedder_1024_dim_and_ranking(db_session):
    _ = db_session
    # Configure §17.4 asymmetric instructions: the same text embedded on the
    # query side vs the document side must differ (each side prepends its
    # own instruction). A provider with no instructions is symmetric — that
    # is correct, not a bug.
    prov = LlamaCppEmbeddingProvider(
        model=MODEL_ID,
        query_instruction="Instruct: Given a search query, retrieve relevant evidence.",
        document_instruction="Instruct: Given a document, retrieve a search query for it.",
    )
    v = prov.embed_document("the llama.cpp server serves embeddings locally")
    assert len(v) == prov.dimension == 1024
    assert math.isclose(sum(x * x for x in v), 1.0, abs_tol=1e-4)
    # deterministic per text
    assert prov.embed_document("the llama.cpp server serves embeddings locally") == v
    # query side differs from document side for the same text (asymmetry)
    vq = prov.embed_query("the llama.cpp server serves embeddings locally")
    assert vq != v
    # semantic ranking: related pair beats unrelated pair
    a = prov.embed_document("vector search over document evidence")
    b = prov.embed_document("dense retrieval fuses embeddings with lexical results")
    c = prov.embed_document("quarterly financial revenue growth by region")
    assert cosine_similarity(a, b) > cosine_similarity(a, c)
