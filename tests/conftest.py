"""Shared pytest fixtures for Crop Solution Assistance test suite."""

from __future__ import annotations

import io
import os
from pathlib import Path

import pytest
from PIL import Image
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPLOADS_DIR = PROJECT_ROOT / "static" / "uploads"
AUDIO_DIR = PROJECT_ROOT / "static" / "audio"

ALLOWED_LOCAL_TEST_HOSTS = {"localhost", "127.0.0.1", "::1"}
FORBIDDEN_DB_NAME_MARKERS = ("prod", "production", "staging", "stage", "live", "crop_solution_db")
EXPECTED_TABLES = {
    "users",
    "user_sessions",
    "farms",
    "model_versions",
    "yield_predictions",
    "disease_screenings",
    "financial_estimates",
    "weather_history",
    "actual_harvests",
    "feedback",
}
CLEANUP_TABLES_ORDER = (
    "feedback",
    "actual_harvests",
    "weather_history",
    "financial_estimates",
    "disease_screenings",
    "yield_predictions",
    "farms",
    "user_sessions",
    "users",
)


def validate_disposable_test_db_url(raw_url: str, *, allow_destructive: bool | None = None) -> None:
    """
    Strictly guard destructive test cleanup against accidentally targeting
    production, staging, cloud (e.g. Neon), or shared databases.

    Raises RuntimeError without echoing credentials or full connection URIs.
    """
    if allow_destructive is None:
        allow_destructive = os.environ.get("ALLOW_DESTRUCTIVE_DB_TESTS", "").strip() == "1"

    parsed = make_url(raw_url)
    driver = (parsed.drivername or "").lower()

    if driver.startswith("sqlite"):
        if (parsed.database or "") in ("", ":memory:"):
            return
        db_name_lower = Path(parsed.database or "").name.lower()
        if any(marker in db_name_lower for marker in FORBIDDEN_DB_NAME_MARKERS) or "test" not in db_name_lower:
            raise RuntimeError("Refusing destructive test operations on non-disposable SQLite file.")
        return

    if not allow_destructive:
        raise RuntimeError(
            "Refusing to run destructive PostgreSQL test cleanup without explicit "
            "ALLOW_DESTRUCTIVE_DB_TESTS=1 authorization."
        )

    host = (parsed.host or "").lower().strip()
    if host not in ALLOWED_LOCAL_TEST_HOSTS:
        raise RuntimeError(
            f"Refusing destructive test operations on non-local database host '{host or 'unknown'}'. "
            "Only disposable local/CI test databases (localhost/127.0.0.1/::1) are allowed."
        )

    db_name = (parsed.database or "").lower().strip()
    if not db_name or "test" not in db_name:
        raise RuntimeError(
            "Refusing destructive test operations: database name must explicitly include 'test'."
        )
    if any(marker in db_name for marker in FORBIDDEN_DB_NAME_MARKERS):
        raise RuntimeError(
            "Refusing destructive test operations: database name matches a protected "
            "production/staging marker."
        )


