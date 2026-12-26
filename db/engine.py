"""
Crop Solution Assistance v4.1 — Database Engine & Session Management

Security & operational guarantees:
- Reads DATABASE_URL exclusively from argument or environment (never hardcoded).
- Normalizes postgres:// and postgresql:// URLs to postgresql+psycopg:// (Psycopg 3).
- Never logs connection strings, usernames, passwords, hosts, or raw driver errors.
- Supports SQLite URLs cleanly for isolated local unit/CI tests (with PRAGMA foreign_keys=ON).
- Never runs Alembic migrations at startup or request time.
"""

from contextlib import contextmanager
import logging
import os
import threading
from typing import Dict, Iterator, Optional

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_engine: Optional[Engine] = None
_session_factory: Optional[sessionmaker[Session]] = None
_configured: bool = False


def normalize_database_url(database_url: str) -> str:
    """
    Normalizes legacy PostgreSQL URL schemes to SQLAlchemy's Psycopg 3 dialect.
    Leaves explicit driver URLs (e.g. postgresql+psycopg://) and sqlite:// untouched.
    """
    url = str(database_url or "").strip()
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://") :]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://") :]
    return url


def _is_sqlite_url(url: str) -> bool:
    return url.lower().startswith("sqlite:")


def _is_sqlite_memory(url: str) -> bool:
    lower = url.lower()
    return lower in ("sqlite://", "sqlite:///:memory:") or ":memory:" in lower


def _attach_sqlite_fk_pragma(engine: Engine) -> None:
    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()


def init_db(database_url: Optional[str] = None) -> bool:
    """
    Initializes the SQLAlchemy engine and session factory from `database_url`
    or the `DATABASE_URL` environment variable. Returns True if configured,
    False if unset or engine construction fails. Never runs migrations.
    """
    global _engine, _session_factory, _configured

    raw_url = database_url if database_url is not None else os.environ.get("DATABASE_URL", "")
    normalized = normalize_database_url(raw_url)

    with _lock:
        if _engine is not None:
            try:
                _engine.dispose()
            except Exception:
                pass
            _engine = None
            _session_factory = None
            _configured = False

        if not normalized:
            logger.info("DATABASE_URL not set; running in guest/no-database mode.")
            return False

        try:
            if _is_sqlite_url(normalized):
                engine_kwargs = {
                    "future": True,
                    "connect_args": {"check_same_thread": False},
                }
                if _is_sqlite_memory(normalized):
                    engine_kwargs["poolclass"] = StaticPool
                engine = create_engine(normalized, **engine_kwargs)
                _attach_sqlite_fk_pragma(engine)
            else:
                engine = create_engine(
                    normalized,
                    future=True,
                    pool_size=3,
                    max_overflow=2,
                    pool_timeout=10,
                    pool_recycle=300,
                    pool_pre_ping=True,
                    connect_args={"connect_timeout": 5},
                )

            _engine = engine
            _session_factory = sessionmaker(
                bind=engine,
                autoflush=False,
                autocommit=False,
                expire_on_commit=False,
            )
            _configured = True
            dialect = engine.dialect.name
            logger.info("Database engine initialized (dialect=%s).", dialect)
            return True
        except Exception as exc:
            logger.error("Failed to initialize database engine (%s).", type(exc).__name__)
            _engine = None
            _session_factory = None
            _configured = False
            return False


def is_db_configured() -> bool:
    """Returns True when a database engine has been initialized."""
    return _configured and _engine is not None and _session_factory is not None


def get_engine() -> Optional[Engine]:
    """Returns the active SQLAlchemy Engine, or None if unconfigured."""
    return _engine


def get_session_factory() -> Optional[sessionmaker[Session]]:
    """Returns the active SQLAlchemy sessionmaker, or None if unconfigured."""
    return _session_factory


@contextmanager
def session_scope() -> Iterator[Session]:
    """
    Transactional session context manager:
    commits on clean exit, rolls back on exception, always closes session.
    """
    factory = get_session_factory()
    if factory is None:
        raise RuntimeError("Database is not configured.")
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_db_health() -> Dict[str, str]:
    """
    Performs a lightweight SELECT 1 probe and returns strictly sanitized status.
    Never exposes URI, host, port, username, password, or driver error details.
    """
    if not is_db_configured() or _engine is None:
        return {"status": "not_configured"}
    try:
        with _engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return {"status": "connected"}
    except Exception as exc:
        logger.warning("Database health check failed (%s).", type(exc).__name__)
        return {"status": "unavailable"}


def reset_db_state() -> None:
    """Disposes any active engine and resets module state (for isolated test fixtures)."""
    global _engine, _session_factory, _configured
    with _lock:
        if _engine is not None:
            try:
                _engine.dispose()
            except Exception:
                pass
        _engine = None
        _session_factory = None
        _configured = False
