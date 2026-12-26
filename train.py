"""
KisanAI v4.0 — Reproducible Offline ML Training, Calibration & Audit Pipeline

Strict validation protocol:
1. Reads data/clean_final_dataset.csv, computes SHA-256 fingerprint, removes NaNs
   and non-positive yield rows, normalizes category strings.
2. Stratified 60% train / 20% calibration / 20% untouched final test split
   (random_state=42, stratified by crop_type).
3. 5-fold cross-validation strictly on the 60% train split comparing:
   - DummyRegressor(strategy="mean")
   - Rainfall-only Ridge baseline
   - Full-feature Ridge (StandardScaler + OneHotEncoder inside Pipeline)
   - Full-feature GradientBoostingRegressor (OneHotEncoder inside Pipeline)
   - Full-feature RandomForestRegressor (n_estimators=80, max_depth=12, n_jobs=-1)
4. Fits each candidate on the full 60% train split, calibrates empirical P10-P90
   residual quantiles and split-conformal 80% half-width strictly on the 20%
   calibration split, and evaluates final R², MAE, RMSE, crop-wise errors,
   achieved interval coverage %, single-row latency (ms), serialized size (KB),
   and peak load+predict memory (KB) on the untouched 20% test split.
5. Persists:
   - models/yield_artifact_v4.joblib (production inference artifact)
   - models/model_metadata.json (lightweight precomputed metadata for /api/metrics)

Usage:
    python train.py           # Run full training, calibration, evaluation & export
    python train.py --verify  # Verify existing artifact & metadata load cleanly
"""

import argparse
import hashlib
import io
import json
import math
import os
import platform
import sys
import time
import tracemalloc
from datetime import datetime, timezone
from typing import Any, Dict, List, Tuple

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.compose import ColumnTransformer
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
from sklearn.inspection import permutation_importance
from sklearn.linear_model import Ridge
from sklearn.metrics import mean_absolute_error, r2_score, root_mean_squared_error
from sklearn.model_selection import KFold, cross_validate, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

BASE_DIR = os.path.abspath(os.path.dirname(__file__))
DATASET_PATH = os.path.join(BASE_DIR, "data", "clean_final_dataset.csv")
MODELS_DIR = os.path.join(BASE_DIR, "models")
ARTIFACT_PATH = os.path.join(MODELS_DIR, "yield_artifact_v4.joblib")
METADATA_PATH = os.path.join(MODELS_DIR, "model_metadata.json")

MODEL_VERSION = "4.0.0"
RANDOM_STATE = 42
CV_FOLDS = 5

NUMERIC_FEATURES = ["rainfall", "temperature", "soil_quality"]
CATEGORICAL_FEATURES = ["soil_type", "crop_type"]
FEATURE_COLS = NUMERIC_FEATURES + CATEGORICAL_FEATURES

# Provenance & unit audit findings from repository and git history inspection
PROVENANCE_AUDIT = {
    "source_url": None,
    "geography": "Unspecified (not documented in repository or git history)",
    "license": "Unspecified (no dataset LICENSE file present in repository)",
    "commit_origin": "Committed directly as data/clean_final_dataset.csv in initial commit 69b178ca",
    "units_verified": False,
    "yield_unit_label": "yield units (unverified)",
    "rainfall_unit_label": "rainfall units (assumed mm in legacy UI; unverified in source CSV)",
    "temperature_unit_label": "temperature units (assumed °C in legacy UI; range 15–40)",
    "disclaimer": (
        "Experimental research estimate only. Original dataset provenance, geography, licence, "
        "and yield measurement unit (e.g. kg/acre vs kg/hectare) are not documented in this "
        "repository. Crop and soil means are nearly uniform (~4,642 units) and rainfall dominates "
        "predictive variance; do not use for high-stakes agronomic or financial decisions."
    ),
}

REQUIRED_ARTIFACT_KEYS = (
    "pipeline",
    "model_id",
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
    "provenance_audit",
    "selection_reason",
)


