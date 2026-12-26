"""
Persistence, Financial Precision, Analytics & Safe Export Service
for Crop Solution Assistance v4.1.

Guarantees:
- Exact Decimal/NUMERIC arithmetic for all monetary fields (never Float).
- Zero leaf images or file paths persisted in `disease_screenings`.
- Zero precise GPS lat/lon persisted in `weather_history`.
- Zero N+1 queries (uses joinedload / selectinload / SQL GROUP BY aggregates).
- Unit-safe actual-vs-predicted metrics (withholds MAE/RMSE/MAPE whenever
  `units_verified` is False or units do not match!).
- Formula-injection-safe CSV export.
"""

import csv
from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import io
import math
from typing import Any, Dict, List, Optional, Tuple
import uuid

from sqlalchemy import desc, func, select
from sqlalchemy.orm import Session, joinedload

from db.models import (
    ActualHarvest,
    DiseaseScreening,
    Farm,
    Feedback,
    FinancialEstimate,
    ModelVersion,
    WeatherHistory,
    YieldPrediction,
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def to_decimal(
    raw_value: Any,
    field_name: str,
    min_val: Optional[Decimal] = None,
    max_val: Optional[Decimal] = None,
    quant: str = "0.01",
    required: bool = False,
) -> Tuple[Optional[Decimal], Optional[str]]:
    """
    Safely parses a value into a quantized finite Decimal.
    Rejects booleans, NaN, Infinity, -Infinity, non-numeric strings, and out-of-range values.
    """
    if raw_value is None or (isinstance(raw_value, str) and raw_value.strip() == ""):
        if required:
            return None, f"'{field_name}' is required."
        return None, None
    if isinstance(raw_value, bool):
        return None, f"Invalid numeric value for '{field_name}'."
    try:
        dec = Decimal(str(raw_value).strip())
    except (InvalidOperation, ValueError, TypeError):
        return None, f"Invalid numeric value for '{field_name}'."
    if not dec.is_finite():
        return None, f"'{field_name}' must be a finite number (NaN/Infinity rejected)."
    if min_val is not None and dec < min_val:
        return None, f"'{field_name}' must be at least {min_val}."
    if max_val is not None and dec > max_val:
        return None, f"'{field_name}' must not exceed {max_val}."
    try:
        return dec.quantize(Decimal(quant), rounding=ROUND_HALF_UP), None
    except InvalidOperation:
        return None, f"'{field_name}' is out of precision bounds."


def decimal_to_str(val: Optional[Decimal]) -> Optional[str]:
    if val is None:
        return None
    return str(val)


def decimal_to_float(val: Optional[Decimal]) -> Optional[float]:
    if val is None:
        return None
    f = float(val)
    return f if math.isfinite(f) else None


def sanitize_csv_cell(value: Any) -> str:
    """Neutralizes spreadsheet formula injection (CWE-1236) in CSV exports."""
    if value is None:
        return ""
    s = str(value)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def compute_exact_economics_decimals(
    total_yield: Optional[Decimal],
    selling_price: Optional[Decimal],
    seed_cost: Optional[Decimal] = None,
    labour_cost: Optional[Decimal] = None,
    fertilizer_cost: Optional[Decimal] = None,
    irrigation_cost: Optional[Decimal] = None,
    other_cost: Optional[Decimal] = None,
) -> Dict[str, Optional[Decimal]]:
    """Computes exact NUMERIC(14, 2) money values and NUMERIC(10, 4) BCR."""
    q2 = Decimal("0.01")
    q4 = Decimal("0.0001")

    cost_parts = [seed_cost, labour_cost, fertilizer_cost, irrigation_cost, other_cost]
    any_cost = any(c is not None for c in cost_parts)
    total_cost = (
        sum((c for c in cost_parts if c is not None), Decimal("0.00")).quantize(q2, ROUND_HALF_UP)
        if any_cost
        else None
    )

    gross_revenue = (
        (total_yield * selling_price).quantize(q2, ROUND_HALF_UP)
        if (total_yield is not None and selling_price is not None)
        else None
    )

    net_profit = (
        (gross_revenue - total_cost).quantize(q2, ROUND_HALF_UP)
        if (gross_revenue is not None and total_cost is not None)
        else None
    )

    bcr = None
    if gross_revenue is not None and total_cost is not None and total_cost > Decimal("0.00"):
        bcr = (gross_revenue / total_cost).quantize(q4, ROUND_HALF_UP)

    return {
        "total_cost": total_cost,
        "gross_revenue": gross_revenue,
        "net_profit": net_profit,
        "benefit_cost_ratio": bcr,
    }


def _get_active_model_version(db: Session) -> Optional[ModelVersion]:
    return db.execute(
        select(ModelVersion).where(ModelVersion.is_active.is_(True))
    ).scalar_one_or_none()


def persist_prediction_bundle(
    db: Session,
    user_id: uuid.UUID,
    crop_type: str,
    soil_type: str,
    rainfall: float,
    temperature: float,
    soil_quality: float,
    acre: float,
    district: Optional[str],
    yield_detail: Dict[str, Any],
    economics: Dict[str, Any],
    disease: Dict[str, Any],
    input_sources: Dict[str, Any],
    farm_id: Optional[uuid.UUID] = None,
    weather_snapshot: Optional[Dict[str, Any]] = None,
    selling_price_raw: Any = None,
    costs_raw: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Persists prediction + screening (no image!) + optional financial estimate (Decimal!)
    + district-level weather snapshot (no GPS lat/lon!) in one transaction.
    """
    active_model = _get_active_model_version(db)
    yield_val_raw = yield_detail.get("yield_value")
    if yield_val_raw is None:
        yield_val_raw = yield_detail.get("yield_per_acre_kg")

    d_rain, _ = to_decimal(rainfall, "rainfall", Decimal("0"), quant="0.0001")
    d_temp, _ = to_decimal(temperature, "temperature", quant="0.0001")
    d_sq, _ = to_decimal(soil_quality, "soil_quality", Decimal("1"), Decimal("10"), quant="0.01")
    d_acre, _ = to_decimal(acre, "area_acres", Decimal("0.01"), quant="0.0001")
    d_pred, _ = to_decimal(yield_val_raw, "predicted_yield", quant="0.0001")
    d_total = (
        (d_pred * d_acre).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)
        if (d_pred is not None and d_acre is not None)
        else None
    )

    pred_mode = str(yield_detail.get("mode") or "unsupported_category")
    if pred_mode not in ("ml_model", "unsupported_category", "model_unavailable"):
        pred_mode = "unsupported_category"

    prediction = YieldPrediction(
        user_id=user_id,
        farm_id=farm_id,
        model_version_id=active_model.id if active_model else None,
        crop_type=crop_type.lower().strip()[:60],
        soil_type=soil_type.lower().strip()[:40],
        rainfall=d_rain if d_rain is not None else Decimal("0.0000"),
        temperature=d_temp if d_temp is not None else Decimal("0.0000"),
        soil_quality=d_sq if d_sq is not None else Decimal("6.50"),
        area_acres=d_acre if d_acre is not None else Decimal("1.0000"),
        predicted_yield=d_pred,
        total_yield=d_total,
        yield_unit=str(yield_detail.get("yield_unit_label") or "yield units (unverified)")[:64],
        units_verified=bool(yield_detail.get("units_verified", False)),
        prediction_mode=pred_mode,
        input_sources=dict(input_sources or {}),
        domain_warnings=list(yield_detail.get("domain_warnings") or []),
    )
    db.add(prediction)
    db.flush()

    method = str(disease.get("source_type") or "no_assessment")
    if method not in ("ai_assisted_screening", "symptom_rule_match", "no_assessment", "vision_unavailable"):
        method = "no_assessment"

    screening = DiseaseScreening(
        user_id=user_id,
        farm_id=farm_id,
        prediction_id=prediction.id,
        crop_type=crop_type.lower().strip()[:60],
        symptoms=list(disease.get("symptoms") or []),
        screening_result=str(disease.get("disease") or "Not Assessed")[:200],
        assessment_method=method,
        assessment_status=str(disease.get("status") or "no_assessment")[:64],
        recommendations={
            "pesticide": disease.get("pesticide"),
            "organic": disease.get("organic"),
            "fertilizer": disease.get("fertilizer"),
            "tips": disease.get("tips"),
            "disclaimer": disease.get("disclaimer"),
        },
    )
    db.add(screening)

    # Persist financial estimate ONLY if user entered selling price or any cost item
    fin_id = None
    d_price, _ = to_decimal(selling_price_raw, "selling_price", Decimal("0"), quant="0.01")
    costs_map = costs_raw if isinstance(costs_raw, dict) else {}
    d_seed, _ = to_decimal(costs_map.get("seed"), "seed_cost", Decimal("0"), quant="0.01")
    d_labour, _ = to_decimal(costs_map.get("labour"), "labour_cost", Decimal("0"), quant="0.01")
    d_fert, _ = to_decimal(costs_map.get("fertilizer"), "fertilizer_cost", Decimal("0"), quant="0.01")
    d_irr, _ = to_decimal(costs_map.get("irrigation"), "irrigation_cost", Decimal("0"), quant="0.01")
    d_other, _ = to_decimal(costs_map.get("other"), "other_cost", Decimal("0"), quant="0.01")

    if any(v is not None for v in (d_price, d_seed, d_labour, d_fert, d_irr, d_other)):
        computed = compute_exact_economics_decimals(
            total_yield=d_total,
            selling_price=d_price,
            seed_cost=d_seed,
            labour_cost=d_labour,
            fertilizer_cost=d_fert,
            irrigation_cost=d_irr,
            other_cost=d_other,
        )
        fin = FinancialEstimate(
            user_id=user_id,
            prediction_id=prediction.id,
            selling_price=d_price,
            seed_cost=d_seed,
            labour_cost=d_labour,
            fertilizer_cost=d_fert,
            irrigation_cost=d_irr,
            other_cost=d_other,
            total_cost=computed["total_cost"],
            gross_revenue=computed["gross_revenue"],
            net_profit=computed["net_profit"],
            benefit_cost_ratio=computed["benefit_cost_ratio"],
            currency="INR",
        )
        db.add(fin)
        db.flush()
        fin_id = str(fin.id)

    # District-level weather snapshot ONLY (no GPS lat/lon!)
    if district and weather_snapshot and isinstance(weather_snapshot, dict):
        d_wt, _ = to_decimal(weather_snapshot.get("temperature"), "temperature", quant="0.01")
        d_wh, _ = to_decimal(weather_snapshot.get("humidity"), "humidity", Decimal("0"), Decimal("100"), quant="0.01")
        d_wr, _ = to_decimal(weather_snapshot.get("rainfall_current"), "rainfall", Decimal("0"), quant="0.01")
        db.add(
            WeatherHistory(
                farm_id=farm_id,
                district=district.lower().strip()[:80],
                temperature=d_wt,
                humidity=d_wh,
                rainfall=d_wr,
                weather_source="open_meteo" if weather_snapshot.get("success") else "seasonal_default",
                observed_at=_utcnow(),
            )
        )

    db.flush()
    return {
        "prediction_id": str(prediction.id),
        "screening_id": str(screening.id),
        "financial_estimate_id": fin_id,
    }


def serialize_farm(farm: Farm) -> Dict[str, Any]:
    return {
        "id": str(farm.id),
        "farm_name": farm.farm_name,
        "state": farm.state,
        "district": farm.district,
        "area_acres": decimal_to_float(farm.area_acres),
        "soil_type": farm.soil_type,
        "created_at": farm.created_at.isoformat() if farm.created_at else None,
        "updated_at": farm.updated_at.isoformat() if farm.updated_at else None,
    }


def serialize_prediction(pred: YieldPrediction) -> Dict[str, Any]:
    return {
        "id": str(pred.id),
        "farm_id": str(pred.farm_id) if pred.farm_id else None,
        "farm_name": pred.farm.farm_name if pred.farm else None,
        "model_version_id": str(pred.model_version_id) if pred.model_version_id else None,
        "model_version": pred.model_version.version if pred.model_version else None,
        "crop_type": pred.crop_type,
        "soil_type": pred.soil_type,
        "rainfall": decimal_to_float(pred.rainfall),
        "temperature": decimal_to_float(pred.temperature),
        "soil_quality": decimal_to_float(pred.soil_quality),
        "area_acres": decimal_to_float(pred.area_acres),
        "predicted_yield": decimal_to_float(pred.predicted_yield),
        "total_yield": decimal_to_float(pred.total_yield),
        "yield_unit": pred.yield_unit,
        "units_verified": bool(pred.units_verified),
        "prediction_mode": pred.prediction_mode,
        "input_sources": pred.input_sources or {},
        "domain_warnings": pred.domain_warnings or [],
        "created_at": pred.created_at.isoformat() if pred.created_at else None,
    }


def serialize_screening(sc: DiseaseScreening) -> Dict[str, Any]:
    return {
        "id": str(sc.id),
        "farm_id": str(sc.farm_id) if sc.farm_id else None,
        "prediction_id": str(sc.prediction_id) if sc.prediction_id else None,
        "crop_type": sc.crop_type,
        "symptoms": sc.symptoms or [],
        "screening_result": sc.screening_result,
        "assessment_method": sc.assessment_method,
        "assessment_status": sc.assessment_status,
        "recommendations": sc.recommendations or {},
        "created_at": sc.created_at.isoformat() if sc.created_at else None,
    }


def serialize_financial(fin: FinancialEstimate) -> Dict[str, Any]:
    return {
        "id": str(fin.id),
        "prediction_id": str(fin.prediction_id) if fin.prediction_id else None,
        "selling_price": decimal_to_str(fin.selling_price),
        "seed_cost": decimal_to_str(fin.seed_cost),
        "labour_cost": decimal_to_str(fin.labour_cost),
        "fertilizer_cost": decimal_to_str(fin.fertilizer_cost),
        "irrigation_cost": decimal_to_str(fin.irrigation_cost),
        "other_cost": decimal_to_str(fin.other_cost),
        "total_cost": decimal_to_str(fin.total_cost),
        "gross_revenue": decimal_to_str(fin.gross_revenue),
        "net_profit": decimal_to_str(fin.net_profit),
        "benefit_cost_ratio": decimal_to_str(fin.benefit_cost_ratio),
        "currency": fin.currency,
        "created_at": fin.created_at.isoformat() if fin.created_at else None,
    }


def serialize_harvest(h: ActualHarvest) -> Dict[str, Any]:
    return {
        "id": str(h.id),
        "farm_id": str(h.farm_id) if h.farm_id else None,
        "farm_name": h.farm.farm_name if h.farm else None,
        "prediction_id": str(h.prediction_id) if h.prediction_id else None,
        "crop_type": h.crop_type,
        "actual_yield": decimal_to_float(h.actual_yield),
        "measurement_unit": h.measurement_unit,
        "harvested_area": decimal_to_float(h.harvested_area),
        "harvest_date": h.harvest_date.isoformat() if h.harvest_date else None,
        "verification_status": h.verification_status,
        "notes": h.notes,
        "created_at": h.created_at.isoformat() if h.created_at else None,
    }


def serialize_weather_row(w: WeatherHistory) -> Dict[str, Any]:
    return {
        "id": str(w.id),
        "farm_id": str(w.farm_id) if w.farm_id else None,
        "district": w.district,
        "temperature": decimal_to_float(w.temperature),
        "humidity": decimal_to_float(w.humidity),
        "rainfall": decimal_to_float(w.rainfall),
        "wind_speed": decimal_to_float(w.wind_speed),
        "weather_source": w.weather_source,
        "observed_at": w.observed_at.isoformat() if w.observed_at else None,
    }


def build_dashboard_summary(db: Session, user_id: uuid.UUID) -> Dict[str, Any]:
    """Real DB-backed dashboard KPIs and recent activity (zero fabricated numbers, zero N+1)."""
    total_farms = db.execute(
        select(func.count(Farm.id)).where(Farm.user_id == user_id)
    ).scalar_one()
    total_predictions = db.execute(
        select(func.count(YieldPrediction.id)).where(YieldPrediction.user_id == user_id)
    ).scalar_one()
    total_screenings = db.execute(
        select(func.count(DiseaseScreening.id)).where(DiseaseScreening.user_id == user_id)
    ).scalar_one()
    total_harvests = db.execute(
        select(func.count(ActualHarvest.id)).where(ActualHarvest.user_id == user_id)
    ).scalar_one()

    fin_totals = db.execute(
        select(
            func.count(FinancialEstimate.id),
            func.sum(FinancialEstimate.gross_revenue),
            func.sum(FinancialEstimate.total_cost),
            func.sum(FinancialEstimate.net_profit),
        ).where(FinancialEstimate.user_id == user_id)
    ).one()

    recent_predictions = (
        db.execute(
            select(YieldPrediction)
            .options(joinedload(YieldPrediction.farm), joinedload(YieldPrediction.model_version))
            .where(YieldPrediction.user_id == user_id)
            .order_by(desc(YieldPrediction.created_at))
            .limit(8)
        )
        .scalars()
        .all()
    )

    recent_screenings = (
        db.execute(
            select(DiseaseScreening)
            .where(DiseaseScreening.user_id == user_id)
            .order_by(desc(DiseaseScreening.created_at))
            .limit(8)
        )
        .scalars()
        .all()
    )

    recent_harvests = (
        db.execute(
            select(ActualHarvest)
            .options(joinedload(ActualHarvest.farm))
            .where(ActualHarvest.user_id == user_id)
            .order_by(desc(ActualHarvest.harvest_date), desc(ActualHarvest.created_at))
            .limit(5)
        )
        .scalars()
        .all()
    )

    latest_weather = db.execute(
        select(WeatherHistory)
        .join(Farm, WeatherHistory.farm_id == Farm.id, isouter=True)
        .where((Farm.user_id == user_id) | (WeatherHistory.farm_id.is_(None)))
        .order_by(desc(WeatherHistory.observed_at))
        .limit(1)
    ).scalar_one_or_none()

    active_model = _get_active_model_version(db)

    return {
        "kpis": {
            "total_farms": int(total_farms),
            "total_predictions": int(total_predictions),
            "total_screenings": int(total_screenings),
            "total_harvests": int(total_harvests),
            "financial_estimates_count": int(fin_totals[0] or 0),
        },
        "financial_summary": {
            "has_data": bool(fin_totals[0]),
            "total_gross_revenue": decimal_to_str(fin_totals[1]) if fin_totals[1] is not None else None,
            "total_cost": decimal_to_str(fin_totals[2]) if fin_totals[2] is not None else None,
            "total_net_profit": decimal_to_str(fin_totals[3]) if fin_totals[3] is not None else None,
            "currency": "INR",
        },
        "active_model": {
            "version": active_model.version,
            "model_name": active_model.model_name,
            "algorithm": active_model.algorithm,
            "units_verified": bool(active_model.units_verified),
            "r2_score": decimal_to_float(active_model.r2_score),
        }
        if active_model
        else None,
        "recent_predictions": [serialize_prediction(p) for p in recent_predictions],
        "recent_screenings": [serialize_screening(s) for s in recent_screenings],
        "recent_harvests": [serialize_harvest(h) for h in recent_harvests],
        "latest_weather": serialize_weather_row(latest_weather) if latest_weather else None,
    }


def build_analytics_summary(db: Session, user_id: uuid.UUID) -> Dict[str, Any]:
    """
    Aggregates user crop-wise counts, monthly trends, and unit-safe actual-vs-predicted
    error metrics. Withholds error metrics unless `units_verified` is True AND units match!
    """
    crop_rows = db.execute(
        select(
            YieldPrediction.crop_type,
            func.count(YieldPrediction.id),
            func.avg(YieldPrediction.predicted_yield),
        )
        .where(YieldPrediction.user_id == user_id)
        .group_by(YieldPrediction.crop_type)
        .order_by(desc(func.count(YieldPrediction.id)))
    ).all()

    crop_wise = [
        {
            "crop_type": row[0],
            "count": int(row[1]),
            "avg_predicted_yield": round(float(row[2]), 2) if row[2] is not None else None,
        }
        for row in crop_rows
    ]

    # Portable monthly grouping (works identically on PostgreSQL & SQLite)
    pred_dates = db.execute(
        select(YieldPrediction.created_at)
        .where(YieldPrediction.user_id == user_id)
        .order_by(YieldPrediction.created_at)
    ).scalars().all()

    month_counts: Dict[str, int] = {}
    for dt in pred_dates:
        if dt is not None:
            key = dt.strftime("%Y-%m")
            month_counts[key] = month_counts.get(key, 0) + 1
    monthly_trends = [{"month": k, "count": v} for k, v in sorted(month_counts.items())]

    # Unit-safe actual-vs-predicted evaluation
    paired_rows = db.execute(
        select(ActualHarvest, YieldPrediction)
        .join(YieldPrediction, ActualHarvest.prediction_id == YieldPrediction.id)
        .where(
            ActualHarvest.user_id == user_id,
            YieldPrediction.user_id == user_id,
            YieldPrediction.predicted_yield.is_not(None),
        )
    ).all()

    eligible_errors: List[float] = []
    eligible_sq_errors: List[float] = []
    eligible_pct_errors: List[float] = []
    unverified_or_mismatch_count = 0

    for harvest, pred in paired_rows:
        unit_match = (
            harvest.measurement_unit.strip().lower() == pred.yield_unit.strip().lower()
        )
        if not pred.units_verified or not unit_match:
            unverified_or_mismatch_count += 1
            continue
        actual_val = float(harvest.actual_yield)
        pred_val = float(pred.predicted_yield)
        err = abs(actual_val - pred_val)
        eligible_errors.append(err)
        eligible_sq_errors.append(err * err)
        if actual_val > 0.0:  # zero-division safe for actual_yield == 0
            eligible_pct_errors.append((err / actual_val) * 100.0)

    if eligible_errors:
        error_metrics = {
            "error_metrics_status": "computed",
            "eligible_pairs": len(eligible_errors),
            "withheld_pairs": unverified_or_mismatch_count,
            "mae": round(sum(eligible_errors) / len(eligible_errors), 2),
            "rmse": round(math.sqrt(sum(eligible_sq_errors) / len(eligible_sq_errors)), 2),
            "mape_pct": (
                round(sum(eligible_pct_errors) / len(eligible_pct_errors), 2)
                if eligible_pct_errors
                else None
            ),
            "note": "Computed only over verified predictions with matching harvest measurement units.",
        }
    elif unverified_or_mismatch_count > 0 or paired_rows:
        error_metrics = {
            "error_metrics_status": "unit_mismatch_or_unverified",
            "eligible_pairs": 0,
            "withheld_pairs": unverified_or_mismatch_count,
            "mae": None,
            "rmse": None,
            "mape_pct": None,
            "note": (
                "Actual-vs-predicted error metrics are withheld because dataset yield units are "
                "unverified or do not match the recorded harvest measurement unit."
            ),
        }
    else:
        error_metrics = {
            "error_metrics_status": "insufficient_data",
            "eligible_pairs": 0,
            "withheld_pairs": 0,
            "mae": None,
            "rmse": None,
            "mape_pct": None,
            "note": "Link actual harvest records to predictions to evaluate outcomes once units match.",
        }

    return {
        "crop_wise": crop_wise,
        "monthly_trends": monthly_trends,
        "prediction_accuracy": error_metrics,
        "error_metrics_status": error_metrics["error_metrics_status"],
    }


def build_user_export_payload(db: Session, user_id: uuid.UUID) -> Dict[str, Any]:
    farms = db.execute(
        select(Farm).where(Farm.user_id == user_id).order_by(Farm.created_at)
    ).scalars().all()
    preds = db.execute(
        select(YieldPrediction)
        .options(joinedload(YieldPrediction.farm), joinedload(YieldPrediction.model_version))
        .where(YieldPrediction.user_id == user_id)
        .order_by(desc(YieldPrediction.created_at))
    ).scalars().all()
    screenings = db.execute(
        select(DiseaseScreening)
        .where(DiseaseScreening.user_id == user_id)
        .order_by(desc(DiseaseScreening.created_at))
    ).scalars().all()
    fins = db.execute(
        select(FinancialEstimate)
        .where(FinancialEstimate.user_id == user_id)
        .order_by(desc(FinancialEstimate.created_at))
    ).scalars().all()
    harvests = db.execute(
        select(ActualHarvest)
        .options(joinedload(ActualHarvest.farm))
        .where(ActualHarvest.user_id == user_id)
        .order_by(desc(ActualHarvest.harvest_date))
    ).scalars().all()
    feedback_rows = db.execute(
        select(Feedback)
        .where(Feedback.user_id == user_id)
        .order_by(desc(Feedback.created_at))
    ).scalars().all()

    return {
        "exported_at_utc": _utcnow().isoformat(),
        "farms": [serialize_farm(f) for f in farms],
        "predictions": [serialize_prediction(p) for p in preds],
        "screenings": [serialize_screening(s) for s in screenings],
        "financial_estimates": [serialize_financial(fe) for fe in fins],
        "actual_harvests": [serialize_harvest(h) for h in harvests],
        "feedback": [
            {
                "id": str(fb.id),
                "prediction_id": str(fb.prediction_id) if fb.prediction_id else None,
                "rating": fb.rating,
                "feedback_text": fb.feedback_text,
                "correction": fb.correction,
                "consent_for_research": bool(fb.consent_for_research),
                "created_at": fb.created_at.isoformat() if fb.created_at else None,
            }
            for fb in feedback_rows
        ],
    }


def build_predictions_csv(db: Session, user_id: uuid.UUID) -> str:
    preds = db.execute(
        select(YieldPrediction)
        .options(joinedload(YieldPrediction.farm), joinedload(YieldPrediction.model_version))
        .where(YieldPrediction.user_id == user_id)
        .order_by(desc(YieldPrediction.created_at))
    ).scalars().all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([
        "id",
        "created_at",
        "farm_name",
        "crop_type",
        "soil_type",
        "rainfall",
        "temperature",
        "soil_quality",
        "area_acres",
        "predicted_yield",
        "total_yield",
        "yield_unit",
        "units_verified",
        "prediction_mode",
        "model_version",
    ])
    for p in preds:
        writer.writerow([
            sanitize_csv_cell(p.id),
            sanitize_csv_cell(p.created_at.isoformat() if p.created_at else ""),
            sanitize_csv_cell(p.farm.farm_name if p.farm else ""),
            sanitize_csv_cell(p.crop_type),
            sanitize_csv_cell(p.soil_type),
            sanitize_csv_cell(p.rainfall),
            sanitize_csv_cell(p.temperature),
            sanitize_csv_cell(p.soil_quality),
            sanitize_csv_cell(p.area_acres),
            sanitize_csv_cell(p.predicted_yield if p.predicted_yield is not None else ""),
            sanitize_csv_cell(p.total_yield if p.total_yield is not None else ""),
            sanitize_csv_cell(p.yield_unit),
            sanitize_csv_cell(bool(p.units_verified)),
            sanitize_csv_cell(p.prediction_mode),
            sanitize_csv_cell(p.model_version.version if p.model_version else ""),
        ])
    return buf.getvalue()
