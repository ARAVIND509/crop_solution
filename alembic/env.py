"""
Alembic Environment for Crop Solution Assistance v4.1

Prefers DIRECT_DATABASE_URL (non-pooled connection for DDL/migrations on Neon)
and falls back to DATABASE_URL. Normalizes postgres:// / postgresql:// to
postgresql+psycopg:// automatically and never prints credentials.
"""

from logging.config import fileConfig
import os

from alembic import context
from sqlalchemy import create_engine, pool

from db.engine import normalize_database_url
from db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _get_migration_url() -> str:
    raw = os.environ.get("DIRECT_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    normalized = normalize_database_url(raw)
    if not normalized:
        raise RuntimeError(
            "DIRECT_DATABASE_URL or DATABASE_URL must be set before running Alembic migrations."
        )
    return normalized


def run_migrations_offline() -> None:
    """Run migrations in 'offline' (--sql) mode without opening a DB connection."""
    url = _get_migration_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode directly against the configured database."""
    url = _get_migration_url()
    connectable = create_engine(url, poolclass=pool.NullPool, future=True)

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
