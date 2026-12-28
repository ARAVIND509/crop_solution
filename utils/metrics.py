"""
Crop AI Precomputed Metadata & Evaluation Reader (v4.0)

ZERO runtime training, ZERO CSV loading. Reads precomputed metrics strictly from
models/model_metadata.json generated offline by `python train.py`.
"""

import json
import logging
import os
import threading
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
METADATA_PATH = os.path.join(_BASE_DIR, "models", "model_metadata.json")
ARTIFACT_PATH = os.path.join(_BASE_DIR, "models", "yield_artifact_v4.joblib")
LEGACY_MODEL_PATH = os.path.join(_BASE_DIR, "models", "yield_model.pkl")

_lock = threading.Lock()
_metadata_cache: Optional[Dict[str, Any]] = None


def load_precomputed_metadata(force: bool = False) -> Optional[Dict[str, Any]]:
    """Loads models/model_metadata.json once (thread-safe). Never trains or reads CSV."""
    global _metadata_cache
    if _metadata_cache is not None and not force:
        return _metadata_cache

    with _lock:
        if _metadata_cache is not None and not force:
            return _metadata_cache
        if not os.path.exists(METADATA_PATH):
            logger.warning("Precomputed metadata not found at %s", METADATA_PATH)
            _metadata_cache = None
            return None
        try:
            with open(METADATA_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return None
            _metadata_cache = data
            return _metadata_cache
        except Exception as exc:
            logger.warning("Failed to read %s: %s", METADATA_PATH, exc)
            _metadata_cache = None
            return None


def get_model_performance_metrics() -> Dict[str, Any]:
    """
    Returns precomputed holdout evaluation, CV benchmarks, split-calibration intervals,
    provenance audit, and disease-engine honesty metadata in < 2 ms.
    """
    meta = load_precomputed_metadata()
    vision_enabled = bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())
    legacy_present = os.path.exists(LEGACY_MODEL_PATH)

    disease_engine = {
        "mode": (
            "AI-Assisted Vision Screening + Symptom Rule Matching"
            if vision_enabled
            else "Symptom Rule Matching (No Local Vision Model)"
        ),
        "vision_api_configured": vision_enabled,
        "local_cnn_vit_bundled": False,
        "calibrated_confidence_available": False,
        "crops_covered": 6,
        "note": (
            "No custom CNN/ViT weights are bundled locally, and no fabricated confidence "
            "percentages are produced. When ANTHROPIC_API_KEY is configured, leaf photos "
            "are sent for uncalibrated AI-assisted screening; on timeout or missing key, "
            "image-only submissions return 'vision_unavailable'. Missing photo and symptoms "
            "returns 'no_assessment'."
        ),
    }

    if meta is None:
        return {
            "metadata_available": False,
            "model_version": None,
            "training_timestamp_utc": None,
            "dataset_fingerprint": None,
            "units_verified": False,
            "yield_unit_label": "yield units (unverified)",
            "selection_reason": None,
            "yield_model": {
                "metadata_available": False,
                "model_loaded": False,
                "algorithm": "Unavailable — run python train.py to build models/model_metadata.json",
                "evaluation_protocol": None,
                "legacy_model_present": legacy_present,
                "dataset_rows_raw": 0,
                "dataset_rows_clean": 0,
                "negative_yield_rows_removed": 0,
                "crops_in_csv": [],
                "soils_in_csv": [],
                "r2_score": None,
                "mae": None,
                "rmse": None,
                "mae_kg_per_acre": None,
                "rmse_kg_per_acre": None,
                "model_comparison": [],
                "calibration_info": None,
                "residual_quantiles_kg": None,
                "feature_importances": {},
                "crop_wise_errors": {},
                "data_audit_note": (
                    "Precomputed metadata file models/model_metadata.json is missing. "
                    "Run `python train.py` offline to generate validated artifacts."
                ),
            },
            "disease_engine": disease_engine,
            "system_health": {
                "status": "Degraded — Metadata Missing",
                "api_version": "4.0.0",
                "metadata_loaded": False,
            },
        }

    eval_m = meta.get("evaluation_metrics", {})
    dist = meta.get("training_distribution", {})
    cal = meta.get("calibration_info", {})
    model_id = meta.get("model_id")
    model_name = meta.get("model_name")
    model_version = meta.get("model_version", "4.0.0")
    units_verified = bool(meta.get("units_verified", False))
    yield_unit_label = meta.get("yield_unit_label", "yield units (unverified)")

    yield_model = {
        "metadata_available": True,
        "model_loaded": os.path.exists(ARTIFACT_PATH),
        "model_id": model_id,
        "model_name": model_name,
        "algorithm": f"{model_name} (v{model_version})",
        "model_version": model_version,
        "model_source": f"artifact_v4_{model_id}",
        "evaluation_protocol": eval_m.get("evaluation_protocol"),
        "random_state": eval_m.get("random_state"),
        "cv_folds": eval_m.get("cv_folds"),
        "training_timestamp_utc": meta.get("training_timestamp_utc"),
        "dataset_fingerprint": meta.get("dataset_fingerprint"),
        "dependency_versions": meta.get("dependency_versions", {}),
        "units_verified": units_verified,
        "yield_unit_label": yield_unit_label,
        "provenance_audit": meta.get("provenance_audit", {}),
        "selection_reason": meta.get("selection_reason"),
        "legacy_model_present": legacy_present,
        "legacy_model_warning": (
            "Legacy models/yield_model.pkl (previously fit on full data) is retained only as an "
            "inactive historical file and is NOT used for runtime inference or evaluation."
            if legacy_present
            else None
        ),
        "dataset_rows_raw": eval_m.get("dataset_rows_raw", 0),
        "na_rows_removed": eval_m.get("na_rows_removed", 0),
        "negative_yield_rows_removed": eval_m.get("negative_yield_rows_removed", 0),
        "dataset_rows_clean": eval_m.get("dataset_rows_clean", 0),
        "train_rows": eval_m.get("train_rows", 0),
        "calibration_rows": eval_m.get("calibration_rows", 0),
        "test_rows": eval_m.get("test_rows", 0),
        "crops_in_csv": meta.get("supported_crops", []),
        "soils_in_csv": meta.get("supported_soils", []),
        "crop_means": dist.get("crop_means", {}),
        "soil_means": dist.get("soil_means", {}),
        "correlations": dist.get("correlations", {}),
        "training_means": dist.get("training_means", {}),
        "training_ranges": dist.get("training_ranges", {}),
        "cv_r2_mean": eval_m.get("cv_r2_mean"),
        "cv_r2_std": eval_m.get("cv_r2_std"),
        "r2_score": eval_m.get("r2_score"),
        "r2_percentage": eval_m.get("r2_percentage"),
        "mae": eval_m.get("mae"),
        "rmse": eval_m.get("rmse"),
        # Compatibility keys
        "mae_kg_per_acre": eval_m.get("mae"),
        "rmse_kg_per_acre": eval_m.get("rmse"),
        "single_row_latency_ms": eval_m.get("single_row_latency_ms"),
        "artifact_size_kb": eval_m.get("artifact_size_kb"),
        "disk_artifact_size_kb": meta.get("disk_artifact_size_kb"),
        "peak_memory_kb": eval_m.get("peak_memory_kb"),
        "feature_importances": eval_m.get("feature_importances", {}),
        "gbr_native_feature_importances": eval_m.get("gbr_native_feature_importances", {}),
        "rainfall_vs_full_comparison": eval_m.get("rainfall_vs_full_comparison", {}),
        "crop_wise_errors": eval_m.get("crop_wise_errors", {}),
        "calibration_info": cal,
        "residual_quantiles_kg": cal,
        "model_comparison": eval_m.get("model_comparison", []),
        "data_audit_note": eval_m.get("data_audit_note", ""),
    }

    return {
        "metadata_available": True,
        "model_id": model_id,
        "model_name": model_name,
        "model_version": model_version,
        "training_timestamp_utc": meta.get("training_timestamp_utc"),
        "dataset_fingerprint": meta.get("dataset_fingerprint"),
        "units_verified": units_verified,
        "yield_unit_label": yield_unit_label,
        "provenance_audit": meta.get("provenance_audit", {}),
        "selection_reason": meta.get("selection_reason"),
        "calibration_info": cal,
        "yield_model": yield_model,
        "disease_engine": disease_engine,
        "system_health": {
            "status": "Operational",
            "api_version": "4.0.0",
            "metadata_loaded": True,
        },
    }


