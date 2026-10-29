"""Step 14 inc 3 offline tests: §17.5 HNSW index + §17.6 baseline math.

The index/baseline path is LIVE-only (pgvector), so offline we prove the
refusal semantics: non-pgvector engines are refused, and the §17.5
dimension check fires before any engine contact or DDL. The cosine scoring
math of the exact baseline is pure and tested directly.

Live counterparts (HNSW creation, planner-vs-baseline agreement, comparison
report) live in ``tests/integration/test_retrieval_live.py``.
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from ai_observatory.retrieval.vector import (
    HNSW_MAX_DIMENSIONS,
    VectorUnsupported,
    _cosine_distance,
    ensure_hnsw_index,
    hnsw_index_state,
)


def test_sqlite_engine_refused():
    session = sessionmaker(bind=create_engine("sqlite://"))()
    with pytest.raises(VectorUnsupported, match="no pgvector"):
        hnsw_index_state(session)
    with pytest.raises(VectorUnsupported, match="no pgvector"):
        ensure_hnsw_index(session)
    session.close()


def test_overwide_profile_refused_before_ddl():
    # §17.5: dimension validation is client-side, so even the offline engine
    # proves the refusal path fires before any engine contact.
    session = sessionmaker(bind=create_engine("sqlite://"))()
    with pytest.raises(VectorUnsupported, match="dimension"):
        ensure_hnsw_index(session, dimensions=HNSW_MAX_DIMENSIONS + 1)
    with pytest.raises(VectorUnsupported, match="dimension"):
        ensure_hnsw_index(session, dimensions=0)
    session.close()


def test_cosine_distance_math():
    q = [1.0, 0.0, 0.0]
    assert _cosine_distance(q, [1.0, 0.0, 0.0]) == 0.0
    assert _cosine_distance(q, [0.0, 1.0, 0.0]) == pytest.approx(1.0)
    # opposite vector -> distance 2 (upper bound of cosine distance)
    assert _cosine_distance(q, [-1.0, 0.0, 0.0]) == pytest.approx(2.0)
    # zero-norm vector is excluded (None), never scored as 0
    assert _cosine_distance(q, [0.0, 0.0, 0.0]) is None
    assert _cosine_distance([0.0, 0.0, 0.0], [1.0, 0.0, 0.0]) is None
