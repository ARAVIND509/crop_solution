"""
Authentication, Password Hashing, Server-Managed Sessions & CSRF Service
for Crop Solution Assistance v4.1.

Security guarantees:
- Passwords hashed with bcrypt (cost 12, unique per-user salt). Never logged or returned.
- Session tokens are CSPRNG (32 bytes); ONLY their SHA-256 hex digest (CHAR(64))
  is stored in PostgreSQL `user_sessions`.
- Session cookie (`csa_session`) is HttpOnly, SameSite=Lax, and Secure when configured.
- CSRF tokens are HMAC-SHA256 bound to the active session (or signed Flask anon cookie
  for login/register forms) and verified with `hmac.compare_digest`.
- Zero authentication tokens are ever exposed to `localStorage`.
"""

from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import logging
import os
import re
import secrets
from typing import Any, Dict, Optional, Tuple
import uuid

import bcrypt
from flask import Response, current_app, g, request, session as flask_session
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from db.engine import is_db_configured, session_scope
from db.models import User, UserSession

logger = logging.getLogger("CropSolutionAssistance.Auth")

SESSION_COOKIE_NAME = "csa_session"
SESSION_TTL_HOURS = 24 * 7  # 7 days
SESSION_TTL_SECONDS = SESSION_TTL_HOURS * 3600
BCRYPT_ROUNDS = 12
MIN_PASSWORD_LEN = 8
MAX_PASSWORD_BYTES = 72
ALLOWED_LANGUAGES = ("en", "te")

_EMAIL_RE = re.compile(r"^[a-z0-9._%+\-]+@[a-z0-9.\-]+\.[a-z]{2,}$")


