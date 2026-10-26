"""Alembic environment (Step 02).

The database URL is resolved from application settings (spec §6: validated
at startup, no secrets in VCS): the ``AIO_DATABASE_URL`` alias or the nested
``AIO_STORAGE__DATABASE_URL`` form. ``alembic upgrade head`` therefore needs
the same environment the API/CLI would see.
"""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine

from ai_observatory.config.settings import get_settings
from ai_observatory.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    settings = get_settings()
    url = settings.storage.database_url
    if not url:
        raise SystemExit(
            "No database URL configured. Set AIO_DATABASE_URL "
            "(or AIO_STORAGE__DATABASE_URL) before running alembic."
        )
    return url


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode (emit SQL, no connection)."""
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=False,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode (connect to the database)."""
    url = _database_url()
    connectable = create_engine(url, pool_pre_ping=True)
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=False,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
