"""Step 14 inc 1 offline tests: embedding profiles + providers.

Covers the load-bearing rules that are engine-agnostic:
- §17.4 profile fields recorded + idempotent on the model triple.
- §17.5 dimension mismatch for the same model triple is a hard error.
- "Never mix" guard (same_profile) on profile ids.
- Stub provider: deterministic, normalized, dimension-exact, query/doc
  asymmetry (different instructions -> different vectors for same text).
- Provider-unavailable -> EmbeddingError (graceful-degradation input).
"""

from __future__ import annotations

import math

import pytest
from sqlalchemy import select
from tests.db_helpers import make_sqlite_engine

from ai_observatory.db.models import (
    DEFAULT_EMBEDDING_DIMENSIONS,
    EmbeddingProfileModel,
)
from ai_observatory.retrieval.embeddings import (
    EmbeddingError,
    LlamaCppEmbeddingProvider,
    StubEmbeddingProvider,
    cosine_similarity,
    l2_normalize,
)
from ai_observatory.retrieval.profiles import (
    NORMALIZATIONS,
    ProfileError,
    active_profile,
    profile_metadata,
    record_profile,
    require_active_profile,
    same_profile,
)


@pytest.fixture
def db():
    engine, Session = make_sqlite_engine()
    with Session() as session:
        yield session
    engine.dispose()


def _prof(session, **kw):
    base = {
        "model_id": "qwen3-embedding-0.6b",
        "weights_revision": "rev-a",
        "tokenizer_revision": "tok-1",
    }
    base.update(kw)
    return record_profile(session, **base)


def test_profile_records_full_descriptor(db):
    p = _prof(db)
    assert p.dimensions == DEFAULT_EMBEDDING_DIMENSIONS
    md = profile_metadata(p)
    assert md["model_id"] == "qwen3-embedding-0.6b"
    assert md["weights_revision"] == "rev-a"
    assert md["tokenizer_revision"] == "tok-1"
    assert md["dimension"] == 1024
    assert md["normalization"] == "l2"
    assert md["serving_backend"] == "llama.cpp"
    # descriptor stored on the model row (JSONB)
    assert isinstance(p.descriptor, dict)
    assert p.descriptor["model_id"] == "qwen3-embedding-0.6b"


def test_profile_idempotent_on_model_triple(db):
    p1 = _prof(db)
    p2 = _prof(db)
    assert p1.id == p2.id  # same row returned
    count = len(db.scalars(select(EmbeddingProfileModel)).all())
    assert count == 1


def test_profile_different_weights_is_distinct(db):
    p1 = _prof(db)
    p2 = _prof(db, weights_revision="rev-b")
    assert p1.id != p2.id
    assert not same_profile(p1, p2)


def test_dimension_mismatch_hard_error(db):
    _prof(db)
    with pytest.raises(ProfileError, match="dimension mismatch"):
        _prof(db, dimension=768)


def test_invalid_normalization_rejected(db):
    with pytest.raises(ProfileError, match="normalization"):
        _prof(db, normalization="weird")
    assert NORMALIZATIONS == ("none", "l2")


def test_empty_model_id_rejected(db):
    with pytest.raises(ProfileError, match="model_id"):
        _prof(db, model_id="  ")


def test_active_profile_and_require(db):
    p = _prof(db)
    assert active_profile(db) is not None
    assert require_active_profile(db).id == p.id
    # require raises when none
    db2_engine, db2_S = make_sqlite_engine()
    with db2_S() as s2, pytest.raises(ProfileError, match="no active"):
        require_active_profile(s2)
    db2_engine.dispose()


def test_same_profile_never_mix_guard(db):
    p1 = _prof(db)
    p2 = _prof(db, weights_revision="rev-b")
    assert same_profile(p1, p1)
    assert same_profile(p1.id, p1.id)  # by raw id
    assert not same_profile(p1, p2)
    assert not same_profile(p1.id, p2.id)


def test_stub_provider_deterministic_normalized_dimension(db):
    prov = StubEmbeddingProvider(dimension=256)
    v1 = prov.embed_document("text a")
    v2 = prov.embed_document("text a")
    assert v1 == v2  # deterministic
    assert len(v1) == 256
    assert math.isclose(sum(x * x for x in v1), 1.0, abs_tol=1e-9)  # L2-normalized
    vq = prov.embed_query("text a")
    assert vq != v1  # query/doc asymmetry (different instruction salt)
    # similarity of identical text ~1
    assert cosine_similarity(v1, v1) > 0.999


def test_cosine_rejects_dimension_mismatch():
    with pytest.raises(EmbeddingError, match="dimension mismatch"):
        cosine_similarity([1.0, 0.0], [1.0, 0.0, 0.0])


def test_l2_normalize_handles_zero():
    assert l2_normalize([0.0, 0.0]) == [0.0, 0.0]
    assert math.isclose(sum(x * x for x in l2_normalize([3.0, 4.0])), 1.0, abs_tol=1e-9)


def test_llama_cpp_provider_unavailable_raises(db):
    # Point at a dead port -> must raise EmbeddingError, not hang/crash.
    prov = LlamaCppEmbeddingProvider(base_url="http://127.0.0.1:1", timeout_s=1.0)
    with pytest.raises(EmbeddingError):
        prov.embed_query("x")
    with pytest.raises(EmbeddingError):
        prov.embed_document("x")


def test_provider_dimensions_match_profile():
    prof_dim = DEFAULT_EMBEDDING_DIMENSIONS
    prov = StubEmbeddingProvider(dimension=prof_dim)
    v = prov.embed_document("anything")
    assert len(v) == prof_dim  # §17.5: provider output width == profile dimension