class AuthError(Exception):
    """Base authentication/validation error carrying an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class DuplicateEmailError(AuthError):
    def __init__(self, message: str = "An account with this email already exists."):
        super().__init__(message, status_code=409)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def normalize_email(raw_email: Any) -> str:
    if not isinstance(raw_email, str):
        raise AuthError("A valid email address is required.", 400)
    email = raw_email.strip().lower()
    if len(email) > 255 or not _EMAIL_RE.match(email):
        raise AuthError("Please enter a valid email address.", 400)
    return email


def validate_full_name(raw_name: Any) -> str:
    if not isinstance(raw_name, str):
        raise AuthError("Full name is required.", 400)
    name = raw_name.strip()
    if len(name) < 2 or len(name) > 120:
        raise AuthError("Full name must be between 2 and 120 characters.", 400)
    return name


def validate_language(raw_lang: Any, default: str = "en") -> str:
    if raw_lang is None or (isinstance(raw_lang, str) and not raw_lang.strip()):
        return default
    if not isinstance(raw_lang, str):
        raise AuthError("Preferred language must be 'en' or 'te'.", 400)
    lang = raw_lang.strip().lower()
    if lang not in ALLOWED_LANGUAGES:
        raise AuthError("Preferred language must be 'en' or 'te'.", 400)
    return lang


def validate_password(raw_password: Any) -> str:
    if not isinstance(raw_password, str):
        raise AuthError("Password is required.", 400)
    if len(raw_password) < MIN_PASSWORD_LEN:
        raise AuthError(f"Password must be at least {MIN_PASSWORD_LEN} characters.", 400)
    if len(raw_password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise AuthError(f"Password must not exceed {MAX_PASSWORD_BYTES} bytes.", 400)
    return raw_password


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=BCRYPT_ROUNDS)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, stored_hash: str) -> bool:
    if not plain_password or not stored_hash:
        return False
    encoded = plain_password.encode("utf-8")
    if len(encoded) > MAX_PASSWORD_BYTES:
        return False
    try:
        return bcrypt.checkpw(encoded, stored_hash.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def generate_session_token() -> str:
    return secrets.token_urlsafe(32)


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def derive_csrf_token(raw_session_token: str) -> str:
    secret = str(current_app.config.get("SECRET_KEY", "")).encode("utf-8")
    token_hash = hash_session_token(raw_session_token)
    return hmac.new(secret, f"csrf:{token_hash}".encode("utf-8"), hashlib.sha256).hexdigest()


def get_csrf_token() -> str:
    """
    Returns the active session-bound CSRF token for signed-in users,
    or an anonymous Flask-session CSRF token for guest login/register forms.
    """
    raw_token = getattr(g, "current_session_token", None)
    if raw_token:
        return derive_csrf_token(raw_token)
    existing = flask_session.get("anon_csrf")
    if not existing or not isinstance(existing, str):
        existing = secrets.token_hex(32)
        flask_session["anon_csrf"] = existing
    return existing


def verify_csrf_token(candidate: Optional[str]) -> bool:
    if not candidate or not isinstance(candidate, str):
        return False
    raw_token = getattr(g, "current_session_token", None)
    if raw_token:
        expected = derive_csrf_token(raw_token)
        return hmac.compare_digest(candidate.strip(), expected)
    anon_expected = flask_session.get("anon_csrf")
    if not anon_expected or not isinstance(anon_expected, str):
        return False
    return hmac.compare_digest(candidate.strip(), anon_expected)


def extract_request_csrf_token() -> Optional[str]:
    header_tok = request.headers.get("X-CSRF-Token")
    if header_tok and header_tok.strip():
        return header_tok.strip()
    if request.form:
        form_tok = request.form.get("csrf_token")
        if form_tok and form_tok.strip():
            return form_tok.strip()
    return None


def verify_request_csrf() -> bool:
    return verify_csrf_token(extract_request_csrf_token())


def _is_cookie_secure() -> bool:
    cfg = current_app.config.get("SESSION_COOKIE_SECURE")
    if cfg is not None:
        return bool(cfg)
    raw = os.environ.get("SESSION_COOKIE_SECURE")
    if raw is not None:
        return raw.strip().lower() in ("1", "true", "yes", "on")
    if current_app.testing or current_app.debug:
        return False
    return True


def set_session_cookie(response: Response, raw_token: str) -> Response:
    response.set_cookie(
        SESSION_COOKIE_NAME,
        raw_token,
        max_age=SESSION_TTL_SECONDS,
        httponly=True,
        samesite="Lax",
        secure=_is_cookie_secure(),
        path="/",
    )
    return response


def clear_session_cookie(response: Response) -> Response:
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="Lax",
        secure=_is_cookie_secure(),
    )
    return response


def register_user(
    db: Session,
    full_name: str,
    email: str,
    password: str,
    preferred_language: str = "en",
) -> User:
    clean_name = validate_full_name(full_name)
    clean_email = normalize_email(email)
    clean_password = validate_password(password)
    clean_lang = validate_language(preferred_language, default="en")

    existing = db.execute(select(User.id).where(User.email == clean_email)).scalar_one_or_none()
    if existing is not None:
        raise DuplicateEmailError()

    user = User(
        full_name=clean_name,
        email=clean_email,
        password_hash=hash_password(clean_password),
        preferred_language=clean_lang,
        role="user",
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user


def authenticate_user(db: Session, email: str, password: str) -> Optional[User]:
    try:
        clean_email = normalize_email(email)
    except AuthError:
        return None
    if not isinstance(password, str) or not password:
        return None

    user = db.execute(select(User).where(User.email == clean_email)).scalar_one_or_none()
    if user is None or not user.is_active:
        return None
    if not verify_password(password, user.password_hash):
        return None

    user.last_login = _utcnow()
    db.flush()
    return user


def create_user_session(
    db: Session,
    user_id: uuid.UUID,
    ttl_hours: int = SESSION_TTL_HOURS,
) -> Tuple[str, UserSession]:
    raw_token = generate_session_token()
    token_hash = hash_session_token(raw_token)
    now = _utcnow()
    sess = UserSession(
        user_id=user_id,
        session_token_hash=token_hash,
        created_at=now,
        expires_at=now + timedelta(hours=ttl_hours),
    )
    db.add(sess)
    db.flush()
    return raw_token, sess


def revoke_session(db: Session, raw_token: Optional[str]) -> bool:
    if not raw_token or not isinstance(raw_token, str):
        return False
    token_hash = hash_session_token(raw_token)
    sess = db.execute(
        select(UserSession).where(UserSession.session_token_hash == token_hash)
    ).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None:
        return False
    sess.revoked_at = _utcnow()
    db.flush()
    return True


def serialize_user(user: User) -> Dict[str, Any]:
    return {
        "id": str(user.id),
        "full_name": user.full_name,
        "email": user.email,
        "preferred_language": user.preferred_language,
        "role": user.role,
        "is_active": bool(user.is_active),
        "created_at": user.created_at.isoformat() if user.created_at else None,
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


def load_current_user_into_g() -> Optional[Dict[str, Any]]:
    """
    Loads the authenticated user snapshot into Flask `g` for the current request.
    Gracefully leaves `g.current_user = None` if unauthenticated or DB unavailable.
    Never raises during guest requests!
    """
    g.current_user = None
    g.current_user_id = None
    g.current_session_token = None

    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token or not is_db_configured():
        return None

    token_hash = hash_session_token(raw_token)
    now = _utcnow()
    try:
        with session_scope() as db:
            stmt = (
                select(UserSession)
                .options(joinedload(UserSession.user))
                .where(UserSession.session_token_hash == token_hash)
            )
            sess = db.execute(stmt).scalar_one_or_none()
            if sess is None or sess.revoked_at is not None:
                return None
            expires_at = _ensure_utc(sess.expires_at)
            if expires_at is None or expires_at <= now:
                return None
            user = sess.user
            if user is None or not user.is_active:
                return None
            snapshot = serialize_user(user)
            g.current_user = snapshot
            g.current_user_id = user.id
            g.current_session_token = raw_token
            return snapshot
    except Exception as exc:
        logger.warning("Session lookup unavailable (graceful guest fallback): %s", type(exc).__name__)
        return None
