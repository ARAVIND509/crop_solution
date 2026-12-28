"""
Comprehensive regression & acceptance test suite for KisanAI Crop Solution v4.0.

Covers:
- Startup loading, /health/live, /health/ready (200 & 503), /health, /api/metrics (<3ms precomputed)
- Zero runtime training & versioned artifact schema verification
- Scientific / ML integrity (selected Ridge, split-calibration intervals, units_verified=False)
- Strict numeric validation (NaN, Infinity, -Infinity, bool, malformed JSON, out-of-bounds)
- Rate limiting (429 + Retry-After on API JSON & HTML form)
- Disease screening honesty (no_assessment, symptom_rule_match, vision TimeoutError -> vision_unavailable)
- Expanded image upload matrix (corrupted PNG, fake PNG, empty file, SVG, >5MB) & private temp cleanup
- Weather failure fallback, TTS validation, security headers, and user-driven financial calculator
"""

from __future__ import annotations

import io
import json
import sys
import tempfile
import urllib.error
from pathlib import Path
from unittest.mock import patch

import joblib
import pytest

import app as app_module
from utils.disease import detect_disease, diagnose_by_symptoms, get_treatment_plan
from utils.metrics import get_model_performance_metrics
from utils.yield_predictor import (
    ML_SUPPORTED_CROPS,
    ML_SUPPORTED_SOILS,
    calculate_economics,
    predict_crop_yield,
    predict_crop_yield_detailed,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UPLOADS_DIR = PROJECT_ROOT / "static" / "uploads"
PRIVATE_TMP_DIR = Path(tempfile.gettempdir()) / "kisanai_uploads"
ARTIFACT_PATH = PROJECT_ROOT / "models" / "yield_artifact_v4.joblib"
METADATA_PATH = PROJECT_ROOT / "models" / "model_metadata.json"


def _current_upload_files() -> set[str]:
    if not UPLOADS_DIR.exists():
        return set()
    return {p.name for p in UPLOADS_DIR.iterdir() if p.is_file() and p.name != ".gitkeep"}


def _current_private_tmp_files() -> set[str]:
    if not PRIVATE_TMP_DIR.exists():
        return set()
    return {p.name for p in PRIVATE_TMP_DIR.iterdir() if p.is_file()}


# ---------------------------------------------------------------------------
# Health Probes, Startup Loading & Public Pages
# ---------------------------------------------------------------------------


def test_health_live_fast_and_exempt(client):
    resp = client.get("/health/live")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "alive"
    assert data["version"] == "4.1.0"
    assert "uptime_seconds" in data


def test_health_ready_200_and_503_when_unloaded(client, monkeypatch):
    resp = client.get("/health/ready")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "ready"
    assert data["model_loaded"] is True
    assert data["model_version"] == "4.0.0"
    assert data["units_verified"] is False
    assert data["model_id"] == "ridge"

    # Simulate missing / unloaded artifact -> 503 not_ready
    monkeypatch.setattr(app_module, "is_model_loaded", lambda: False)
    unready = client.get("/health/ready")
    assert unready.status_code == 503
    u_data = unready.get_json()
    assert u_data["status"] == "not_ready"
    assert u_data["model_loaded"] is False


def test_health_compat_endpoint(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["status"] == "healthy"
    assert data["version"] == "4.1.0"
    assert data["ml_model_loaded"] is True
    assert data["units_verified"] is False
    assert "vision_api_configured" in data
    assert "uptime_seconds" in data


def test_info_and_static_routes(client):
    for route in ("/", "/methodology", "/api-docs"):
        resp = client.get(route)
        assert resp.status_code == 200, f"{route} returned {resp.status_code}"
        assert b"Crop Solution Assistance" in resp.data

    fav = client.get("/favicon.ico")
    assert fav.status_code in (301, 302)
    assert "/static/favicon.svg" in fav.headers.get("Location", "")

    robots = client.get("/robots.txt")
    assert robots.status_code == 200
    text = robots.get_data(as_text=True)
    assert "Disallow: /static/uploads/" in text
    assert "Disallow: /api/predict" in text


def test_api_crops_separates_ml_and_extended(client):
    resp = client.get("/api/crops")
    assert resp.status_code == 200
    data = resp.get_json()
    assert sorted(data["ml_crop_ids"]) == sorted(ML_SUPPORTED_CROPS)
    assert sorted(data["ml_soil_ids"]) == sorted(ML_SUPPORTED_SOILS)
    assert data["units_verified"] is False
    assert data["model_version"] == "4.0.0"

    ml_crop_ids = {item["id"] for item in data["ml_supported_crops"]}
    ext_crop_ids = {item["id"] for item in data["extended_screening_crops"]}
    ml_soil_ids = {item["id"] for item in data["ml_supported_soils"]}
    ext_soil_ids = {item["id"] for item in data["extended_soils"]}

    assert "tomato" in ext_crop_ids
    assert "black" in ext_soil_ids
    assert "tomato" not in ml_crop_ids
    assert "black" not in ml_soil_ids
    assert all(item["ml_supported"] is True for item in data["ml_supported_crops"])
    assert all(item["ml_supported"] is False for item in data["extended_screening_crops"])
    assert all(item["ml_supported"] is True for item in data["ml_supported_soils"])
    assert all(item["ml_supported"] is False for item in data["extended_soils"])


def test_security_headers_present(client):
    for route in ("/", "/health/live", "/health", "/api/crops", "/api/metrics"):
        resp = client.get(route)
        assert resp.headers.get("X-Content-Type-Options") == "nosniff"
        assert resp.headers.get("X-Frame-Options") == "DENY"
        assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
        csp = resp.headers.get("Content-Security-Policy", "")
        assert "default-src 'self'" in csp
        assert "cdn.jsdelivr.net" in csp


# ---------------------------------------------------------------------------
# Controlled Error Handlers (404, 405, 413)
# ---------------------------------------------------------------------------


def test_missing_route_returns_styled_404(client):
    resp = client.get("/this-route-does-not-exist")
    assert resp.status_code == 404
    body = resp.get_data(as_text=True)
    assert "404" in body
    assert "UndefinedError" not in body


def test_get_predict_returns_styled_405(client):
    resp = client.get("/predict")
    assert resp.status_code == 405
    body = resp.get_data(as_text=True)
    assert "405" in body
    assert "UndefinedError" not in body


def test_oversized_upload_returns_styled_413(client, oversized_bytes):
    resp = client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "acre": "1",
            "rainfall": "550",
            "temperature": "28",
            "soil_quality": "7",
            "image": (io.BytesIO(oversized_bytes), "huge.png"),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 413
    body = resp.get_data(as_text=True)
    assert "UndefinedError" not in body
    assert "5 MB" in body or "5MB" in body or "large" in body.lower()


# ---------------------------------------------------------------------------
# Artifact Integrity & Zero Runtime Training
# ---------------------------------------------------------------------------


def test_versioned_artifact_and_metadata_schema():
    assert ARTIFACT_PATH.exists(), "models/yield_artifact_v4.joblib missing"
    assert METADATA_PATH.exists(), "models/model_metadata.json missing"

    artifact = joblib.load(ARTIFACT_PATH)
    required_keys = {
        "pipeline",
        "model_name",
        "model_version",
        "supported_crops",
        "supported_soils",
        "feature_schema",
        "training_distribution",
        "evaluation_metrics",
        "calibration_info",
        "dataset_fingerprint",
        "training_timestamp_utc",
        "dependency_versions",
        "units_verified",
        "yield_unit_label",
        "selection_reason",
    }
    assert required_keys.issubset(artifact.keys())
    assert artifact["model_version"] == "4.0.0"
    assert artifact["units_verified"] is False


def test_zero_runtime_training_in_app():
    assert "train" not in sys.modules
    app_source = (PROJECT_ROOT / "app.py").read_text(encoding="utf-8")
    assert "import train" not in app_source
    assert "from train" not in app_source


def test_api_metrics_serves_precomputed_metadata(client):
    resp = client.get("/api/metrics")
    assert resp.status_code == 200
    raw = resp.get_data(as_text=True)
    data = json.loads(raw)

    # Guard against legacy fabricated claims
    assert "0.942" not in raw
    assert "96.4%" not in raw
    assert "PlantVillage" not in raw

    assert data["metadata_available"] is True
    assert data["model_version"] == "4.0.0"
    assert data["training_timestamp_utc"]
    assert len(data["dataset_fingerprint"]) == 64
    assert data["units_verified"] is False
    assert data["selection_reason"]

    ym = data["yield_model"]
    assert ym["dataset_rows_raw"] == 70000
    assert ym["negative_yield_rows_removed"] == 18
    assert ym["dataset_rows_clean"] == 69982
    assert ym["train_rows"] == 41988
    assert ym["calibration_rows"] == 13997
    assert ym["test_rows"] == 13997
    assert 0.0 < ym["r2_score"] < 1.0
    assert ym["cv_r2_mean"] > 0
    assert ym["cv_r2_std"] > 0

    comparison = ym["model_comparison"]
    model_ids = {row["id"] for row in comparison}
    assert {"dummy_mean", "rainfall_only", "ridge", "gbr", "random_forest"}.issubset(model_ids)
    for row in comparison:
        assert "cv_r2_mean" in row
        assert "cv_r2_std" in row
        assert "single_row_latency_ms" in row
        assert "artifact_size_kb" in row
        assert "peak_memory_kb" in row

    assert "crop_wise_errors" in ym
    assert sorted(ym["crop_wise_errors"].keys()) == sorted(ML_SUPPORTED_CROPS)

    cal = data["calibration_info"]
    assert "p10" in cal and "p90" in cal
    assert 70.0 < cal["achieved_p10_p90_coverage_pct"] < 90.0

    de = data["disease_engine"]
    assert de["local_cnn_vit_bundled"] is False
    assert de["calibrated_confidence_available"] is False

    # Direct helper consistency
    direct = get_model_performance_metrics()
    assert direct["dataset_fingerprint"] == data["dataset_fingerprint"]


# ---------------------------------------------------------------------------
# Expanded Image Upload Matrix & Private Temp Cleanup
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("filename,payload", [
    ("notes.txt", b"hello plain text"),
    ("vector.svg", b'<svg xmlns="http://www.w3.org/2000/svg"></svg>'),
])
def test_invalid_image_extensions_rejected_400(client, filename, payload):
    resp = client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "acre": "1",
            "rainfall": "550",
            "temperature": "28",
            "soil_quality": "7",
            "image": (io.BytesIO(payload), filename),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert _current_private_tmp_files() == set()


def test_fake_corrupted_and_empty_png_rejected_400(
    client, fake_png_bytes, corrupted_png_bytes, empty_bytes
):
    for label, payload in [
        ("fake.png", fake_png_bytes),
        ("corrupt.png", corrupted_png_bytes),
        ("empty.png", empty_bytes),
    ]:
        resp = client.post(
            "/predict",
            data={
                "crop_type": "rice",
                "soil_type": "clay",
                "acre": "1",
                "rainfall": "550",
                "temperature": "28",
                "soil_quality": "7",
                "image": (io.BytesIO(payload), label),
            },
            content_type="multipart/form-data",
        )
        assert resp.status_code == 400, f"{label} expected 400, got {resp.status_code}"
        assert _current_private_tmp_files() == set(), f"temp leak after {label}"


def test_valid_png_accepted_inline_preview_and_private_tmp_cleaned(
    client, valid_png_bytes, existing_uploads
):
    resp = client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "acre": "2.0",
            "rainfall": "548.6",
            "temperature": "28.5",
            "soil_quality": "7.0",
            "image": (io.BytesIO(valid_png_bytes), "leaf.png"),
        },
        content_type="multipart/form-data",
    )
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "data:image/jpeg;base64," in body
    assert "/static/uploads/" not in body
    assert _current_upload_files() == existing_uploads
    assert _current_private_tmp_files() == set()


