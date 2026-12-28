"""
Authenticated HTML Dashboard Blueprint
(`/dashboard`, `/farms`, `/history`, `/harvests`, `/profile`).
Guests are redirected cleanly to `/login?next=<path>&notice=auth_required`.
"""

from datetime import datetime, timezone
import logging

from flask import Blueprint, current_app, g, redirect, render_template, request, url_for
from sqlalchemy import desc, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import joinedload

from db.engine import is_db_configured, session_scope
from db.models import ActualHarvest, Farm, YieldPrediction
from services.analytics_service import (
    build_analytics_summary,
    build_dashboard_summary,
    serialize_farm,
    serialize_harvest,
    serialize_prediction,
)
from utils.weather import DISTRICT_COORDINATES

logger = logging.getLogger("CropSolutionAssistance.Dashboard")

dashboard_bp = Blueprint("dashboard", __name__)


def _redirect_if_guest(path: str):
    if not g.get("current_user") or g.get("current_user_id") is None:
        return redirect(url_for("auth.login_page", next=path, notice="auth_required"))
    return None


def _db_error_page(message: str):
    return render_template(
        "error.html",
        code=503,
        title_en="Database Temporarily Unavailable",
        title_te="డేటాబేస్ తాత్కాలికంగా అందుబాటులో లేదు",
        message_en=message,
        message_te="డేటాబేస్ తాత్కాలికంగా అందుబాటులో లేదు. మీరు అతిథిగా విశ్లేషణ కొనసాగించవచ్చు.",
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    ), 503


@dashboard_bp.route("/dashboard")
def dashboard_home():
    redir = _redirect_if_guest("/dashboard")
    if redir:
        return redir
    if not is_db_configured():
        return _db_error_page("Account database is not configured. Guest analysis remains available.")

    try:
        with session_scope() as db:
            summary = build_dashboard_summary(db, g.current_user_id)
            analytics = build_analytics_summary(db, g.current_user_id)
            farms = (
                db.execute(
                    select(Farm)
                    .where(Farm.user_id == g.current_user_id)
                    .order_by(desc(Farm.created_at))
                )
                .scalars()
                .all()
            )
            farms_list = [serialize_farm(f) for f in farms]
    except SQLAlchemyError:
        logger.warning("dashboard_home DB error")
        return _db_error_page("Could not load your saved dashboard right now. Guest analysis still works.")

    return render_template(
        "dashboard.html",
        dashboard=summary,
        analytics=analytics,
        farms=farms_list,
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    )


@dashboard_bp.route("/farms")
def farms_page():
    redir = _redirect_if_guest("/farms")
    if redir:
        return redir
    if not is_db_configured():
        return _db_error_page("Account database is not configured. Guest analysis remains available.")

    try:
        with session_scope() as db:
            farms = (
                db.execute(
                    select(Farm)
                    .where(Farm.user_id == g.current_user_id)
                    .order_by(desc(Farm.created_at))
                )
                .scalars()
                .all()
            )
            farms_list = [serialize_farm(f) for f in farms]
    except SQLAlchemyError:
        logger.warning("farms_page DB error")
        return _db_error_page("Could not load your farms right now.")

    return render_template(
        "farms.html",
        farms=farms_list,
        soils=current_app.config.get("SOIL_CATALOG", {}),
        districts=DISTRICT_COORDINATES,
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    )