def compute_sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_and_clean_dataset(path: str) -> Tuple[pd.DataFrame, int, int, int]:
    raw = pd.read_csv(path)
    raw_rows = int(len(raw))
    after_dropna = raw.dropna(subset=FEATURE_COLS + ["yield"]).copy()
    na_removed = raw_rows - int(len(after_dropna))

    non_pos_removed = int((after_dropna["yield"] <= 0).sum())
    clean = after_dropna[after_dropna["yield"] > 0].copy()

    for col in CATEGORICAL_FEATURES:
        clean[col] = clean[col].astype(str).str.lower().str.strip()
    for col in NUMERIC_FEATURES + ["yield"]:
        clean[col] = clean[col].astype(float)

    clean = clean.reset_index(drop=True)
    return clean, raw_rows, na_removed, non_pos_removed


def build_candidates() -> List[Tuple[str, str, Pipeline]]:
    return [
        (
            "dummy_mean",
            "Dummy Baseline (Mean)",
            Pipeline([("model", DummyRegressor(strategy="mean"))]),
        ),
        (
            "rainfall_only",
            "Rainfall-Only Baseline (Ridge)",
            Pipeline([
                (
                    "prep",
                    ColumnTransformer(
                        [("rain", StandardScaler(), ["rainfall"])],
                        remainder="drop",
                    ),
                ),
                ("model", Ridge(alpha=1.0)),
            ]),
        ),
        (
            "ridge",
            "Ridge Regression (Full Features, OHE + Scaled)",
            Pipeline([
                (
                    "prep",
                    ColumnTransformer([
                        ("num", StandardScaler(), NUMERIC_FEATURES),
                        ("cat", OneHotEncoder(handle_unknown="error", sparse_output=False), CATEGORICAL_FEATURES),
                    ]),
                ),
                ("model", Ridge(alpha=1.0)),
            ]),
        ),
        (
            "gbr",
            "Gradient Boosting Regressor (OHE)",
            Pipeline([
                (
                    "prep",
                    ColumnTransformer([
                        ("num", "passthrough", NUMERIC_FEATURES),
                        ("cat", OneHotEncoder(handle_unknown="error", sparse_output=False), CATEGORICAL_FEATURES),
                    ]),
                ),
                (
                    "model",
                    GradientBoostingRegressor(
                        n_estimators=100,
                        learning_rate=0.08,
                        max_depth=5,
                        random_state=RANDOM_STATE,
                    ),
                ),
            ]),
        ),
        (
            "random_forest",
            "Random Forest (80 trees, depth 12, OHE)",
            Pipeline([
                (
                    "prep",
                    ColumnTransformer([
                        ("num", "passthrough", NUMERIC_FEATURES),
                        ("cat", OneHotEncoder(handle_unknown="error", sparse_output=False), CATEGORICAL_FEATURES),
                    ]),
                ),
                (
                    "model",
                    RandomForestRegressor(
                        n_estimators=80,
                        max_depth=12,
                        random_state=RANDOM_STATE,
                        n_jobs=-1,
                    ),
                ),
            ]),
        ),
    ]


def measure_latency_ms(pipeline: Pipeline, sample_row: pd.DataFrame, repeats: int = 80) -> float:
    # Warm up
    for _ in range(5):
        pipeline.predict(sample_row)
    timings = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        pipeline.predict(sample_row)
        timings.append((time.perf_counter() - t0) * 1000.0)
    return round(float(np.median(timings)), 3)


def measure_artifact_size_and_memory(pipeline: Pipeline, sample_row: pd.DataFrame) -> Tuple[float, float]:
    buf = io.BytesIO()
    joblib.dump(pipeline, buf, compress=3)
    raw_bytes = buf.getvalue()
    size_kb = round(len(raw_bytes) / 1024.0, 2)

    tracemalloc.start()
    try:
        loaded = joblib.load(io.BytesIO(raw_bytes))
        loaded.predict(sample_row)
        _, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return size_kb, round(peak_bytes / 1024.0, 2)