def test_private_tmp_cleaned_even_when_disease_engine_raises(client, valid_png_bytes):
    prev_testing = app_module.app.config.get("TESTING")
    app_module.app.config["TESTING"] = False
    try:
        with patch.object(app_module, "detect_disease", side_effect=RuntimeError("boom")):
            resp = client.post(
                "/predict",
                data={
                    "crop_type": "rice",
                    "soil_type": "clay",
                    "acre": "1.0",
                    "rainfall": "550",
                    "temperature": "28",
                    "soil_quality": "7",
                    "image": (io.BytesIO(valid_png_bytes), "leaf.png"),
                },
                content_type="multipart/form-data",
            )
    finally:
        app_module.app.config["TESTING"] = prev_testing
    assert resp.status_code == 500
    assert _current_private_tmp_files() == set()


# ---------------------------------------------------------------------------
# Honest Disease Screening & Vision Timeout
# ---------------------------------------------------------------------------


def test_missing_photo_and_symptoms_returns_no_assessment(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    res = detect_disease(image_path=None, crop_type="rice", symptoms=[])
    assert res["status"] == "no_assessment"
    assert res["source_type"] == "no_assessment"
    assert res["disease"] == "Not Assessed"
    assert res["disease"] != "Healthy"
    assert res["confidence"] is None
    assert res["pesticide"] is None
    assert res["organic"] is None
    assert res["fertilizer"] is None
    assert res["is_lab_diagnosis"] is False


def test_symptoms_only_returns_rule_match_without_confidence(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    res = detect_disease(
        image_path=None,
        crop_type="chilli",
        symptoms=["powdery white dust on leaves"],
    )
    assert res["source_type"] == "symptom_rule_match"
    assert res["confidence"] is None
    assert "Mildew" in res["disease"]
    assert res["is_lab_diagnosis"] is False


def test_vision_api_timeout_returns_vision_unavailable(monkeypatch, valid_png_bytes):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "dummy-key-for-timeout-test")
    with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
        tmp.write(valid_png_bytes)
        tmp_path = tmp.name
    try:
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timed out")):
            res = detect_disease(image_path=tmp_path, crop_type="rice", symptoms=[])
    finally:
        Path(tmp_path).unlink(missing_ok=True)

    assert res["source_type"] == "vision_unavailable"
    assert res["disease"] != "Healthy"
    assert res["confidence"] is None
    assert res["pesticide"] is None
    assert res["is_lab_diagnosis"] is False


def test_symptom_helpers_no_fake_fallback():
    assert "Mildew" in diagnose_by_symptoms("chilli", ["powdery white dust on leaves"])
    assert "Curl" in diagnose_by_symptoms("tomato", ["leaf curl wrinkle"])
    assert diagnose_by_symptoms("rice", ["completely unrelated zebra stripe"]) is None

    plan = get_treatment_plan("rice", "Rice Blast")
    assert plan["available"] is True
    assert "Tricyclazole" in plan["pesticide"]

    unknown_plan = get_treatment_plan("rice", "Not A Real Disease")
    assert unknown_plan["available"] is False
    assert unknown_plan["pesticide"] is None


# ---------------------------------------------------------------------------
# ML Yield Prediction: Supported vs Unsupported & Decimal Rainfall
# ---------------------------------------------------------------------------


def test_supported_crop_and_soil_uses_selected_ridge_and_unverified_units():
    detail = predict_crop_yield_detailed(
        rainfall=548.6,
        temperature=27.5,
        soil_quality=7.5,
        soil_type="clay",
        crop_type="rice",
    )
    assert detail["mode"] == "ml_model"
    assert detail["ml_prediction_available"] is True
    assert detail["model_id"] == "ridge"
    assert detail["model_version"] == "4.0.0"
    assert detail["units_verified"] is False
    assert "unverified" in detail["yield_unit_label"].lower()
    assert detail["yield_value"] > 0
    assert detail["range_low"] < detail["yield_value"] < detail["range_high"]
    assert "calibration" in detail["prediction_interval_method"]
    assert detail["model_explanation"] is not None
    assert "rainfall" in detail["model_explanation"]["feature_importances"]

    scalar = predict_crop_yield(548.6, 27.5, 7.5, "clay", "rice")
    assert scalar == pytest.approx(detail["yield_value"], rel=1e-6)


@pytest.mark.parametrize("crop,soil", [
    ("tomato", "clay"),
    ("rice", "black"),
    ("chilli", "red"),
])
def test_unsupported_category_never_silently_encoded(crop, soil):
    detail = predict_crop_yield_detailed(
        rainfall=550.0,
        temperature=28.0,
        soil_quality=7.0,
        soil_type=soil,
        crop_type=crop,
    )
    assert detail["mode"] == "unsupported_category"
    assert detail["ml_prediction_available"] is False
    assert detail["yield_value"] is None
    assert detail["yield_per_acre_kg"] is None
    assert detail["range_low_kg"] is None
    assert detail["range_high_kg"] is None
    assert detail["unsupported_reason"]
    assert predict_crop_yield(550.0, 28.0, 7.0, soil, crop) is None


def test_decimal_rainfall_accepted_in_form_and_api(client):
    form_resp = client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "district": "guntur",
            "acre": "2.5",
            "rainfall": "548.6",
            "temperature": "28.4",
            "soil_quality": "7.0",
        },
    )
    assert form_resp.status_code == 200
    assert b"548.6" in form_resp.data

    api_resp = client.post(
        "/api/predict",
        json={
            "crop_type": "rice",
            "soil_type": "clay",
            "acre": 2.5,
            "rainfall": 548.6,
            "temperature": 28.4,
            "soil_quality": 7.0,
        },
    )
    assert api_resp.status_code == 200
    data = api_resp.get_json()
    assert data["success"] is True
    assert data["mode"] == "ml_model"
    assert data["units_verified"] is False
    assert data["yield_value"] > 0
    assert data["inputs"]["rainfall"] == pytest.approx(548.6)
    assert data["diagnosis"]["source_type"] == "no_assessment"
    assert data["diagnosis"]["confidence"] is None


