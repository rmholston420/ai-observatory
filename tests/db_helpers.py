"""Test helpers for the database layer (offline SQLite engine for unit tests).

SQLite cannot represent the pgvector ``Vector`` type or ``JSONB``, so:
- ``sqlite_tables()`` filters out vector-typed tables (document_versions);
- a ``@compiles(JSONB)`` rule maps JSONB to plain Text on SQLite.

Integration tests (tests/integration, ``@pytest.mark.db``) run against the
real PostgreSQL at 172.17.0.1:8402 instead and are excluded from the offline
suite.
"""

from __future__ import annotations

import hashlib
import os

from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session, sessionmaker

from ai_observatory.db.models import Base, sqlite_tables


@compiles(JSONB, "sqlite")
def _jsonb_as_text(sqltype, compiler, **kw):  # type: ignore[no-untyped-def]
    return "TEXT"


def make_sqlite_engine() -> tuple[object, sessionmaker[Session]]:
    """File-backed SQLite engine (file so two sessions share it for crash tests).

    ``document_versions`` is not in ``sqlite_tables()`` (it carries a pgvector
    column); a copy of its table without the ``embedding`` column is created
    via raw DDL so offline tests can exercise version records too.
    """
    path = f"/tmp/aio_test_{os.getpid()}.db"
    for p in (path, path + "-wal", path + "-shm"):
        if os.path.exists(p):
            os.remove(p)
    engine = create_engine(f"sqlite:///{path}", future=True)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):  # type: ignore[no-untyped-def]
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine, tables=sqlite_tables())
    # document_versions is excluded from sqlite_tables() (pgvector column);
    # create the identical table minus ``embedding`` via raw DDL.
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE document_versions (
                id CHAR(32) PRIMARY KEY,
                workspace_id CHAR(32) NOT NULL REFERENCES workspaces(id),
                document_id CHAR(32) NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                raw_artifact_id CHAR(32) NOT NULL REFERENCES artifacts(id),
                normalized_artifact_id CHAR(32) REFERENCES artifacts(id),
                raw_digest VARCHAR(64) NOT NULL,
                normalized_digest VARCHAR(64),
                source_published_at DATETIME,
                source_modified_at DATETIME,
                parser_input TEXT,
                rights_policy TEXT,
                embedding BLOB,
                created_at DATETIME NOT NULL,
                created_by CHAR(32),
                schema_version INTEGER NOT NULL,
                CONSTRAINT uq_versions_raw_digest UNIQUE (document_id, raw_digest)
            )
            """
        )
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def make_db_engine(settings) -> tuple[object, sessionmaker[Session]]:
    """Postgres engine for integration tests from app settings."""
    from ai_observatory.db.engine import create_engine_from_settings

    engine = create_engine_from_settings(settings)
    return engine, sessionmaker(bind=engine, expire_on_commit=False)


def unique_bytes(tag: str) -> bytes:
    """Bytes that are unique per test run (avoid cross-run content collisions)."""
    return f"{tag}-{hashlib.sha256(str(os.urandom(16)).encode()).hexdigest()[:16]}".encode()