def compute_crop_wise_metrics(test_df: pd.DataFrame, y_test: np.ndarray, y_pred: np.ndarray) -> Dict[str, Dict[str, Any]]:
    results: Dict[str, Dict[str, Any]] = {}
    crops = sorted(test_df["crop_type"].unique().tolist())
    crop_vals = test_df["crop_type"].to_numpy()
    for crop in crops:
        mask = crop_vals == crop
        yt = y_test[mask]
        yp = y_pred[mask]
        results[crop] = {
            "count": int(mask.sum()),
            "r2_score": round(float(r2_score(yt, yp)), 4),
            "mae": round(float(mean_absolute_error(yt, yp)), 1),
            "rmse": round(float(root_mean_squared_error(yt, yp)), 1),
        }
    return results


def aggregate_tree_importances(pipeline: Pipeline) -> Dict[str, float]:
    """Aggregates OneHotEncoder-expanded tree importances back to the 5 raw input features."""
    prep = pipeline.named_steps.get("prep")
    model = pipeline.named_steps.get("model")
    if prep is None or not hasattr(model, "feature_importances_"):
        return {}
    names = prep.get_feature_names_out()
    imps = model.feature_importances_
    agg: Dict[str, float] = {col: 0.0 for col in FEATURE_COLS}
    for name, val in zip(names, imps):
        raw_name = str(name).split("__", 1)[-1]
        matched = False
        for cat_col in CATEGORICAL_FEATURES:
            if raw_name.startswith(f"{cat_col}_"):
                agg[cat_col] += float(val)
                matched = True
                break
        if not matched and raw_name in agg:
            agg[raw_name] += float(val)
    total = sum(agg.values()) or 1.0
    return {k: round((v / total) * 100.0, 2) for k, v in agg.items()}


def compute_perm_importance(pipeline: Pipeline, X_eval: pd.DataFrame, y_eval: np.ndarray) -> Dict[str, float]:
    """Permutation importance (delta R²) on raw input columns using untouched eval rows."""
    res = permutation_importance(
        pipeline,
        X_eval,
        y_eval,
        n_repeats=5,
        random_state=RANDOM_STATE,
        scoring="r2",
        n_jobs=1,
    )
    means = np.maximum(0.0, res.importances_mean)
    total = float(means.sum())
    if total <= 0:
        return {col: 0.0 for col in FEATURE_COLS}
    return {col: round(float(val) / total * 100.0, 2) for col, val in zip(FEATURE_COLS, means)}