def _truncate_test_rows(engine) -> None:
    """Safely truncate mutable user-data tables while preserving Alembic schema & metadata."""
    with engine.begin() as conn:
        table_list = ", ".join(CLEANUP_TABLES_ORDER)
        conn.execute(text(f"TRUNCATE TABLE {table_list} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client():
    """Flask test client in guest/no-DB mode with clean rate-limit state."""
    os.environ.setdefault("FLASK_ENV", "testing")
    import app as app_module
    from db import engine as db_engine

    db_engine.reset_db_state()
    app_module.app.config["TESTING"] = True
    app_module.app.config["RATE_LIMIT_ENABLED"] = False
    app_module.app.config["SESSION_COOKIE_SECURE"] = False
    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()
    with app_module.app.test_client() as test_client:
        yield test_client
    app_module.app.config["RATE_LIMIT_ENABLED"] = True
    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()
    db_engine.reset_db_state()


@pytest.fixture
def db_env():
    """
    Initialize an isolated database for v4.1 integration tests.

    - When ``TEST_DATABASE_URL`` is set (PostgreSQL 16 in CI): strictly validates
      the target is a disposable local test DB with ``ALLOW_DESTRUCTIVE_DB_TESTS=1``,
      verifies the **Alembic-migrated schema** already exists (never drops or
      recreates schema via SQLAlchemy metadata),
      and cleans mutable rows via ``TRUNCATE`` between tests.
    - When unset: uses an ephemeral in-memory SQLite database for offline dev.
    """
    import app as app_module
    from db import engine as db_engine
    from db.models import Base
    from db.seed import seed_active_model

    test_db_url = os.environ.get("TEST_DATABASE_URL", "").strip()
    is_postgres = bool(test_db_url)
    target_url = test_db_url if is_postgres else "sqlite:///:memory:"

    if is_postgres:
        validate_disposable_test_db_url(target_url)

    db_engine.reset_db_state()
    assert db_engine.init_db(target_url) is True
    engine = db_engine.get_engine()

    if is_postgres:
        existing_tables = set(inspect(engine).get_table_names())
        if "alembic_version" not in existing_tables:
            raise RuntimeError(
                "PostgreSQL test DB is missing 'alembic_version'. Run 'alembic upgrade head' "
                "against the disposable test DB before running pytest."
            )
        missing_tables = sorted(EXPECTED_TABLES - existing_tables)
        if missing_tables:
            raise RuntimeError(
                f"PostgreSQL test DB is missing Alembic-migrated tables: {missing_tables}"
            )
        _truncate_test_rows(engine)
    else:
        Base.metadata.create_all(bind=engine)

    with db_engine.session_scope() as session:
        model_row = seed_active_model(session)
        active_model_id = str(model_row.id)

    app_module.app.config["TESTING"] = True
    app_module.app.config["RATE_LIMIT_ENABLED"] = False
    app_module.app.config["SESSION_COOKIE_SECURE"] = False
    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()

    yield {
        "engine": engine,
        "url": target_url,
        "is_postgres": is_postgres,
        "active_model_id": active_model_id,
    }

    if hasattr(app_module, "reset_rate_limiter"):
        app_module.reset_rate_limiter()
    app_module.app.config["RATE_LIMIT_ENABLED"] = True
    if is_postgres:
        _truncate_test_rows(engine)
    db_engine.reset_db_state()


@pytest.fixture
def db_client(db_env):
    """Flask test client wired to an isolated seeded DB (Postgres or SQLite)."""
    import app as app_module

    with app_module.app.test_client() as test_client:
        yield test_client


@pytest.fixture
def valid_png_bytes() -> bytes:
    """Create a real in-memory 64x64 RGB PNG image (valid magic bytes)."""
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(34, 139, 34))
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def valid_jpeg_bytes() -> bytes:
    """Create a real in-memory 64x64 RGB JPEG image (valid magic bytes)."""
    buf = io.BytesIO()
    img = Image.new("RGB", (64, 64), color=(60, 120, 40))
    img.save(buf, format="JPEG")
    return buf.getvalue()


@pytest.fixture
def fake_png_bytes() -> bytes:
    """Plain text masquerading as a PNG (invalid magic bytes)."""
    return b"this is plain text pretending to be a png image file"


@pytest.fixture
def corrupted_png_bytes() -> bytes:
    """Valid PNG header signature followed by truncated/corrupted body bytes."""
    return b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x10\x00\x00\x00\x10\x08\x02\x00\x00\x00corrupt"


@pytest.fixture
def empty_bytes() -> bytes:
    """Zero-byte empty upload payload."""
    return b""


@pytest.fixture
def svg_bytes() -> bytes:
    """Minimal SVG payload (disallowed upload extension/type)."""
    return b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"></svg>'


@pytest.fixture
def oversized_bytes() -> bytes:
    """Payload slightly larger than the 5 MB upload cap."""
    return b"\x00" * (5 * 1024 * 1024 + 1024)


@pytest.fixture
def existing_uploads() -> set[str]:
    """Snapshot files in static/uploads/ before a test (ignoring .gitkeep)."""
    if not UPLOADS_DIR.exists():
        return set()
    return {p.name for p in UPLOADS_DIR.iterdir() if p.is_file() and p.name != ".gitkeep"}