def calculate_climate_stress(
    rainfall: float,
    temperature: float,
    training_mean_rain: Optional[float] = None,
    training_mean_temp: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Illustrative deviation check against precomputed training means.
    Explicitly labeled 'illustrative_unvalidated' — not a calibrated agronomic threshold.
    """
    meta = load_precomputed_metadata()
    means = meta.get("training_distribution", {}).get("training_means", {}) if meta else {}
    ref_rain = training_mean_rain if training_mean_rain is not None else means.get("rainfall", 548.7)
    ref_temp = training_mean_temp if training_mean_temp is not None else means.get("temperature", 27.5)

    return {
        "validation_status": "illustrative_unvalidated",
        "reference_rainfall": ref_rain,
        "reference_temperature": ref_temp,
        "rainfall_delta": round(float(rainfall) - float(ref_rain), 1),
        "temperature_delta": round(float(temperature) - float(ref_temp), 1),
        "disclaimer": (
            "Simple comparison against the CSV training mean, not a validated crop-specific "
            "agronomic stress threshold."
        ),
    }


def generate_full_crop_ai_metrics(
    rainfall: float,
    temperature: float,
    include_illustrative: bool = False,
) -> Dict[str, Any]:
    """Returns transparent metadata without fabricated health/suitability/ROI scores."""
    out: Dict[str, Any] = {
        "validation_status": "validated_ml_only" if not include_illustrative else "illustrative_unvalidated",
        "crop_health_index": None,
        "soil_suitability": None,
        "financial_roi": None,
        "climate_comparison": None,
        "note": (
            "Unvalidated heuristic health-index, soil-suitability, and default cost-of-cultivation "
            "scores are excluded from default output. Use user-entered financial inputs for "
            "Revenue/Cost/Profit/BCR calculations."
        ),
    }
    if include_illustrative:
        out["climate_comparison"] = calculate_climate_stress(
            rainfall=rainfall,
            temperature=temperature,
        )
    return out
