"""Engine/session construction (Step 02).

``create_engine_from_settings`` builds the Postgres engine from typed
settings. Unit tests build in-memory SQLite engines instead and never touch
the network.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ai_observatory.config.settings import Settings


def create_engine_from_settings(settings: Settings) -> Engine:
    """Postgres engine for the configured database URL."""
    return create_engine(
        settings.storage.database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """A transactional scope: commit on success, rollback on exception."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