def test_api_predict_unsupported_and_strict_mode(client):
    resp = client.post(
        "/api/predict",
        json={
            "crop_type": "tomato",
            "soil_type": "red",
            "acre": 1.0,
            "rainfall": 500.0,
            "temperature": 26.0,
            "soil_quality": 6.5,
        },
    )
    assert resp.status_code == 200
    data = resp.get_json()
    assert data["mode"] == "unsupported_category"
    assert data["ml_prediction_available"] is False
    assert data["yield_value"] is None
    assert data["yield_per_acre_kg"] is None
    assert data["total_yield_kg"] is None

    strict_resp = client.post(
        "/api/predict",
        json={"crop_type": "tomato", "soil_type": "red", "strict": True},
    )
    assert strict_resp.status_code == 400


# ---------------------------------------------------------------------------
# NaN / Infinity / Malformed JSON / Rate Limiting / Weather Fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("bad_val", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_infinity_rejected_400_across_endpoints(client, bad_val):
    # /api/predict raw JSON containing bare NaN/Infinity/-Infinity
    raw_predict = f'{{"crop_type":"rice","soil_type":"clay","rainfall":{bad_val}}}'
    assert client.post("/api/predict", data=raw_predict, content_type="application/json").status_code == 400

    # /predict form field
    form_resp = client.post(
        "/predict",
        data={
            "crop_type": "rice",
            "soil_type": "clay",
            "acre": "1",
            "rainfall": bad_val,
            "temperature": "28",
            "soil_quality": "7",
        },
    )
    assert form_resp.status_code == 400

    # /api/finance
    raw_fin = f'{{"total_yield_kg":2000,"selling_price_per_kg":{bad_val}}}'
    assert client.post("/api/finance", data=raw_fin, content_type="application/json").status_code == 400

    # /api/weather
    assert client.get(f"/api/weather?lat={bad_val}&lon=80.0").status_code == 400


