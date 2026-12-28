"""
Crop Solution Assistance v4.1 — Idempotent Model Registry Seeder

Populates `model_versions` strictly from precomputed `models/model_metadata.json`.
Safe to run repeatedly in CI, staging, and production without duplicates or race issues.

Usage:
    python -m db.seed
"""

from datetime import datetime, timezone
from decimal import Decimal
import json
import logging
import os
from typing import Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from db.engine import init_db, session_scope
from db.models import ModelVersion

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_METADATA_PATH = os.path.join(_BASE_DIR, "models", "model_metadata.json")


def _to_decimal(val) -> Optional[Decimal]:
    if val is None:
        return None
    return Decimal(str(val))


def _parse_iso_utc(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    cleaned = str(value).strip()
    if cleaned.endswith("Z"):
        cleaned = cleaned[:-1] + "+00:00"
    dt = datetime.fromisoformat(cleaned)
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def seed_active_model(
    session: Session,
    metadata_path: Optional[str] = None,
) -> ModelVersion:
    """
    Upserts the active ML model version from `models/model_metadata.json`
    and ensures exactly one row has `is_active = True`.
    """
    path = metadata_path or DEFAULT_METADATA_PATH
    if not os.path.exists(path):
        raise FileNotFoundError(f"Model metadata not found: {path}")

    with open(path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    eval_m = meta.get("evaluation_metrics", {})
    cal = meta.get("calibration_info", {})
    version = str(meta["model_version"])
    model_id = str(meta.get("model_id", "ridge"))
    model_name = str(meta.get("model_name", "Ridge Regression"))
    fingerprint = str(meta["dataset_fingerprint"])
    training_date = _parse_iso_utc(meta.get("training_timestamp_utc"))
    supported_categories = {
        "crops": list(meta.get("supported_crops", [])),
        "soils": list(meta.get("supported_soils", [])),
    }

    existing = session.execute(
        select(ModelVersion).where(ModelVersion.version == version)
    ).scalar_one_or_none()

    # Deactivate other active rows and flush first so PostgreSQL partial unique index never collides
    if existing is None:
        session.execute(
            update(ModelVersion).where(ModelVersion.is_active.is_(True)).values(is_active=False)
        )
        session.flush()

        row = ModelVersion(
            model_name=model_id,
            version=version,
            algorithm=model_name,
            dataset_fingerprint=fingerprint,
            training_date=training_date,
            r2_score=_to_decimal(eval_m.get("r2_score")),
            mae=_to_decimal(eval_m.get("mae")),
            rmse=_to_decimal(eval_m.get("rmse")),
            interval_coverage=_to_decimal(cal.get("achieved_p10_p90_coverage_pct")),
            supported_categories=supported_categories,
            units_verified=bool(meta.get("units_verified", False)),
            is_active=True,
        )
        session.add(row)
        session.flush()
        logger.info("Seeded active model_version=%s (%s).", version, model_id)
        return row

    session.execute(
        update(ModelVersion)
        .where(ModelVersion.is_active.is_(True), ModelVersion.id != existing.id)
        .values(is_active=False)
    )
    session.flush()

    existing.model_name = model_id
    existing.algorithm = model_name
    existing.dataset_fingerprint = fingerprint
    existing.training_date = training_date
    existing.r2_score = _to_decimal(eval_m.get("r2_score"))
    existing.mae = _to_decimal(eval_m.get("mae"))
    existing.rmse = _to_decimal(eval_m.get("rmse"))
    existing.interval_coverage = _to_decimal(cal.get("achieved_p10_p90_coverage_pct"))
    existing.supported_categories = supported_categories
    existing.units_verified = bool(meta.get("units_verified", False))
    existing.is_active = True
    session.flush()
    logger.info("Updated active model_version=%s (%s).", version, model_id)
    return existing


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
    if not init_db():
        raise SystemExit("DATABASE_URL is not configured; cannot seed model_versions.")
    with session_scope() as session:
        row = seed_active_model(session)
        print(
            f"[db.seed] OK | active model={row.model_name} v{row.version} "
            f"| units_verified={row.units_verified} | r2={row.r2_score}"
        )


if __name__ == "__main__":
    main()
