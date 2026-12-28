"""
Integration test suite for Crop Solution Assistance v4.1 (PostgreSQL / SQLite).

Runs against real PostgreSQL 16 when ``TEST_DATABASE_URL`` is set (GitHub
Actions CI), and gracefully runs against isolated in-memory SQLite locally.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, OperationalError

import app as app_module
from db import engine as db_engine
from db.models import (
    ActualHarvest,
    DiseaseScreening,
    Farm,
    Feedback,
    FinancialEstimate,
    ModelVersion,
    User,
    UserSession,
    YieldPrediction,
)
from db.seed import seed_active_model

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _register_and_auth(client, email: str, password: str = "StrongPass#123", name: str = "Test Farmer"):
    """Register a user and return (user_dict, csrf_token)."""
    resp = client.post(
        "/api/v1/auth/register",
        json={"full_name": name, "email": email, "password": password, "preferred_language": "en"},
    )
    assert resp.status_code == 201, resp.get_data(as_text=True)
    body = resp.get_json()
    return body["user"], body["csrf_token"]


def _headers(csrf: str) -> dict[str, str]:
    return {"X-CSRF-Token": csrf}


# ---------------------------------------------------------------------------
# 1. Alembic Offline PostgreSQL DDL & Idempotent Seeding
# ---------------------------------------------------------------------------


def test_alembic_offline_postgresql_ddl_compiles_cleanly():
    env = os.environ.copy()
    env["DIRECT_DATABASE_URL"] = "postgresql+psycopg://user:pass@localhost:5432/csa"
    env.pop("DATABASE_URL", None)

    up = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert up.returncode == 0, up.stderr
    assert "CREATE TABLE users" in up.stdout
    assert "CREATE TABLE yield_predictions" in up.stdout
    assert "JSONB" in up.stdout
    assert "NUMERIC(14, 2)" in up.stdout
    assert "uq_model_versions_single_active" in up.stdout

    down = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", "0001_initial_schema:base", "--sql"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert down.returncode == 0, down.stderr
    assert "DROP TABLE users" in down.stdout


def test_seed_active_model_is_idempotent(db_env):
    with db_engine.session_scope() as session:
        first = seed_active_model(session)
        first_id = first.id
    with db_engine.session_scope() as session:
        second = seed_active_model(session)
        assert second.id == first_id
        active_rows = session.execute(
            select(ModelVersion).where(ModelVersion.is_active.is_(True))
        ).scalars().all()
        assert len(active_rows) == 1
        assert active_rows[0].version == "4.0.0"
        assert active_rows[0].units_verified is False


# ---------------------------------------------------------------------------
# 2. Auth Lifecycle, Session Hashing, Expiry, CSRF & Rate Limiting
# ---------------------------------------------------------------------------


def test_register_login_duplicate_profile_and_last_login(db_client):
    user, csrf = _register_and_auth(db_client, "farmer1@example.com")
    assert user["email"] == "farmer1@example.com"
    assert user["role"] == "user"
    assert "password_hash" not in user

    # Duplicate email -> 409
    dup = db_client.post(
        "/api/v1/auth/register",
        json={"full_name": "Dup", "email": "FARMER1@example.com", "password": "StrongPass#123"},
    )
    assert dup.status_code == 409

    # Logout & verify wrong password -> 401
    assert db_client.post("/api/v1/auth/logout", headers=_headers(csrf)).status_code == 200
    assert db_client.post(
        "/api/v1/auth/login",
        json={"email": "farmer1@example.com", "password": "WrongPassword!"},
    ).status_code == 401

    # Valid login updates last_login & returns fresh CSRF
    login = db_client.post(
        "/api/v1/auth/login",
        json={"email": "farmer1@example.com", "password": "StrongPass#123"},
    )
    assert login.status_code == 200
    login_data = login.get_json()
    assert login_data["user"]["last_login"] is not None
    csrf2 = login_data["csrf_token"]

    # Profile update requires CSRF
    patch_resp = db_client.patch(
        "/api/v1/auth/me",
        json={"full_name": "Updated Farmer", "preferred_language": "te"},
        headers=_headers(csrf2),
    )
    assert patch_resp.status_code == 200
    assert patch_resp.get_json()["user"]["full_name"] == "Updated Farmer"
    assert patch_resp.get_json()["user"]["preferred_language"] == "te"


def test_session_stores_only_sha256_hash_revocation_and_expiry(db_client, db_env):
    _, csrf = _register_and_auth(db_client, "session@example.com")
    cookie_header = db_client.get_cookie("csa_session")
    assert cookie_header is not None
    raw_token = cookie_header.value
    expected_hash = hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    with db_engine.session_scope() as session:
        row = session.execute(select(UserSession)).scalar_one()
        assert row.session_token_hash == expected_hash
        assert row.session_token_hash != raw_token
        assert row.revoked_at is None

    # Logout marks revoked_at
    assert db_client.post("/api/v1/auth/logout", headers=_headers(csrf)).status_code == 200
    with db_engine.session_scope() as session:
        row = session.execute(select(UserSession)).scalar_one()
        assert row.revoked_at is not None

    # Revoked session cannot access /api/v1/auth/me
    db_client.set_cookie("csa_session", raw_token)
    assert db_client.get("/api/v1/auth/me").status_code == 401

    # Expired session rejected too
    _, _ = _register_and_auth(db_client, "expired@example.com")
    with db_engine.session_scope() as session:
        latest = session.execute(
            select(UserSession).where(UserSession.revoked_at.is_(None))
        ).scalar_one()
        latest.expires_at = datetime.now(timezone.utc) - timedelta(minutes=5)
    assert db_client.get("/api/v1/auth/me").status_code == 401


def test_csrf_missing_or_wrong_rejected_403(db_client):
    _register_and_auth(db_client, "csrf@example.com")
    payload = {
        "farm_name": "North Field",
        "state": "Andhra Pradesh",
        "district": "guntur",
        "area_acres": 2.5,
        "soil_type": "clay",
    }
    assert db_client.post("/api/v1/farms", json=payload).status_code == 403
    assert db_client.post(
        "/api/v1/farms",
        json=payload,
        headers={"X-CSRF-Token": "invalid-token"},
    ).status_code == 403


def test_auth_rate_limiting_429_with_retry_after(db_client):
    app_module.app.config["RATE_LIMIT_ENABLED"] = True
    app_module.app.config["AUTH_RATE_LIMIT_PER_MINUTE"] = 2
    app_module.reset_rate_limiter()
    try:
        creds = {"email": "nobody@example.com", "password": "BadPassword123"}
        assert db_client.post("/api/v1/auth/login", json=creds).status_code == 401
        assert db_client.post("/api/v1/auth/login", json=creds).status_code == 401
        blocked = db_client.post("/api/v1/auth/login", json=creds)
        assert blocked.status_code == 429
        assert "Retry-After" in blocked.headers
    finally:
        app_module.app.config["RATE_LIMIT_ENABLED"] = False
        app_module.app.config["AUTH_RATE_LIMIT_PER_MINUTE"] = 10
        app_module.reset_rate_limiter()


# ---------------------------------------------------------------------------
# 3. Guest Access Preserved & DB-Unavailable Fallback
# ---------------------------------------------------------------------------


def test_guest_routes_work_and_dashboard_redirects_when_db_down(client):
    with patch.object(app_module, "check_db_health", return_value={"status": "unavailable"}):
        ready = client.get("/health/ready")
        assert ready.status_code == 200
        body = ready.get_json()
        assert body["database_status"] == "unavailable"
        assert "postgresql" not in str(body).lower()
        assert "password" not in str(body).lower()

    assert client.get("/").status_code == 200
    assert client.get("/methodology").status_code == 200
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "rainfall": 550}).status_code == 200
    assert client.get("/dashboard").status_code == 302
    assert client.get("/api/v1/farms").status_code in (401, 503)


def test_signed_in_predict_handles_db_unavailable_honestly(db_client):
    _register_and_auth(db_client, "fallback@example.com")
    with patch(
        "app.session_scope",
        side_effect=OperationalError("INSERT", {}, Exception("db outage")),
    ):
        resp = db_client.post(
            "/predict",
            data={
                "crop_type": "rice",
                "soil_type": "clay",
                "district": "guntur",
                "acre": "2.0",
                "rainfall": "548.6",
                "temperature": "27.5",
                "soil_quality": "7.5",
            },
        )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "NOT saved" in body


# ---------------------------------------------------------------------------
# 4. Farm CRUD, Cross-User Isolation, Prediction & Numeric Persistence
# ---------------------------------------------------------------------------


def test_farm_crud_duplicate_and_cross_user_isolation(db_client):
    # User A registers & creates a farm
    _, csrf_a = _register_and_auth(db_client, "usera@example.com")
    created = db_client.post(
        "/api/v1/farms",
        json={
            "farm_name": "River Plot",
            "state": "Andhra Pradesh",
            "district": "guntur",
            "area_acres": 3.5,
            "soil_type": "clay",
        },
        headers=_headers(csrf_a),
    )
    assert created.status_code == 201
    farm_id = created.get_json()["farm"]["id"]

    # Duplicate farm name -> 409
    dup = db_client.post(
        "/api/v1/farms",
        json={
            "farm_name": "River Plot",
            "state": "Andhra Pradesh",
            "district": "guntur",
            "area_acres": 1.0,
            "soil_type": "loam",
        },
        headers=_headers(csrf_a),
    )
    assert dup.status_code == 409

    # User A persists a prediction via /predict
    pred_resp = db_client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "farm_id": farm_id,
            "district": "guntur",
            "acre": "2.0",
            "rainfall": "548.6",
            "temperature": "27.5",
            "soil_quality": "7.5",
            "selling_price_per_kg": "25.50",
            "cost_seed": "3000.25",
            "cost_labour": "8000",
        },
    )
    assert pred_resp.status_code == 200
    preds_a = db_client.get("/api/v1/predictions").get_json()["items"]
    assert len(preds_a) == 1
    pred_id = preds_a[0]["id"]

    # Verify DB stores NUMERIC Decimal precision and zero image columns
    with db_engine.session_scope() as session:
        fin = session.execute(select(FinancialEstimate)).scalar_one()
        assert isinstance(fin.selling_price, Decimal)
        assert fin.selling_price == Decimal("25.50")
        assert isinstance(fin.seed_cost, Decimal)
        assert fin.seed_cost == Decimal("3000.25")
        screen_cols = {c.name for c in DiseaseScreening.__table__.columns}
        assert not any("image" in c or "path" in c or "blob" in c for c in screen_cols)

    # Logout User A, login as User B -> MUST get 404 on User A's records
    db_client.post("/api/v1/auth/logout", headers=_headers(csrf_a))
    _, csrf_b = _register_and_auth(db_client, "userb@example.com")
    assert db_client.get(f"/api/v1/farms/{farm_id}").status_code == 404
    assert db_client.delete(f"/api/v1/farms/{farm_id}", headers=_headers(csrf_b)).status_code == 404
    assert db_client.get(f"/api/v1/predictions/{pred_id}").status_code == 404
    assert db_client.delete(f"/api/v1/predictions/{pred_id}", headers=_headers(csrf_b)).status_code == 404


# ---------------------------------------------------------------------------
# 5. Harvests (0 safe & Unit Guardrail), Feedback, Import, Export & Delete
# ---------------------------------------------------------------------------


def test_harvest_zero_yield_and_unit_mismatch_guardrail(db_client):
    _, csrf = _register_and_auth(db_client, "harvest@example.com")
    db_client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "district": "guntur",
            "acre": "1.0",
            "rainfall": "550",
            "temperature": "28",
            "soil_quality": "7",
        },
    )
    pred_id = db_client.get("/api/v1/predictions").get_json()["items"][0]["id"]

    # Record actual_yield = 0 (total crop loss) safely
    h_resp = db_client.post(
        "/api/v1/harvests",
        json={
            "prediction_id": pred_id,
            "crop_type": "rice",
            "actual_yield": 0,
            "measurement_unit": "kg/acre",
            "harvested_area": 1.0,
            "harvest_date": "2026-12-20",
            "notes": "Flood loss",
        },
        headers=_headers(csrf),
    )
    assert h_resp.status_code == 201
    assert float(h_resp.get_json()["harvest"]["actual_yield"]) == 0.0

    # Analytics must refuse invalid unit subtraction
    analytics = db_client.get("/api/v1/analytics").get_json()
    assert analytics["error_metrics_status"] == "unit_mismatch_or_unverified"


def test_feedback_validation_and_research_consent_default_false(db_client):
    _, csrf = _register_and_auth(db_client, "feedback@example.com")
    assert db_client.post(
        "/api/v1/feedback",
        json={"rating": 9, "feedback_text": "out of range"},
        headers=_headers(csrf),
    ).status_code == 400

    ok = db_client.post(
        "/api/v1/feedback",
        json={"rating": 4, "feedback_text": "Helpful tool"},
        headers=_headers(csrf),
    )
    assert ok.status_code == 201
    with db_engine.session_scope() as session:
        fb = session.execute(select(Feedback)).scalar_one()
        assert fb.consent_for_research is False


def test_guest_history_import_requires_explicit_consent(db_client):
    _, csrf = _register_and_auth(db_client, "import@example.com")
    entries = [{"crop_type": "rice", "soil_type": "clay", "rainfall": 550, "temperature": 28, "soil_quality": 7, "acre": 1.5}]

    assert db_client.post(
        "/api/v1/auth/import-guest",
        json={"entries": entries},
        headers=_headers(csrf),
    ).status_code == 400

    imported = db_client.post(
        "/api/v1/auth/import-guest",
        json={"consent": True, "entries": entries},
        headers=_headers(csrf),
    )
    assert imported.status_code == 201
    assert imported.get_json()["imported_count"] == 1


def test_export_json_and_formula_safe_csv(db_client):
    _, csrf = _register_and_auth(db_client, "export@example.com")
    farm_resp = db_client.post(
        "/api/v1/farms",
        json={
            "farm_name": "=SUM(A1:A2)",
            "state": "Andhra Pradesh",
            "district": "guntur",
            "area_acres": 2.0,
            "soil_type": "clay",
        },
        headers=_headers(csrf),
    )
    farm_id = farm_resp.get_json()["farm"]["id"]
    db_client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "farm_id": farm_id,
            "district": "guntur",
            "acre": "2.0",
            "rainfall": "550",
            "temperature": "28",
            "soil_quality": "7",
        },
    )
    json_exp = db_client.get("/api/v1/export?format=json")
    assert json_exp.status_code == 200
    assert json_exp.get_json()["farms"][0]["farm_name"] == "=SUM(A1:A2)"

    csv_exp = db_client.get("/api/v1/export?format=csv")
    assert csv_exp.status_code == 200
    csv_text = csv_exp.get_data(as_text=True)
    # Leading '=' formula injection must be neutralized with single quote
    assert "'=SUM(A1:A2)" in csv_text


def test_account_deletion_requires_password_and_cascades(db_client):
    _, csrf = _register_and_auth(db_client, "delete@example.com", password="DeleteMe#123")
    db_client.post(
        "/api/v1/farms",
        json={
            "farm_name": "Temp Farm",
            "state": "Telangana",
            "district": "guntur",
            "area_acres": 1.0,
            "soil_type": "loam",
        },
        headers=_headers(csrf),
    )

    # Wrong password -> 401
    bad = db_client.delete(
        "/api/v1/auth/me",
        json={"password": "WrongPassword!"},
        headers=_headers(csrf),
    )
    assert bad.status_code == 401

    # Correct password -> 200 & cascades all user rows
    ok = db_client.delete(
        "/api/v1/auth/me",
        json={"password": "DeleteMe#123"},
        headers=_headers(csrf),
    )
    assert ok.status_code == 200
    with db_engine.session_scope() as session:
        assert session.execute(select(User)).scalars().all() == []
        assert session.execute(select(Farm)).scalars().all() == []
        assert session.execute(select(UserSession)).scalars().all() == []


def test_transaction_rollback_on_error(db_env):
    user_id = uuid.uuid4()
    with pytest.raises(IntegrityError):
        with db_engine.session_scope() as session:
            session.add(
                User(
                    id=user_id,
                    full_name="Rollback Test",
                    email="rollback@example.com",
                    password_hash="fakehash",
                    preferred_language="en",
                    role="user",
                    is_active=True,
                )
            )
            session.flush()
            # Duplicate email inside same transaction forces rollback
            session.add(
                User(
                    id=uuid.uuid4(),
                    full_name="Rollback Dup",
                    email="rollback@example.com",
                    password_hash="fakehash",
                    preferred_language="en",
                    role="user",
                    is_active=True,
                )
            )
    with db_engine.session_scope() as session:
        assert session.execute(
            select(User).where(User.email == "rollback@example.com")
        ).scalars().all() == []


@pytest.mark.parametrize(
    "unsafe_url",
    [
        "postgresql+psycopg://user:secret@ep-cool-pooler.us-east-1.aws.neon.tech:5432/csa_test_db",
        "postgresql+psycopg://user:secret@render-internal.example.com:5432/crop_solution_staging",
        "postgresql+psycopg://user:secret@localhost:5432/crop_solution_db",
        "postgresql+psycopg://user:secret@localhost:5432/crop_solution_prod",
        "postgresql+psycopg://user:secret@localhost:5432/crop_solution_staging",
        "postgresql+psycopg://user:secret@127.0.0.1:5432/crop_solution_test_prod",
    ],
)
def test_destructive_db_guard_rejects_protected_or_remote_urls(unsafe_url):
    from tests.conftest import validate_disposable_test_db_url

    with pytest.raises(RuntimeError) as exc_info:
        validate_disposable_test_db_url(unsafe_url, allow_destructive=True)
    # Never echo credentials inside safety errors
    assert "secret" not in str(exc_info.value)


def test_destructive_db_guard_requires_explicit_flag():
    from tests.conftest import validate_disposable_test_db_url

    with pytest.raises(RuntimeError, match="ALLOW_DESTRUCTIVE_DB_TESTS"):
        validate_disposable_test_db_url(
            "postgresql+psycopg://csa_test:pw@localhost:5432/csa_test_db",
            allow_destructive=False,
        )


def test_destructive_db_guard_allows_disposable_local_ci_test_db():
    from tests.conftest import validate_disposable_test_db_url

    # Must not raise for explicit disposable local/CI test database with opt-in flag
    validate_disposable_test_db_url(
        "postgresql+psycopg://csa_test:pw@localhost:5432/csa_test_db",
        allow_destructive=True,
    )
    validate_disposable_test_db_url("sqlite:///:memory:", allow_destructive=False)


def test_conftest_has_no_metadata_drop_all():
    conftest_text = (PROJECT_ROOT / "tests" / "conftest.py").read_text(encoding="utf-8")
    assert "Base.metadata.drop_all" not in conftest_text