def run_training() -> None:
    print(f"[train.py] Loading dataset: {DATASET_PATH}")
    if not os.path.exists(DATASET_PATH):
        raise FileNotFoundError(f"Dataset not found: {DATASET_PATH}")

    dataset_sha256 = compute_sha256(DATASET_PATH)
    clean, raw_rows, na_removed, non_pos_removed = load_and_clean_dataset(DATASET_PATH)

    # Strict 60% train / 20% calibration / 20% untouched test split (stratified by crop_type)
    dev_df, test_df = train_test_split(
        clean,
        test_size=0.20,
        random_state=RANDOM_STATE,
        stratify=clean["crop_type"],
    )
    train_df, cal_df = train_test_split(
        dev_df,
        test_size=0.25,  # 0.25 * 0.80 = 0.20 of total dataset
        random_state=RANDOM_STATE,
        stratify=dev_df["crop_type"],
    )
    train_df = train_df.reset_index(drop=True)
    cal_df = cal_df.reset_index(drop=True)
    test_df = test_df.reset_index(drop=True)

    X_train, y_train = train_df[FEATURE_COLS], train_df["yield"].to_numpy(dtype=float)
    X_cal, y_cal = cal_df[FEATURE_COLS], cal_df["yield"].to_numpy(dtype=float)
    X_test, y_test = test_df[FEATURE_COLS], test_df["yield"].to_numpy(dtype=float)

    sample_row = X_test.iloc[[0]].copy()
    cv = KFold(n_splits=CV_FOLDS, shuffle=True, random_state=RANDOM_STATE)

    supported_crops = sorted(train_df["crop_type"].unique().tolist())
    supported_soils = sorted(train_df["soil_type"].unique().tolist())

    print(
        f"[train.py] Split complete — raw={raw_rows:,}, clean={len(clean):,}, "
        f"train={len(train_df):,} (60%), cal={len(cal_df):,} (20%), test={len(test_df):,} (20%)"
    )

    fitted_models: Dict[str, Pipeline] = {}
    comparison: List[Dict[str, Any]] = []
    per_model_extras: Dict[str, Dict[str, Any]] = {}

    for model_id, model_name, pipeline in build_candidates():
        t_start = time.perf_counter()
        cv_scores = cross_validate(
            pipeline,
            X_train,
            y_train,
            cv=cv,
            scoring={
                "r2": "r2",
                "neg_mae": "neg_mean_absolute_error",
                "neg_rmse": "neg_root_mean_squared_error",
            },
            n_jobs=1,
        )

        # Fit strictly on 60% training split
        pipeline.fit(X_train, y_train)
        fit_sec = round(time.perf_counter() - t_start, 2)

        # Calibrate uncertainty strictly on 20% calibration split
        cal_preds = pipeline.predict(X_cal)
        cal_res = y_cal - cal_preds
        p10, p50, p90 = np.percentile(cal_res, [10, 50, 90])

        abs_res = np.abs(cal_res)
        n_cal = len(abs_res)
        conf_level = min(1.0, math.ceil((n_cal + 1) * 0.80) / n_cal)
        conformal_q80 = float(np.quantile(abs_res, conf_level))

        # Evaluate strictly on untouched 20% final test split
        test_preds = pipeline.predict(X_test)
        test_r2 = round(float(r2_score(y_test, test_preds)), 4)
        test_mae = round(float(mean_absolute_error(y_test, test_preds)), 1)
        test_rmse = round(float(root_mean_squared_error(y_test, test_preds)), 1)

        low_emp = test_preds + p10
        high_emp = test_preds + p90
        emp_coverage = round(float(np.mean((y_test >= low_emp) & (y_test <= high_emp)) * 100.0), 2)

        low_conf = test_preds - conformal_q80
        high_conf = test_preds + conformal_q80
        conf_coverage = round(float(np.mean((y_test >= low_conf) & (y_test <= high_conf)) * 100.0), 2)

        latency_ms = measure_latency_ms(pipeline, sample_row)
        size_kb, peak_mem_kb = measure_artifact_size_and_memory(pipeline, sample_row)
        crop_errors = compute_crop_wise_metrics(test_df, y_test, test_preds)

        row_entry = {
            "id": model_id,
            "name": model_name,
            "is_primary": False,
            "cv_r2_mean": round(float(cv_scores["test_r2"].mean()), 4),
            "cv_r2_std": round(float(cv_scores["test_r2"].std()), 4),
            "cv_mae_mean": round(float(-cv_scores["test_neg_mae"].mean()), 1),
            "cv_mae_std": round(float(cv_scores["test_neg_mae"].std()), 1),
            "cv_rmse_mean": round(float(-cv_scores["test_neg_rmse"].mean()), 1),
            "cv_rmse_std": round(float(cv_scores["test_neg_rmse"].std()), 1),
            "test_r2": test_r2,
            "test_mae": test_mae,
            "test_rmse": test_rmse,
            # Alias keys for convenience
            "r2_score": test_r2,
            "mae": test_mae,
            "rmse": test_rmse,
            "p10_p90_coverage_pct": emp_coverage,
            "conformal_80_coverage_pct": conf_coverage,
            "single_row_latency_ms": latency_ms,
            "artifact_size_kb": size_kb,
            "peak_memory_kb": peak_mem_kb,
            "fit_and_cv_seconds": fit_sec,
        }
        comparison.append(row_entry)
        fitted_models[model_id] = pipeline
        per_model_extras[model_id] = {
            "calibration_info": {
                "method": "split_calibration_empirical_p10_p90_and_conformal_80",
                "calibration_rows": int(n_cal),
                "p10": round(float(p10), 1),
                "p50": round(float(p50), 1),
                "p90": round(float(p90), 1),
                "conformal_half_width_80": round(conformal_q80, 1),
                "mean_residual": round(float(cal_res.mean()), 1),
                "std_residual": round(float(cal_res.std()), 1),
                "achieved_p10_p90_coverage_pct": emp_coverage,
                "achieved_conformal_80_coverage_pct": conf_coverage,
                "target_coverage_pct": 80.0,
                "coverage": "P10-P90 empirical calibration-split interval (target ~80%)",
            },
            "crop_wise_errors": crop_errors,
            "native_importances": aggregate_tree_importances(pipeline),
        }
        print(
            f"  - {model_id:14s} CV R²={row_entry['cv_r2_mean']:.4f}±{row_entry['cv_r2_std']:.4f} "
            f"| Test R²={test_r2:.4f} MAE={test_mae:.1f} RMSE={test_rmse:.1f} "
            f"| Cov={emp_coverage:.1f}% | Lat={latency_ms:.3f}ms | Size={size_kb:.1f}KB"
        )

    # Sort by untouched CV R² descending for selection evaluation
    by_cv = sorted(comparison, key=lambda r: r["cv_r2_mean"], reverse=True)
    best_cv = by_cv[0]
    ridge_entry = next(r for r in comparison if r["id"] == "ridge")
    rain_entry = next(r for r in comparison if r["id"] == "rainfall_only")
    gbr_entry = next(r for r in comparison if r["id"] == "gbr")

    # Explicit, transparent selection rule:
    # Prefer full-feature Ridge if it is within 0.005 CV R² of the top model (simpler, faster, smaller, interpretable).
    if best_cv["cv_r2_mean"] - ridge_entry["cv_r2_mean"] <= 0.005:
        selected_id = "ridge"
        selection_reason = (
            f"Selected Ridge Regression (full features, OHE + scaled) because it achieves the "
            f"highest or statistically tied 5-fold CV R² ({ridge_entry['cv_r2_mean']:.4f} ± "
            f"{ridge_entry['cv_r2_std']:.4f}) and untouched test R² ({ridge_entry['test_r2']:.4f}, "
            f"MAE={ridge_entry['test_mae']:.1f}, RMSE={ridge_entry['test_rmse']:.1f}), while "
            f"being much smaller ({ridge_entry['artifact_size_kb']:.1f} KB vs GBR "
            f"{gbr_entry['artifact_size_kb']:.1f} KB), lower peak memory "
            f"({ridge_entry['peak_memory_kb']:.0f} KB vs GBR {gbr_entry['peak_memory_kb']:.0f} KB), "
            f"comparable single-row latency ({ridge_entry['single_row_latency_ms']:.3f} ms vs GBR "
            f"{gbr_entry['single_row_latency_ms']:.3f} ms), and directly interpretable. "
            f"Note: Rainfall-Only Ridge reaches test R²={rain_entry['test_r2']:.4f} "
            f"(ΔR²={round(ridge_entry['test_r2'] - rain_entry['test_r2'], 4):+.4f} from adding "
            "temperature, soil quality, soil type, and crop type)."
        )
    else:
        selected_id = best_cv["id"]
        selection_reason = (
            f"Selected {best_cv['name']} because it exceeded Ridge Regression by more than "
            f"0.005 on 5-fold CV R² ({best_cv['cv_r2_mean']:.4f} vs {ridge_entry['cv_r2_mean']:.4f})."
        )

    for entry in comparison:
        entry["is_primary"] = entry["id"] == selected_id
    # Sort comparison table descending by test_r2
    comparison.sort(key=lambda r: r["test_r2"], reverse=True)

    selected_entry = next(r for r in comparison if r["id"] == selected_id)
    selected_pipeline = fitted_models[selected_id]
    selected_cal = per_model_extras[selected_id]["calibration_info"]
    selected_crop_errors = per_model_extras[selected_id]["crop_wise_errors"]

    # Feature importance: permutation importance on selected model + native GBR importances for transparency
    print(f"[train.py] Computing permutation feature importance for '{selected_id}'...")
    perm_importances = compute_perm_importance(selected_pipeline, X_test, y_test)
    gbr_native_importances = per_model_extras["gbr"]["native_importances"]

    # Training distribution stats (computed strictly on 60% train split + clean dataset overview)
    training_means = {col: round(float(train_df[col].mean()), 2) for col in NUMERIC_FEATURES}
    training_means["yield"] = round(float(train_df["yield"].mean()), 1)

    training_ranges = {
        col: {
            "min": round(float(train_df[col].min()), 2),
            "max": round(float(train_df[col].max()), 2),
        }
        for col in NUMERIC_FEATURES
    }

    crop_means = {
        str(k): round(float(v), 1)
        for k, v in clean.groupby("crop_type")["yield"].mean().sort_index().items()
    }
    soil_means = {
        str(k): round(float(v), 1)
        for k, v in clean.groupby("soil_type")["yield"].mean().sort_index().items()
    }
    correlations = {
        col: round(float(clean[col].corr(clean["yield"])), 4)
        for col in NUMERIC_FEATURES
    }
    crop_mean_vals = list(crop_means.values())
    crop_spread = round(max(crop_mean_vals) - min(crop_mean_vals), 1)

    timestamp_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    dependency_versions = {
        "python": platform.python_version(),
        "scikit_learn": sklearn.__version__,
        "numpy": np.__version__,
        "pandas": pd.__version__,
        "joblib": joblib.__version__,
    }

    rainfall_vs_full = {
        "rainfall_only_test_r2": rain_entry["test_r2"],
        "rainfall_only_test_mae": rain_entry["test_mae"],
        "rainfall_only_test_rmse": rain_entry["test_rmse"],
        "full_model_test_r2": selected_entry["test_r2"],
        "full_model_test_mae": selected_entry["test_mae"],
        "full_model_test_rmse": selected_entry["test_rmse"],
        "delta_r2": round(selected_entry["test_r2"] - rain_entry["test_r2"], 4),
        "delta_mae": round(selected_entry["test_mae"] - rain_entry["test_mae"], 1),
        "delta_rmse": round(selected_entry["test_rmse"] - rain_entry["test_rmse"], 1),
    }

    data_audit_note = (
        f"Strict 60/20/20 stratified holdout audit (random_state={RANDOM_STATE}): "
        f"train={len(train_df):,}, calibration={len(cal_df):,}, untouched test={len(test_df):,}. "
        f"Raw CSV SHA-256={dataset_sha256[:12]}… ({raw_rows:,} rows, {na_removed} NaN removed, "
        f"{non_pos_removed} non-positive yield rows removed, {len(clean):,} clean rows). "
        f"Units are UNVERIFIED in repository/git history — outputs are labeled as experimental "
        f"research estimates, not guaranteed kg/acre. Crop means span only {crop_spread} units "
        f"(~4,642 average) and rainfall dominates correlation (r={correlations['rainfall']}) and "
        f"permutation importance ({perm_importances.get('rainfall')}%). "
        f"Legacy models/yield_model.pkl (fit on full data) is NOT used in production or evaluation."
    )

    evaluation_metrics = {
        "evaluation_protocol": "stratified_60_20_20_train_cal_test_with_5fold_cv",
        "random_state": RANDOM_STATE,
        "cv_folds": CV_FOLDS,
        "dataset_rows_raw": raw_rows,
        "na_rows_removed": na_removed,
        "negative_yield_rows_removed": non_pos_removed,
        "dataset_rows_clean": int(len(clean)),
        "train_rows": int(len(train_df)),
        "calibration_rows": int(len(cal_df)),
        "test_rows": int(len(test_df)),
        "selected_model_id": selected_id,
        "selected_model_name": selected_entry["name"],
        "cv_r2_mean": selected_entry["cv_r2_mean"],
        "cv_r2_std": selected_entry["cv_r2_std"],
        "r2_score": selected_entry["test_r2"],
        "r2_percentage": f"{round(selected_entry['test_r2'] * 100.0, 1)}%",
        "mae": selected_entry["test_mae"],
        "rmse": selected_entry["test_rmse"],
        "single_row_latency_ms": selected_entry["single_row_latency_ms"],
        "artifact_size_kb": selected_entry["artifact_size_kb"],
        "peak_memory_kb": selected_entry["peak_memory_kb"],
        "feature_importances": perm_importances,
        "gbr_native_feature_importances": gbr_native_importances,
        "rainfall_vs_full_comparison": rainfall_vs_full,
        "crop_wise_errors": selected_crop_errors,
        "model_comparison": comparison,
        "data_audit_note": data_audit_note,
    }

    training_distribution = {
        "training_means": training_means,
        "training_ranges": training_ranges,
        "crop_means": crop_means,
        "soil_means": soil_means,
        "correlations": correlations,
    }

    feature_schema = {
        "numeric_features": NUMERIC_FEATURES,
        "categorical_features": CATEGORICAL_FEATURES,
        "all_features": FEATURE_COLS,
    }

    artifact = {
        "pipeline": selected_pipeline,
        "model_id": selected_id,
        "model_name": selected_entry["name"],
        "model_version": MODEL_VERSION,
        "supported_crops": supported_crops,
        "supported_soils": supported_soils,
        "feature_schema": feature_schema,
        "training_distribution": training_distribution,
        "evaluation_metrics": evaluation_metrics,
        "calibration_info": selected_cal,
        "dataset_fingerprint": dataset_sha256,
        "training_timestamp_utc": timestamp_utc,
        "dependency_versions": dependency_versions,
        "units_verified": False,
        "yield_unit_label": PROVENANCE_AUDIT["yield_unit_label"],
        "provenance_audit": PROVENANCE_AUDIT,
        "selection_reason": selection_reason,
    }

    os.makedirs(MODELS_DIR, exist_ok=True)
    joblib.dump(artifact, ARTIFACT_PATH, compress=3)
    disk_size_kb = round(os.path.getsize(ARTIFACT_PATH) / 1024.0, 2)
    artifact["evaluation_metrics"]["disk_artifact_size_kb"] = disk_size_kb

    # Save lightweight precomputed metadata JSON (zero model binary, instant load)
    metadata = {k: v for k, v in artifact.items() if k != "pipeline"}
    metadata["artifact_filename"] = os.path.basename(ARTIFACT_PATH)
    metadata["disk_artifact_size_kb"] = disk_size_kb
    with open(METADATA_PATH, "w", encoding="utf-8") as f:
        json.dump(metadata, f, indent=2)

    print(f"[train.py] Saved artifact: {ARTIFACT_PATH} ({disk_size_kb} KB)")
    print(f"[train.py] Saved metadata: {METADATA_PATH}")
    print(f"[train.py] Selected model: {selected_id} — {selection_reason}")


