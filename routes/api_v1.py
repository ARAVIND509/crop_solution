"""
Versioned Authenticated REST API Blueprint (/api/v1/*)
for Crop Solution Assistance v4.1.

Security & Integrity:
- All endpoints require authentication (`401` if guest).
- All mutating endpoints (`POST`/`PATCH`/`DELETE`) verify CSRF (`403` if invalid).
- Strict `user_id` ownership scoping on every read/update/delete (`404` for other users' IDs).
- Exact Decimal/NUMERIC arithmetic, NaN/Infinity rejection (`400`), pagination (`per_page <= 100`).
- Zero N+1 queries (uses joinedload / SQL aggregates).
- Formula-injection-safe CSV export.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
import logging
from typing import Any, Optional, Tuple
import uuid

from flask import Blueprint, Response, g, jsonify, request
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import joinedload
from werkzeug.exceptions import BadRequest

from db.engine import is_db_configured, session_scope
from db.models import (
    ActualHarvest,
    DiseaseScreening,
    Farm,
    Feedback,
    FinancialEstimate,
    WeatherHistory,
    YieldPrediction,
)
from services.analytics_service import (
    build_analytics_summary,
    build_dashboard_summary,
    build_predictions_csv,
    build_user_export_payload,
    serialize_farm,
    serialize_financial,
    serialize_harvest,
    serialize_prediction,
    serialize_screening,
    serialize_weather_row,
    to_decimal,
)
from services.auth_service import verify_request_csrf

logger = logging.getLogger("CropSolutionAssistance.APIv1")

api_v1_bp = Blueprint("api_v1", __name__, url_prefix="/api/v1")

ALLOWED_HARVEST_STATUSES = ("user_reported", "agronomist_verified", "rejected")


def _db_unavailable():
    return jsonify({
        "success": False,
        "error": "Database is temporarily unavailable. Please try again later.",
    }), 503


def _require_auth_and_csrf(mutating: bool = False):
    if not g.get("current_user") or g.get("current_user_id") is None:
        return jsonify({"success": False, "error": "Authentication required."}), 401
    if mutating and not verify_request_csrf():
        return jsonify({"success": False, "error": "Invalid or missing CSRF token."}), 403
    if not is_db_configured():
        return _db_unavailable()
    return None


def _parse_uuid(raw_id: str) -> Optional[uuid.UUID]:
    try:
        return uuid.UUID(str(raw_id))
    except (ValueError, TypeError, AttributeError):
        return None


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


def _pagination_args() -> Tuple[int, int]:
    try:
        page = max(1, int(request.args.get("page", 1)))
    except (ValueError, TypeError):
        page = 1
    try:
        per_page = int(request.args.get("per_page", 20))
    except (ValueError, TypeError):
        per_page = 20
    per_page = min(100, max(1, per_page))
    return page, per_page


def _parse_iso_date(raw_val: Any, field_name: str, required: bool = False) -> Tuple[Optional[date], Optional[str]]:
    if raw_val is None or (isinstance(raw_val, str) and not raw_val.strip()):
        if required:
            return None, f"'{field_name}' is required (YYYY-MM-DD)."
        return None, None
    try:
        return date.fromisoformat(str(raw_val).strip()[:10]), None
    except ValueError:
        return None, f"Invalid date for '{field_name}'. Expected YYYY-MM-DD."


def _parse_date_start_utc(raw_val: Optional[str]) -> Optional[datetime]:
    if not raw_val:
        return None
    d, err = _parse_iso_date(raw_val, "date_from")
    if err or d is None:
        return None
    return datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=timezone.utc)


def _parse_date_end_utc(raw_val: Optional[str]) -> Optional[datetime]:
    if not raw_val:
        return None
    d, err = _parse_iso_date(raw_val, "date_to")
    if err or d is None:
        return None
    return datetime(d.year, d.month, d.day, 23, 59, 59, 999999, tzinfo=timezone.utc)


# ---------------------------------------------------------------------------
# Farms CRUD
# ---------------------------------------------------------------------------

@api_v1_bp.route("/farms", methods=["GET"])
def list_farms():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    try:
        with session_scope() as db:
            total = db.execute(
                select(func.count(Farm.id)).where(Farm.user_id == g.current_user_id)
            ).scalar_one()
            rows = (
                db.execute(
                    select(Farm)
                    .where(Farm.user_id == g.current_user_id)
                    .order_by(desc(Farm.created_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            return jsonify({
                "success": True,
                "items": [serialize_farm(f) for f in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_farms DB error")
        return _db_unavailable()


@api_v1_bp.route("/farms", methods=["POST"])
def create_farm():
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    farm_name = str(data.get("farm_name") or "").strip()
    if len(farm_name) < 2 or len(farm_name) > 120:
        return jsonify({"success": False, "error": "'farm_name' must be 2–120 characters."}), 400
    soil_type = str(data.get("soil_type") or "").strip().lower()
    if not soil_type or len(soil_type) > 40:
        return jsonify({"success": False, "error": "'soil_type' is required."}), 400

    area_acres, area_err = to_decimal(
        data.get("area_acres"), "area_acres", Decimal("0.01"), Decimal("100000"), "0.0001", required=True
    )
    if area_err:
        return jsonify({"success": False, "error": area_err}), 400

    state = str(data.get("state") or "").strip()[:80] or None
    district = str(data.get("district") or "").strip()[:80] or None

    try:
        with session_scope() as db:
            farm = Farm(
                user_id=g.current_user_id,
                farm_name=farm_name,
                state=state,
                district=district,
                area_acres=area_acres,
                soil_type=soil_type,
            )
            db.add(farm)
            db.flush()
            return jsonify({"success": True, "farm": serialize_farm(farm)}), 201
    except IntegrityError:
        return jsonify({"success": False, "error": "You already have a farm with this name."}), 409
    except SQLAlchemyError:
        logger.warning("create_farm DB error")
        return _db_unavailable()


@api_v1_bp.route("/farms/<farm_id>", methods=["GET"])
def get_farm(farm_id: str):
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    fid = _parse_uuid(farm_id)
    if fid is None:
        return jsonify({"success": False, "error": "Farm not found."}), 404
    try:
        with session_scope() as db:
            farm = db.execute(
                select(Farm).where(Farm.id == fid, Farm.user_id == g.current_user_id)
            ).scalar_one_or_none()
            if farm is None:
                return jsonify({"success": False, "error": "Farm not found."}), 404
            return jsonify({"success": True, "farm": serialize_farm(farm)})
    except SQLAlchemyError:
        logger.warning("get_farm DB error")
        return _db_unavailable()


@api_v1_bp.route("/farms/<farm_id>", methods=["PATCH"])
def update_farm(farm_id: str):
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    fid = _parse_uuid(farm_id)
    if fid is None:
        return jsonify({"success": False, "error": "Farm not found."}), 404
    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp
    try:
        with session_scope() as db:
            farm = db.execute(
                select(Farm).where(Farm.id == fid, Farm.user_id == g.current_user_id)
            ).scalar_one_or_none()
            if farm is None:
                return jsonify({"success": False, "error": "Farm not found."}), 404

            if "farm_name" in data:
                name = str(data.get("farm_name") or "").strip()
                if len(name) < 2 or len(name) > 120:
                    return jsonify({"success": False, "error": "'farm_name' must be 2–120 characters."}), 400
                farm.farm_name = name
            if "state" in data:
                farm.state = str(data.get("state") or "").strip()[:80] or None
            if "district" in data:
                farm.district = str(data.get("district") or "").strip()[:80] or None
            if "soil_type" in data:
                st = str(data.get("soil_type") or "").strip().lower()
                if not st or len(st) > 40:
                    return jsonify({"success": False, "error": "Invalid 'soil_type'."}), 400
                farm.soil_type = st
            if "area_acres" in data:
                area, area_err = to_decimal(
                    data.get("area_acres"), "area_acres", Decimal("0.01"), Decimal("100000"), "0.0001", required=True
                )
                if area_err:
                    return jsonify({"success": False, "error": area_err}), 400
                farm.area_acres = area

            db.flush()
            return jsonify({"success": True, "farm": serialize_farm(farm)})
    except IntegrityError:
        return jsonify({"success": False, "error": "You already have a farm with this name."}), 409
    except SQLAlchemyError:
        logger.warning("update_farm DB error")
        return _db_unavailable()


@api_v1_bp.route("/farms/<farm_id>", methods=["DELETE"])
def delete_farm(farm_id: str):
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    fid = _parse_uuid(farm_id)
    if fid is None:
        return jsonify({"success": False, "error": "Farm not found."}), 404
    try:
        with session_scope() as db:
            farm = db.execute(
                select(Farm).where(Farm.id == fid, Farm.user_id == g.current_user_id)
            ).scalar_one_or_none()
            if farm is None:
                return jsonify({"success": False, "error": "Farm not found."}), 404
            db.delete(farm)
            db.flush()
            return jsonify({"success": True, "deleted": farm_id})
    except SQLAlchemyError:
        logger.warning("delete_farm DB error")
        return _db_unavailable()


# ---------------------------------------------------------------------------
# Predictions, Screenings, Financial Estimates, Weather History
# ---------------------------------------------------------------------------

@api_v1_bp.route("/predictions", methods=["GET"])
def list_predictions():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    crop_filter = (request.args.get("crop_type") or "").strip().lower()
    soil_filter = (request.args.get("soil_type") or "").strip().lower()
    q_filter = (request.args.get("q") or "").strip().lower()
    farm_filter = (request.args.get("farm_id") or "").strip()
    dt_from = _parse_date_start_utc(request.args.get("date_from"))
    dt_to = _parse_date_end_utc(request.args.get("date_to"))

    conditions = [YieldPrediction.user_id == g.current_user_id]
    if crop_filter:
        conditions.append(YieldPrediction.crop_type == crop_filter)
    if soil_filter:
        conditions.append(YieldPrediction.soil_type == soil_filter)
    if q_filter:
        pattern = f"%{q_filter}%"
        conditions.append(
            (func.lower(YieldPrediction.crop_type).like(pattern))
            | (func.lower(YieldPrediction.soil_type).like(pattern))
        )
    if farm_filter:
        fid = _parse_uuid(farm_filter)
        if fid is None:
            return jsonify({"success": True, "items": [], "page": page, "per_page": per_page, "total": 0})
        conditions.append(YieldPrediction.farm_id == fid)
    if dt_from:
        conditions.append(YieldPrediction.created_at >= dt_from)
    if dt_to:
        conditions.append(YieldPrediction.created_at <= dt_to)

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
            return jsonify({
                "success": True,
                "items": [serialize_prediction(p) for p in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_predictions DB error")
        return _db_unavailable()


@api_v1_bp.route("/predictions/<pred_id>", methods=["GET"])
def get_prediction(pred_id: str):
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    pid = _parse_uuid(pred_id)
    if pid is None:
        return jsonify({"success": False, "error": "Prediction not found."}), 404
    try:
        with session_scope() as db:
            pred = db.execute(
                select(YieldPrediction)
                .options(
                    joinedload(YieldPrediction.farm),
                    joinedload(YieldPrediction.model_version),
                    joinedload(YieldPrediction.screenings),
                    joinedload(YieldPrediction.financial_estimates),
                )
                .where(YieldPrediction.id == pid, YieldPrediction.user_id == g.current_user_id)
            ).unique().scalar_one_or_none()
            if pred is None:
                return jsonify({"success": False, "error": "Prediction not found."}), 404
            payload = serialize_prediction(pred)
            payload["screenings"] = [serialize_screening(s) for s in pred.screenings]
            payload["financial_estimates"] = [serialize_financial(f) for f in pred.financial_estimates]
            return jsonify({"success": True, "prediction": payload})
    except SQLAlchemyError:
        logger.warning("get_prediction DB error")
        return _db_unavailable()


@api_v1_bp.route("/predictions/<pred_id>", methods=["DELETE"])
def delete_prediction(pred_id: str):
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    pid = _parse_uuid(pred_id)
    if pid is None:
        return jsonify({"success": False, "error": "Prediction not found."}), 404
    try:
        with session_scope() as db:
            pred = db.execute(
                select(YieldPrediction).where(
                    YieldPrediction.id == pid, YieldPrediction.user_id == g.current_user_id
                )
            ).scalar_one_or_none()
            if pred is None:
                return jsonify({"success": False, "error": "Prediction not found."}), 404
            db.delete(pred)
            db.flush()
            return jsonify({"success": True, "deleted": pred_id})
    except SQLAlchemyError:
        logger.warning("delete_prediction DB error")
        return _db_unavailable()


@api_v1_bp.route("/screenings", methods=["GET"])
def list_screenings():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    try:
        with session_scope() as db:
            total = db.execute(
                select(func.count(DiseaseScreening.id)).where(
                    DiseaseScreening.user_id == g.current_user_id
                )
            ).scalar_one()
            rows = (
                db.execute(
                    select(DiseaseScreening)
                    .where(DiseaseScreening.user_id == g.current_user_id)
                    .order_by(desc(DiseaseScreening.created_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            return jsonify({
                "success": True,
                "items": [serialize_screening(s) for s in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_screenings DB error")
        return _db_unavailable()


@api_v1_bp.route("/financial-estimates", methods=["GET"])
def list_financial_estimates():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    try:
        with session_scope() as db:
            total = db.execute(
                select(func.count(FinancialEstimate.id)).where(
                    FinancialEstimate.user_id == g.current_user_id
                )
            ).scalar_one()
            rows = (
                db.execute(
                    select(FinancialEstimate)
                    .where(FinancialEstimate.user_id == g.current_user_id)
                    .order_by(desc(FinancialEstimate.created_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            return jsonify({
                "success": True,
                "items": [serialize_financial(f) for f in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_financial_estimates DB error")
        return _db_unavailable()


@api_v1_bp.route("/weather-history", methods=["GET"])
def list_weather_history():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    district_filter = (request.args.get("district") or "").strip().lower()
    conditions = []
    if district_filter:
        conditions.append(WeatherHistory.district == district_filter)

    try:
        with session_scope() as db:
            base = (
                select(WeatherHistory)
                .join(Farm, WeatherHistory.farm_id == Farm.id, isouter=True)
                .where((Farm.user_id == g.current_user_id) | (WeatherHistory.farm_id.is_(None)), *conditions)
            )
            total = db.execute(
                select(func.count()).select_from(base.subquery())
            ).scalar_one()
            rows = (
                db.execute(
                    base.order_by(desc(WeatherHistory.observed_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            return jsonify({
                "success": True,
                "items": [serialize_weather_row(w) for w in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_weather_history DB error")
        return _db_unavailable()


# ---------------------------------------------------------------------------
# Actual Harvests & Feedback
# ---------------------------------------------------------------------------

@api_v1_bp.route("/harvests", methods=["GET"])
def list_harvests():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    page, per_page = _pagination_args()
    try:
        with session_scope() as db:
            total = db.execute(
                select(func.count(ActualHarvest.id)).where(
                    ActualHarvest.user_id == g.current_user_id
                )
            ).scalar_one()
            rows = (
                db.execute(
                    select(ActualHarvest)
                    .options(joinedload(ActualHarvest.farm))
                    .where(ActualHarvest.user_id == g.current_user_id)
                    .order_by(desc(ActualHarvest.harvest_date), desc(ActualHarvest.created_at))
                    .offset((page - 1) * per_page)
                    .limit(per_page)
                )
                .scalars()
                .all()
            )
            return jsonify({
                "success": True,
                "items": [serialize_harvest(h) for h in rows],
                "page": page,
                "per_page": per_page,
                "total": int(total),
            })
    except SQLAlchemyError:
        logger.warning("list_harvests DB error")
        return _db_unavailable()


@api_v1_bp.route("/harvests", methods=["POST"])
def create_harvest():
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    crop_type = str(data.get("crop_type") or "").strip().lower()[:60]
    if not crop_type:
        return jsonify({"success": False, "error": "'crop_type' is required."}), 400
    measurement_unit = str(data.get("measurement_unit") or "").strip()[:48]
    if not measurement_unit:
        return jsonify({"success": False, "error": "'measurement_unit' is required."}), 400

    # actual_yield = 0 IS valid (e.g., total crop failure)!
    actual_yield, y_err = to_decimal(
        data.get("actual_yield"), "actual_yield", Decimal("0"), Decimal("100000000"), "0.0001", required=True
    )
    if y_err:
        return jsonify({"success": False, "error": y_err}), 400

    harvested_area, a_err = to_decimal(
        data.get("harvested_area"), "harvested_area", Decimal("0.01"), Decimal("100000"), "0.0001", required=True
    )
    if a_err:
        return jsonify({"success": False, "error": a_err}), 400

    harvest_date, d_err = _parse_iso_date(data.get("harvest_date"), "harvest_date", required=True)
    if d_err:
        return jsonify({"success": False, "error": d_err}), 400

    notes = str(data.get("notes") or "").strip()[:1000] or None

    farm_id = None
    if data.get("farm_id"):
        farm_id = _parse_uuid(data.get("farm_id"))
        if farm_id is None:
            return jsonify({"success": False, "error": "Referenced farm not found."}), 404

    pred_id = None
    if data.get("prediction_id"):
        pred_id = _parse_uuid(data.get("prediction_id"))
        if pred_id is None:
            return jsonify({"success": False, "error": "Referenced prediction not found."}), 404

    try:
        with session_scope() as db:
            if farm_id is not None:
                owns_farm = db.execute(
                    select(Farm.id).where(Farm.id == farm_id, Farm.user_id == g.current_user_id)
                ).scalar_one_or_none()
                if owns_farm is None:
                    return jsonify({"success": False, "error": "Referenced farm not found."}), 404
            if pred_id is not None:
                owns_pred = db.execute(
                    select(YieldPrediction.id).where(
                        YieldPrediction.id == pred_id, YieldPrediction.user_id == g.current_user_id
                    )
                ).scalar_one_or_none()
                if owns_pred is None:
                    return jsonify({"success": False, "error": "Referenced prediction not found."}), 404

            harvest = ActualHarvest(
                user_id=g.current_user_id,
                farm_id=farm_id,
                prediction_id=pred_id,
                crop_type=crop_type,
                actual_yield=actual_yield,
                measurement_unit=measurement_unit,
                harvested_area=harvested_area,
                harvest_date=harvest_date,
                verification_status="user_reported",
                notes=notes,
            )
            db.add(harvest)
            db.flush()
            db.refresh(harvest)
            return jsonify({"success": True, "harvest": serialize_harvest(harvest)}), 201
    except SQLAlchemyError:
        logger.warning("create_harvest DB error")
        return _db_unavailable()


@api_v1_bp.route("/harvests/<harvest_id>", methods=["PATCH"])
def update_harvest(harvest_id: str):
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    hid = _parse_uuid(harvest_id)
    if hid is None:
        return jsonify({"success": False, "error": "Harvest record not found."}), 404
    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    try:
        with session_scope() as db:
            harvest = db.execute(
                select(ActualHarvest)
                .options(joinedload(ActualHarvest.farm))
                .where(ActualHarvest.id == hid, ActualHarvest.user_id == g.current_user_id)
            ).scalar_one_or_none()
            if harvest is None:
                return jsonify({"success": False, "error": "Harvest record not found."}), 404

            if "actual_yield" in data:
                val, y_err = to_decimal(
                    data.get("actual_yield"), "actual_yield", Decimal("0"), Decimal("100000000"), "0.0001", required=True
                )
                if y_err:
                    return jsonify({"success": False, "error": y_err}), 400
                harvest.actual_yield = val
            if "harvested_area" in data:
                val, a_err = to_decimal(
                    data.get("harvested_area"), "harvested_area", Decimal("0.01"), Decimal("100000"), "0.0001", required=True
                )
                if a_err:
                    return jsonify({"success": False, "error": a_err}), 400
                harvest.harvested_area = val
            if "measurement_unit" in data:
                unit = str(data.get("measurement_unit") or "").strip()[:48]
                if not unit:
                    return jsonify({"success": False, "error": "'measurement_unit' cannot be empty."}), 400
                harvest.measurement_unit = unit
            if "harvest_date" in data:
                hd, d_err = _parse_iso_date(data.get("harvest_date"), "harvest_date", required=True)
                if d_err:
                    return jsonify({"success": False, "error": d_err}), 400
                harvest.harvest_date = hd
            if "verification_status" in data:
                st = str(data.get("verification_status") or "").strip().lower()
                if st not in ALLOWED_HARVEST_STATUSES:
                    return jsonify({"success": False, "error": "Invalid verification_status."}), 400
                harvest.verification_status = st
            if "notes" in data:
                harvest.notes = str(data.get("notes") or "").strip()[:1000] or None

            db.flush()
            return jsonify({"success": True, "harvest": serialize_harvest(harvest)})
    except SQLAlchemyError:
        logger.warning("update_harvest DB error")
        return _db_unavailable()


@api_v1_bp.route("/feedback", methods=["POST"])
def create_feedback():
    guard = _require_auth_and_csrf(mutating=True)
    if guard:
        return guard
    data, err_resp = _parse_json_object()
    if err_resp:
        return err_resp

    raw_rating = data.get("rating")
    if isinstance(raw_rating, bool) or not isinstance(raw_rating, int) or not (1 <= raw_rating <= 5):
        return jsonify({"success": False, "error": "'rating' must be an integer between 1 and 5."}), 400

    consent = data.get("consent_for_research", False)
    if not isinstance(consent, bool):
        return jsonify({"success": False, "error": "'consent_for_research' must be a boolean."}), 400

    pred_id = None
    if data.get("prediction_id"):
        pred_id = _parse_uuid(data.get("prediction_id"))
        if pred_id is None:
            return jsonify({"success": False, "error": "Referenced prediction not found."}), 404

    feedback_text = str(data.get("feedback_text") or "").strip()[:2000] or None
    correction = str(data.get("correction") or "").strip()[:1000] or None

    try:
        with session_scope() as db:
            if pred_id is not None:
                owns_pred = db.execute(
                    select(YieldPrediction.id).where(
                        YieldPrediction.id == pred_id, YieldPrediction.user_id == g.current_user_id
                    )
                ).scalar_one_or_none()
                if owns_pred is None:
                    return jsonify({"success": False, "error": "Referenced prediction not found."}), 404

            fb = Feedback(
                user_id=g.current_user_id,
                prediction_id=pred_id,
                rating=raw_rating,
                feedback_text=feedback_text,
                correction=correction,
                consent_for_research=consent,
            )
            db.add(fb)
            db.flush()
            return jsonify({
                "success": True,
                "feedback": {
                    "id": str(fb.id),
                    "prediction_id": str(fb.prediction_id) if fb.prediction_id else None,
                    "rating": fb.rating,
                    "feedback_text": fb.feedback_text,
                    "correction": fb.correction,
                    "consent_for_research": bool(fb.consent_for_research),
                    "created_at": fb.created_at.isoformat() if fb.created_at else None,
                },
            }), 201
    except SQLAlchemyError:
        logger.warning("create_feedback DB error")
        return _db_unavailable()


# ---------------------------------------------------------------------------
# Dashboard, Analytics & Export
# ---------------------------------------------------------------------------

@api_v1_bp.route("/dashboard", methods=["GET"])
def api_dashboard():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    try:
        with session_scope() as db:
            summary = build_dashboard_summary(db, g.current_user_id)
            return jsonify({"success": True, **summary})
    except SQLAlchemyError:
        logger.warning("api_dashboard DB error")
        return _db_unavailable()


@api_v1_bp.route("/analytics", methods=["GET"])
def api_analytics():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    try:
        with session_scope() as db:
            analytics = build_analytics_summary(db, g.current_user_id)
            return jsonify({"success": True, **analytics})
    except SQLAlchemyError:
        logger.warning("api_analytics DB error")
        return _db_unavailable()


@api_v1_bp.route("/export", methods=["GET"])
def api_export():
    guard = _require_auth_and_csrf(mutating=False)
    if guard:
        return guard
    fmt = (request.args.get("format") or "json").strip().lower()
    if fmt not in ("json", "csv"):
        return jsonify({"success": False, "error": "Query parameter 'format' must be 'json' or 'csv'."}), 400
    try:
        with session_scope() as db:
            if fmt == "csv":
                csv_text = build_predictions_csv(db, g.current_user_id)
                return Response(
                    csv_text,
                    mimetype="text/csv; charset=utf-8",
                    headers={
                        "Content-Disposition": 'attachment; filename="crop_solution_predictions.csv"',
                        "X-Content-Type-Options": "nosniff",
                    },
                )
            payload = build_user_export_payload(db, g.current_user_id)
            payload["user"] = g.current_user
            return jsonify({"success": True, **payload})
    except SQLAlchemyError:
        logger.warning("api_export DB error")
        return _db_unavailable()