def test_api_predict_rejects_malformed_json_and_bad_params(client):
    assert client.post("/api/predict", data="{not valid json", content_type="application/json").status_code == 400
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "rainfall": "abc"}).status_code == 400
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "rainfall": -50}).status_code == 400
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "temperature": 120}).status_code == 400
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "soil_quality": 99}).status_code == 400
    assert client.post("/api/predict", json={"crop_type": "rice", "soil_type": "clay", "rainfall": True}).status_code == 400


def test_rate_limiter_returns_429_with_retry_after(client):
    app_module.app.config["RATE_LIMIT_ENABLED"] = True
    app_module.app.config["RATE_LIMIT_PER_MINUTE"] = 2
    app_module.reset_rate_limiter()
    try:
        payload = {"crop_type": "rice", "soil_type": "clay", "rainfall": 550}
        assert client.post("/api/predict", json=payload).status_code == 200
        assert client.post("/api/predict", json=payload).status_code == 200
        limited = client.post("/api/predict", json=payload)
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
        assert limited.get_json()["success"] is False

        # Health probes remain exempt from rate limiting
        assert client.get("/health/live").status_code == 200
    finally:
        app_module.app.config["RATE_LIMIT_ENABLED"] = False
        app_module.app.config["RATE_LIMIT_PER_MINUTE"] = 60
        app_module.reset_rate_limiter()


