"""
Authentication Blueprint (HTML forms + /api/v1/auth/* JSON endpoints).
Login is strictly optional — guests retain full access to the v4.0 analyzer.
"""

from decimal import Decimal
import logging
from typing import Any, Dict, Optional
from urllib.parse import urlparse

from flask import (
    Blueprint,
    current_app,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from werkzeug.exceptions import BadRequest

from db.engine import is_db_configured, session_scope
from db.models import User, YieldPrediction
from services.analytics_service import to_decimal
from services.auth_service import (
    AuthError,
    SESSION_COOKIE_NAME,
    authenticate_user,
    clear_session_cookie,
    create_user_session,
    derive_csrf_token,
    get_csrf_token,
    register_user,
    revoke_session,
    serialize_user,
    set_session_cookie,
    validate_full_name,
    validate_language,
    verify_password,
    verify_request_csrf,
)

logger = logging.getLogger("CropSolutionAssistance.AuthRoutes")

auth_bp = Blueprint("auth", __name__)


def _safe_next_url(raw_next: Optional[str], fallback: str = "/dashboard") -> str:
    """Allows only local relative redirects to prevent open-redirect vulnerabilities."""
    if not raw_next or not isinstance(raw_next, str):
        return fallback
    raw_next = raw_next.strip()
    parsed = urlparse(raw_next)
    if parsed.scheme or parsed.netloc or not raw_next.startswith("/") or raw_next.startswith("//"):
        return fallback
    return raw_next


def _parse_json_object():
    if not request.is_json:
        return None, (jsonify({"success": False, "error": "JSON request body is required."}), 400)
    try:
        data = request.get_json(silent=False)
    except (BadRequest, ValueError):
        return None, (jsonify({"success": False, "error": "Malformed JSON request body."}), 400)
    if not isinstance(data, dict):
        return None, (jsonify({"success": False, "error": "JSON body must be an object."}), 400)
    return data, None


def _db_unavailable_json():
    return jsonify({
        "success": False,
        "error": "Account database is temporarily unavailable. Guest analysis remains available.",
    }), 503


# ---------------------------------------------------------------------------
# HTML Auth Views (optional sign-in / register / logout)
# ---------------------------------------------------------------------------

@auth_bp.route("/login", methods=["GET", "POST"])
def login_page():
    app_version = current_app.config.get("APP_VERSION", "4.1.0")
    next_url = _safe_next_url(request.values.get("next"), "/dashboard")

    if g.get("current_user") and request.method == "GET":
        return redirect(next_url)

    error = None
    notice = None
    if request.args.get("notice") == "auth_required":
        notice = "Please sign in to access your personal dashboard and saved farm records."
    elif request.args.get("notice") == "deleted":
        notice = "Your account and associated records have been permanently deleted."

    if request.method == "POST":
        if not verify_request_csrf():
            return render_template(
                "auth_login.html",
                error="Invalid or expired security token. Please try again.",
                notice=None,
                next_url=next_url,
                csrf_token=get_csrf_token(),
                app_version=app_version,
                db_configured=is_db_configured(),
            ), 403

        if not is_db_configured():
            return render_template(
                "auth_login.html",
                error="Account database is not configured. You can continue using the analyzer as a guest.",
                notice=None,
                next_url=next_url,
                csrf_token=get_csrf_token(),
                app_version=app_version,
                db_configured=False,
            ), 503

        email = request.form.get("email", "")
        password = request.form.get("password", "")
        try:
            with session_scope() as db:
                user = authenticate_user(db, email=email, password=password)
                if user is None:
                    error = "Invalid email or password."
                else:
                    raw_token, _ = create_user_session(db, user.id)
                    resp = redirect(next_url)
                    set_session_cookie(resp, raw_token)
                    return resp
        except SQLAlchemyError:
            logger.warning("Login failed due to database error.")
            return render_template(
                "auth_login.html",
                error="Database is temporarily unavailable. Guest analysis still works.",
                notice=None,
                next_url=next_url,
                csrf_token=get_csrf_token(),
                app_version=app_version,
                db_configured=True,
            ), 503

    return render_template(
        "auth_login.html",
        error=error,
        notice=notice,
        next_url=next_url,
        csrf_token=get_csrf_token(),
        app_version=app_version,
        db_configured=is_db_configured(),
    ), (401 if error else 200)


@auth_bp.route("/register", methods=["GET", "POST"])
def register_page():
    app_version = current_app.config.get("APP_VERSION", "4.1.0")
    next_url = _safe_next_url(request.values.get("next"), "/dashboard")

    if g.get("current_user") and request.method == "GET":
        return redirect(next_url)

    error = None
    status_code = 200
    if request.method == "POST":
        if not verify_request_csrf():
            return render_template(
                "auth_register.html",
                error="Invalid or expired security token. Please try again.",
                next_url=next_url,
                csrf_token=get_csrf_token(),
                app_version=app_version,
                db_configured=is_db_configured(),
            ), 403

        if not is_db_configured():
            return render_template(
                "auth_register.html",
                error="Account database is not configured. Guest analysis remains available.",
                next_url=next_url,
                csrf_token=get_csrf_token(),
                app_version=app_version,
                db_configured=False,
            ), 503

        try:
            with session_scope() as db:
                user = register_user(
                    db,
                    full_name=request.form.get("full_name", ""),
                    email=request.form.get("email", ""),
                    password=request.form.get("password", ""),
                    preferred_language=request.form.get("preferred_language", "en"),
                )
                raw_token, _ = create_user_session(db, user.id)
                resp = redirect(next_url)
                set_session_cookie(resp, raw_token)
                return resp
        except AuthError as exc:
            error = exc.message
            status_code = exc.status_code
        except IntegrityError:
            error = "An account with this email already exists."
            status_code = 409
        except SQLAlchemyError:
            logger.warning("Registration failed due to database error.")
            error = "Database is temporarily unavailable. Guest analysis still works."
            status_code = 503

    return render_template(
        "auth_register.html",
        error=error,
        next_url=next_url,
        csrf_token=get_csrf_token(),
        app_version=app_version,
        db_configured=is_db_configured(),
    ), status_code


@auth_bp.route("/logout", methods=["POST"])
def logout_page():
    if g.get("current_user") and not verify_request_csrf():
        return render_template(
            "error.html",
            code=403,
            title_en="Security Verification Failed",
            title_te="భద్రతా తనిఖీ విఫలమైంది",
            message_en="Invalid or missing CSRF token. Please refresh and try again.",
            message_te="చెల్లని భద్రతా టోకెన్. దయచేసి పేజీని రిఫ్రెష్ చేసి మళ్ళీ ప్రయత్నించండి.",
            app_version=current_app.config.get("APP_VERSION", "4.1.0"),
        ), 403

    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_token and is_db_configured():
        try:
            with session_scope() as db:
                revoke_session(db, raw_token)
        except SQLAlchemyError:
            logger.warning("Logout revocation skipped due to DB error.")

    resp = redirect(url_for("home"))
    clear_session_cookie(resp)
    return resp


# ---------------------------------------------------------------------------
# JSON Auth API (/api/v1/auth/*)
# ---------------------------------------------------------------------------

@auth_bp.route("/api/v1/auth/register", methods=["POST"])
def api_register():
    if not is_db_configured():
        return _db_unavailable_json()

    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    try:
        with session_scope() as db:
            user = register_user(
                db,
                full_name=data.get("full_name", ""),
                email=data.get("email", ""),
                password=data.get("password", ""),
                preferred_language=data.get("preferred_language", "en"),
            )
            raw_token, _ = create_user_session(db, user.id)
            user_data = serialize_user(user)
    except AuthError as exc:
        return jsonify({"success": False, "error": exc.message}), exc.status_code
    except IntegrityError:
        return jsonify({"success": False, "error": "An account with this email already exists."}), 409
    except SQLAlchemyError:
        logger.warning("API register failed due to DB error.")
        return _db_unavailable_json()

    resp = jsonify({
        "success": True,
        "user": user_data,
        "csrf_token": derive_csrf_token(raw_token),
    })
    resp.status_code = 201
    set_session_cookie(resp, raw_token)
    return resp


@auth_bp.route("/api/v1/auth/login", methods=["POST"])
def api_login():
    if not is_db_configured():
        return _db_unavailable_json()

    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    try:
        with session_scope() as db:
            user = authenticate_user(
                db,
                email=data.get("email", ""),
                password=data.get("password", ""),
            )
            if user is None:
                return jsonify({"success": False, "error": "Invalid email or password."}), 401
            raw_token, _ = create_user_session(db, user.id)
            user_data = serialize_user(user)
    except SQLAlchemyError:
        logger.warning("API login failed due to DB error.")
        return _db_unavailable_json()

    resp = jsonify({
        "success": True,
        "user": user_data,
        "csrf_token": derive_csrf_token(raw_token),
    })
    set_session_cookie(resp, raw_token)
    return resp


@auth_bp.route("/api/v1/auth/logout", methods=["POST"])
def api_logout():
    if g.get("current_user") and not verify_request_csrf():
        return jsonify({"success": False, "error": "Invalid or missing CSRF token."}), 403

    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if raw_token and is_db_configured():
        try:
            with session_scope() as db:
                revoke_session(db, raw_token)
        except SQLAlchemyError:
            logger.warning("API logout revocation skipped due to DB error.")

    resp = jsonify({"success": True, "message": "Signed out."})
    clear_session_cookie(resp)
    return resp


@auth_bp.route("/api/v1/auth/me", methods=["GET"])
def api_me_get():
    if not g.get("current_user"):
        return jsonify({"success": False, "error": "Authentication required."}), 401
    return jsonify({
        "success": True,
        "user": g.current_user,
        "csrf_token": get_csrf_token(),
    })


@auth_bp.route("/api/v1/auth/me", methods=["PATCH"])
def api_me_patch():
    if not g.get("current_user"):
        return jsonify({"success": False, "error": "Authentication required."}), 401
    if not verify_request_csrf():
        return jsonify({"success": False, "error": "Invalid or missing CSRF token."}), 403
    if not is_db_configured():
        return _db_unavailable_json()

    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    try:
        with session_scope() as db:
            user = db.execute(select(User).where(User.id == g.current_user_id)).scalar_one_or_none()
            if user is None:
                return jsonify({"success": False, "error": "User not found."}), 404
            if "full_name" in data:
                user.full_name = validate_full_name(data["full_name"])
            if "preferred_language" in data:
                user.preferred_language = validate_language(data["preferred_language"])
            db.flush()
            updated = serialize_user(user)
    except AuthError as exc:
        return jsonify({"success": False, "error": exc.message}), exc.status_code
    except SQLAlchemyError:
        logger.warning("Profile update failed due to DB error.")
        return _db_unavailable_json()

    return jsonify({"success": True, "user": updated})


@auth_bp.route("/api/v1/auth/me", methods=["DELETE"])
def api_me_delete():
    if not g.get("current_user"):
        return jsonify({"success": False, "error": "Authentication required."}), 401
    if not verify_request_csrf():
        return jsonify({"success": False, "error": "Invalid or missing CSRF token."}), 403
    if not is_db_configured():
        return _db_unavailable_json()

    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    password = data.get("password", "")
    if not isinstance(password, str) or not password:
        return jsonify({"success": False, "error": "Password confirmation is required."}), 400

    try:
        with session_scope() as db:
            user = db.execute(select(User).where(User.id == g.current_user_id)).scalar_one_or_none()
            if user is None:
                return jsonify({"success": False, "error": "User not found."}), 404
            if not verify_password(password, user.password_hash):
                return jsonify({"success": False, "error": "Incorrect password."}), 401
            db.delete(user)
            db.flush()
    except SQLAlchemyError:
        logger.warning("Account deletion failed due to DB error.")
        return _db_unavailable_json()

    resp = jsonify({"success": True, "message": "Account permanently deleted."})
    clear_session_cookie(resp)
    return resp


@auth_bp.route("/api/v1/auth/import-guest", methods=["POST"])
def api_import_guest():
    """
    Explicit opt-in import of guest localStorage history entries.
    Requires `"consent": true`; never imports silently!
    """
    if not g.get("current_user"):
        return jsonify({"success": False, "error": "Authentication required."}), 401
    if not verify_request_csrf():
        return jsonify({"success": False, "error": "Invalid or missing CSRF token."}), 403
    if not is_db_configured():
        return _db_unavailable_json()

    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    if data.get("consent") is not True:
        return jsonify({
            "success": False,
            "error": "Explicit consent (consent: true) is required to import guest history.",
        }), 400

    entries = data.get("entries")
    if not isinstance(entries, list):
        return jsonify({"success": False, "error": "'entries' must be a list."}), 400
    if len(entries) > 100:
        return jsonify({"success": False, "error": "Maximum 100 guest entries per import."}), 400

    imported = 0
    skipped = 0
    try:
        with session_scope() as db:
            for item in entries:
                if not isinstance(item, dict):
                    skipped += 1
                    continue
                crop = str(item.get("crop_type") or item.get("crop") or "").strip().lower()[:60]
                soil = str(item.get("soil_type") or item.get("soil") or "").strip().lower()[:40]
                if not crop or not soil:
                    skipped += 1
                    continue

                d_rain, err_r = to_decimal(
                    item.get("rainfall", 0), "rainfall", Decimal("0"), Decimal("4000"), "0.0001"
                )
                d_temp, err_t = to_decimal(
                    item.get("temperature", 28), "temperature", Decimal("0"), Decimal("55"), "0.0001"
                )
                d_sq, err_s = to_decimal(
                    item.get("soil_quality", 6.5), "soil_quality", Decimal("1"), Decimal("10"), "0.01"
                )
                d_acre, err_a = to_decimal(
                    item.get("acre", 1), "acre", Decimal("0.1"), Decimal("1000"), "0.0001"
                )
                if any((err_r, err_t, err_s, err_a)):
                    skipped += 1
                    continue

                raw_y = item.get("yield_value")
                if raw_y is None:
                    raw_y = item.get("yield_per_acre")
                d_pred, err_p = to_decimal(raw_y, "predicted_yield", quant="0.0001")
                if err_p:
                    d_pred = None
                d_total, err_tot = to_decimal(item.get("total_yield"), "total_yield", quant="0.0001")
                if err_tot:
                    d_total = None

                mode = str(item.get("mode") or ("ml_model" if d_pred is not None else "unsupported_category"))
                if mode not in ("ml_model", "unsupported_category", "model_unavailable"):
                    mode = "unsupported_category"

                db.add(
                    YieldPrediction(
                        user_id=g.current_user_id,
                        crop_type=crop,
                        soil_type=soil,
                        rainfall=d_rain if d_rain is not None else Decimal("0.0000"),
                        temperature=d_temp if d_temp is not None else Decimal("28.0000"),
                        soil_quality=d_sq if d_sq is not None else Decimal("6.50"),
                        area_acres=d_acre if d_acre is not None else Decimal("1.0000"),
                        predicted_yield=d_pred,
                        total_yield=d_total,
                        yield_unit=str(item.get("yield_unit_label") or "yield units (unverified)")[:64],
                        units_verified=bool(item.get("units_verified", False)),
                        prediction_mode=mode,
                        input_sources={"origin": "guest_local_storage_import"},
                        domain_warnings=[],
                    )
                )
                imported += 1
            db.flush()
    except SQLAlchemyError:
        logger.warning("Guest import failed due to DB error.")
        return _db_unavailable_json()

    return jsonify({
        "success": True,
        "imported_count": imported,
        "skipped_count": skipped,
    }), 201