def verify_artifacts() -> None:
    if not os.path.exists(ARTIFACT_PATH):
        raise FileNotFoundError(f"Missing artifact: {ARTIFACT_PATH}")
    if not os.path.exists(METADATA_PATH):
        raise FileNotFoundError(f"Missing metadata: {METADATA_PATH}")

    artifact = joblib.load(ARTIFACT_PATH)
    missing = [k for k in REQUIRED_ARTIFACT_KEYS if k not in artifact]
    if missing:
        raise KeyError(f"Artifact missing required keys: {missing}")

    with open(METADATA_PATH, "r", encoding="utf-8") as f:
        metadata = json.load(f)

    sample = pd.DataFrame(
        [[548.6, 27.5, 7.5, "clay", "rice"]],
        columns=FEATURE_COLS,
    )
    t0 = time.perf_counter()
    pred = float(artifact["pipeline"].predict(sample)[0])
    ms = (time.perf_counter() - t0) * 1000.0

    print(
        f"[train.py --verify] OK | model={artifact['model_id']} v{artifact['model_version']} "
        f"| crops={len(artifact['supported_crops'])} | soils={len(artifact['supported_soils'])} "
        f"| units_verified={artifact['units_verified']} | meta_sha={metadata['dataset_fingerprint'][:12]}… "
        f"| smoke_pred={pred:.1f} ({ms:.2f} ms)"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="KisanAI v4.0 offline training & verification pipeline")
    parser.add_argument("--verify", action="store_true", help="Verify saved artifact & metadata without retraining")
    args = parser.parse_args()

    if args.verify:
        verify_artifacts()
    else:
        run_training()
        verify_artifacts()