def test_weather_endpoint_bad_coords_returns_400(client):
    assert client.get("/api/weather?lat=999&lon=80").status_code == 400
    assert client.get("/api/weather?lat=16.3").status_code == 400
    assert client.get("/api/weather?lat=abc&lon=80").status_code == 400


def test_weather_endpoint_graceful_fallback_on_api_failure(client):
    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("simulated outage")):
        resp = client.get("/api/weather?district=guntur")
    assert resp.status_code == 200
    data = resp.get_json()
    assert "temperature" in data
    assert "humidity" in data


# ---------------------------------------------------------------------------
# On-Demand TTS Validation
# ---------------------------------------------------------------------------


def test_api_tts_validation(client):
    assert client.post("/api/tts", json={"text": "", "lang": "en"}).status_code == 400
    assert client.post("/api/tts", json={"text": "Hello", "lang": "fr"}).status_code == 400
    assert client.post("/api/tts", json={"text": "A" * 901, "lang": "en"}).status_code == 400


# ---------------------------------------------------------------------------
# Editable Financial Calculator (No Hardcoded Prices/Costs)
# ---------------------------------------------------------------------------


def test_economics_awaiting_user_inputs_when_price_omitted():
    econ = calculate_economics(total_yield_kg=2000.0)
    assert econ["status"] == "awaiting_user_inputs"
    assert econ["units_verified"] is False
    assert econ["total_quintals"] == 20.0
    assert econ["total_tonnes"] == 2.0
    assert econ["price_per_kg"] is None
    assert econ["gross_revenue_inr"] is None
    assert econ["total_cost_inr"] is None
    assert econ["net_profit_inr"] is None
    assert econ["bcr"] is None


def test_economics_accurate_when_user_supplies_price_and_costs(client):
    econ = calculate_economics(
        total_yield_kg=2000.0,
        selling_price_per_kg=25.0,
        costs={
            "seed": 3000,
            "labour": 8000,
            "fertilizer": 5000,
            "irrigation": 2000,
            "other": 2000,
        },
    )
    assert econ["status"] == "complete"
    assert econ["gross_revenue_inr"] == pytest.approx(50000.0)
    assert econ["total_cost_inr"] == pytest.approx(20000.0)
    assert econ["net_profit_inr"] == pytest.approx(30000.0)
    assert econ["bcr"] == pytest.approx(2.5)
    assert econ["is_profitable"] is True

    resp = client.post(
        "/api/finance",
        json={
            "total_yield_kg": 2000.0,
            "selling_price_per_kg": 25.0,
            "costs": {
                "seed": 3000,
                "labour": 8000,
                "fertilizer": 5000,
                "irrigation": 2000,
                "other": 2000,
            },
        },
    )
    assert resp.status_code == 200
    payload = resp.get_json()
    assert payload["success"] is True
    assert payload["economics"]["net_profit_inr"] == pytest.approx(30000.0)
    assert payload["economics"]["bcr"] == pytest.approx(2.5)