@dashboard_bp.route("/history")
def history_page():
    redir = _redirect_if_guest("/history")
    if redir:
        return redir
    if not is_db_configured():
        return _db_error_page("Account database is not configured. Guest analysis remains available.")

    try:
        page = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page = 1
    per_page = 15
    crop_filter = (request.args.get("crop_type") or "").strip().lower()
    q_filter = (request.args.get("q") or "").strip().lower()
    date_from = (request.args.get("date_from") or "").strip()
    date_to = (request.args.get("date_to") or "").strip()

    conditions = [YieldPrediction.user_id == g.current_user_id]
    if crop_filter:
        conditions.append(YieldPrediction.crop_type == crop_filter)
    if q_filter:
        pat = f"%{q_filter}%"
        conditions.append(
            (func.lower(YieldPrediction.crop_type).like(pat))
            | (func.lower(YieldPrediction.soil_type).like(pat))
        )
    if date_from:
        try:
            d = datetime.strptime(date_from[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
            conditions.append(YieldPrediction.created_at >= d)
        except ValueError:
            date_from = ""
    if date_to:
        try:
            d = datetime.strptime(date_to[:10], "%Y-%m-%d").replace(
                hour=23, minute=59, second=59, tzinfo=timezone.utc
            )
            conditions.append(YieldPrediction.created_at <= d)
        except ValueError:
            date_to = ""

    try:
        with session_scope() as db:
            total = db.execute(
                select(func.count(YieldPrediction.id)).where(*conditions)
            ).scalar_one()
            rows = (
                db.execute(
                    select(YieldPrediction)
                    .options(joinedload(YieldPrediction.farm), joinedload(YieldPrediction.model_version))
                    .where(*conditions)
                    .order_by(desc(YieldPrediction.created_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            items = [serialize_prediction(p) for p in rows]
    except SQLAlchemyError:
        logger.warning("history_page DB error")
        return _db_error_page("Could not load your saved history right now.")

    total_pages = max(1, (int(total) + per_page - 1) // per_page)
    return render_template(
        "history.html",
        predictions=items,
        filters={"crop_type": crop_filter, "q": q_filter, "date_from": date_from, "date_to": date_to},
        pagination={"page": page, "per_page": per_page, "total": int(total), "total_pages": total_pages},
        crops=current_app.config.get("CROP_CATALOG", {}),
        soils=current_app.config.get("SOIL_CATALOG", {}),
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    )


@dashboard_bp.route("/harvests")
def harvests_page():
    redir = _redirect_if_guest("/harvests")
    if redir:
        return redir
    if not is_db_configured():
        return _db_error_page("Account database is not configured. Guest analysis remains available.")

    try:
        with session_scope() as db:
            harvests = (
                db.execute(
                    select(ActualHarvest)
                    .options(joinedload(ActualHarvest.farm))
                    .where(ActualHarvest.user_id == g.current_user_id)
                    .order_by(desc(ActualHarvest.harvest_date), desc(ActualHarvest.created_at))
                )
                .scalars()
                .all()
            )
            farms = (
                db.execute(
                    select(Farm)
                    .where(Farm.user_id == g.current_user_id)
                    .order_by(desc(Farm.created_at))
                )
                .scalars()
                .all()
            )
            predictions = (
                db.execute(
                    select(YieldPrediction)
                    .options(joinedload(YieldPrediction.farm), joinedload(YieldPrediction.model_version))
                    .where(YieldPrediction.user_id == g.current_user_id)
                    .order_by(desc(YieldPrediction.created_at))
                    .limit(50)
                )
                .scalars()
                .all()
            )
            analytics = build_analytics_summary(db, g.current_user_id)
            harvests_list = [serialize_harvest(h) for h in harvests]
            farms_list = [serialize_farm(f) for f in farms]
            preds_list = [serialize_prediction(p) for p in predictions]
    except SQLAlchemyError:
        logger.warning("harvests_page DB error")
        return _db_error_page("Could not load harvest records right now.")

    return render_template(
        "harvests.html",
        harvests=harvests_list,
        farms=farms_list,
        predictions=preds_list,
        analytics=analytics,
        crops=current_app.config.get("CROP_CATALOG", {}),
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    )


@dashboard_bp.route("/profile")
def profile_page():
    redir = _redirect_if_guest("/profile")
    if redir:
        return redir
    return render_template(
        "profile.html",
        user=g.current_user,
        app_version=current_app.config.get("APP_VERSION", "4.1.0"),
    )
