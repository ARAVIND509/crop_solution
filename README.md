# KisanAI — Crop Intelligence & Yield Forecasting Platform (v4.0.0)

KisanAI is a bilingual (**English / తెలుగు**) agricultural decision-support web application and REST API built with Flask and scikit-learn. It is engineered around **scientific honesty, strict runtime reliability, and upload privacy**:

- **Zero runtime training / zero CSV reads:** An offline reproducible pipeline ([`train.py`](train.py)) exports a versioned artifact (`models/yield_artifact_v4.joblib`, `4.84 KB`) and precomputed metadata (`models/model_metadata.json`). The web app loads once at startup (`~23 ms` model load) and serves `/health/live`, `/health/ready`, `/health`, and `/api/metrics` in **< 3 ms**.
- **Honest dataset disclosure:** Original dataset provenance, geography, license, and yield measurement unit (`kg/acre` vs `kg/hectare`) are **not documented** in this repository or its git history. Outputs are explicitly marked **`units_verified: false`** (`"yield units (unverified)"`) as **experimental research estimates**.
- **Private uploads & strict hardening:** Uploaded leaf images are validated by extension, size (`5 MB`), pixel guard (`25M`), and Pillow magic bytes, stripped of EXIF metadata, processed in a private temp directory deleted immediately in `finally:`, and previewed via inline `data:image/jpeg;base64,...` URIs. Nothing is ever persisted in `static/uploads/`.

---

## Honest Capabilities Matrix

| Capability | Status | Backing Implementation |
| --- | --- | --- |
| **Yield Forecasting** (6 crops × 6 soils) | **Experimental ML Estimate (`units_verified: false`)** | `Ridge Regression` (full features, OHE + scaled) selected via 60/20/20 stratified holdout + 5-fold CV; split-calibration P10–P90 interval (`80.56%` test coverage) |
| **Extended Crops & Soils** (`tomato`, `chilli`, `black`, `red`, etc.) | **Refused for ML (`unsupported_category`)** | Explicitly returns `yield_value: null` instead of silently encoding unknown labels to `0` |
| **Leaf Photo Screening (With `ANTHROPIC_API_KEY`)** | **Uncalibrated AI-Assisted Screening** | Sends validated, EXIF-stripped image to Anthropic Vision API; timeout/network errors cleanly return `vision_unavailable`; `confidence: null` |
| **Leaf Photo Screening (No API Key)** | **Honest `vision_unavailable`** | Validates magic bytes & deletes temp file; makes no guessed disease diagnosis or pesticide prescription |
| **Symptom Screening** (`chilli`, `cotton`, `groundnut`, `maize`, `rice`, `tomato`) | **Rule-Based Screening** | Curated keyword matching labeled *"Possible condition (rule-based screening — not a lab diagnosis)"*; `confidence: null` |
| **No Photo & No Symptoms** | **Honest `no_assessment`** | Returns `"Not Assessed"`, zero automatic pesticide prescriptions, general hygiene guidance only |
| **Live Weather** | **External Proxy + Fallback** | Open-Meteo API with coordinate bounds & `NaN`/`Infinity` checks and graceful offline fallback |
| **Financial Calculator** | **User-Driven (Zero Assumed Prices)** | Computes Gross Revenue, Total Cost, Net Profit, and BCR strictly from user-supplied inputs |
| **Bilingual Audio Advisory (`EN` / `తెలుగు`)** | **On-Demand TTS + Web Speech Fallback** | `POST /api/tts` with atomic MP3 writes, MD5 cache (cap 40 files), and browser Web Speech fallback |

> **What is NOT claimed:** KisanAI does **not** bundle a local CNN/ViT model, does **not** claim 96%+ PlantVillage accuracy, does **not** guarantee `kg/acre` units without provenance verification, and does **not** output fabricated disease confidence percentages.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Offline ["Offline Reproducible Training (train.py)"]
        CSV[data/clean_final_dataset.csv<br/>SHA-256: aa287d68980d…] --> SPLIT[Stratified 60/20/20<br/>Train / Cal / Untouched Test]
        SPLIT --> CV[5-Fold CV & Model Selection<br/>Selected: Ridge Regression]
        CV --> ART[models/yield_artifact_v4.joblib<br/>4.84 KB]
        CV --> META[models/model_metadata.json]
    end

    U[Farmer / API Client] -->|HTTPS / Form / JSON| F[Flask App + CSP + Rate Limiter]

    subgraph Startup ["Startup Load Only (Zero Runtime Training)"]
        ART --> YP[utils/yield_predictor.py]
        META --> MT[utils/metrics.py]
    end

    subgraph Runtime ["Request Validation & Privacy Layer"]
        F --> V1[math.isfinite / bool / bounds / JSON check]
        F --> V2[Image Guard: Ext + 5MB + Pillow verify + EXIF Strip]
        V2 --> TMP[Private Temp Dir -> Deleted in finally]
        V2 --> B64[Inline 480px Base64 Data URI Preview]
    end

    V1 --> YP
    YP -->|6x6 CSV Supported| PRED[Ridge Prediction + Split-Cal P10-P90]
    YP -->|Other Crop/Soil| UNSUP[unsupported_category]
    V1 --> EC[User-Supplied Economics]
    TMP --> DS[utils/disease.py]
    F --> WX[utils/weather.py -> Open-Meteo]
    F --> TTS[utils/tts.py -> Atomic gTTS Cache]

    PRED & UNSUP & EC & DS & WX & MT --> OUT[Result UI / REST JSON / Chart.js]
```

---

## Dataset Audit, Model Selection & Split Calibration

All metrics below are reproduced from [`models/model_metadata.json`](models/model_metadata.json) generated by `python train.py` at **`2026-12-26T12:07:50Z`**.

### Provenance & Integrity Audit
- **Source file:** `data/clean_final_dataset.csv` (committed in initial commit `69b178ca`)
- **SHA-256 fingerprint:** `aa287d68980d9765a113100c138af49d1cf933e6515f16a28a0f773e7c9f7ad5`
- **Rows:** `70,000` raw, `0` NaN removed, `18` non-positive yield rows removed → **`69,982` clean rows**
- **Split protocol (`random_state=42`, stratified by `crop_type`):**
  - Train (used for 5-fold CV + fitting): **`41,988` rows (60%)**
  - Calibration (used for P10–P90 & conformal quantiles): **`13,997` rows (20%)**
  - Untouched final test (final evaluation only): **`13,997` rows (20%)**
- **Supported categories only:**
  - Crops (`6`): `barley`, `cotton`, `maize`, `rice`, `soybean`, `wheat`
  - Soils (`6`): `chalky`, `clay`, `loam`, `peaty`, `sandy`, `silt`
- **Units & provenance status:** `source_url: null`, geography & license unspecified, **`units_verified: false`**, `yield_unit_label: "yield units (unverified)"`.
- **Legacy artifact:** `models/yield_model.pkl` (previously fit on full data) is **excluded from production and evaluation**.

### 5-Model Comparison (5-Fold CV on 60% Train → Untouched 20% Test)

| Model | 5-Fold CV R² (mean ± std) | Test R² | Test MAE | Test RMSE | P10–P90 Cov | Latency | Pipeline Size | Peak Mem | Role |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **Ridge Regression (OHE + Scaled)** | **`0.5873 ± 0.0060`** | **`0.5880`** | **`885.7`** | **`1081.6`** | **`80.56%`** | `5.150 ms` | **`1.56 KB`** | **`1069.11 KB`** | **Selected** |
| Gradient Boosting Regressor (OHE) | `0.5841 ± 0.0060` | `0.5853` | `888.7` | `1085.3` | `80.37%` | `5.149 ms` | `142.28 KB` | `2638.04 KB` | Benchmark |
| Rainfall-Only Baseline (Ridge) | `0.5791 ± 0.0063` | `0.5824` | `892.5` | `1089.0` | `80.69%` | `2.360 ms` | `1.04 KB` | `1067.88 KB` | Baseline |
| Random Forest (`80` trees, depth `12`) | `0.5766 ± 0.0059` | `0.5790` | `895.4` | `1093.4` | `80.12%` | `48.243 ms` | `7263.33 KB` | `26870.78 KB` | Benchmark |
| Dummy Baseline (Mean) | `-0.0001 ± 0.0001` | `-0.0001` | `1383.2` | `1685.3` | `80.35%` | `0.076 ms` | `0.52 KB` | `1066.70 KB` | Baseline |

### Why Ridge Was Selected Over GBR & Random Forest
1. **Highest generalization score** on both 5-fold CV (`0.5873`) and untouched test (`0.5880`, `MAE 885.7`, `RMSE 1081.6`).
2. **~91× smaller pipeline** (`1.56 KB` vs GBR `142.28 KB`; disk artifact `models/yield_artifact_v4.joblib` is `4.84 KB`).
3. **2.5× lower peak memory** (`1069.11 KB` vs GBR `2638.04 KB`), comparable inference latency (`5.150 ms`), and **directly interpretable** linear coefficients.
4. **Rainfall dominance insight:** Rainfall-only Ridge already achieves test **`R² = 0.5824`** — adding temperature, soil quality, soil type, and crop type yields only **`ΔR² = +0.0056`** (`ΔMAE = -6.8`, `ΔRMSE = -7.4`).

### Feature Importance & Split-Calibration Intervals
- **Permutation Importance (Ridge):** `rainfall: 98.8%`, `temperature: 1.19%`, `soil_quality: 0.0%`, `soil_type: 0.0%`, `crop_type: 0.0%`
- **GBR Native Importance (reference):** `rainfall: 97.15%`, `temperature: 2.42%`, `crop_type: 0.2%`, `soil_type: 0.12%`, `soil_quality: 0.11%`
- **Split-Calibration Residual Quantiles (`13,997` calibration rows):**
  - `p10 = -1508.4`, `p50 = -23.7`, `p90 = +1471.2`
  - `conformal_half_width_80 = 1489.4`
  - Achieved untouched test coverage: **`80.56%`** (P10–P90 empirical) / **`80.4%`** (symmetric conformal-80), target `80.0%`.

### Crop-Wise Untouched Test Performance (Ridge)

| Crop | Test Rows | R² Score | MAE | RMSE |
| --- | :---: | :---: | :---: | :---: |
| `wheat` | `2,354` | `0.6003` | `873.2` | `1067.7` |
| `barley` | `2,306` | `0.5969` | `878.6` | `1073.2` |
| `cotton` | `2,363` | `0.5941` | `886.5` | `1085.7` |
| `soybean` | `2,318` | `0.5846` | `879.3` | `1070.0` |
| `maize` | `2,333` | `0.5825` | `897.9` | `1095.6` |
| `rice` | `2,323` | `0.5685` | `898.5` | `1097.1` |

Reproduce or verify anytime:

```bash
python train.py --verify   # CI verification (loads artifact + metadata)
python train.py            # Full reproducible offline retrain + export
```

---

## Security, Privacy & Operational Hardening

- **Private upload handling:** Extension allowlist (`png`, `jpg`, `jpeg`, `webp`), `5 MB` cap, `MAX_IMAGE_PIXELS=25M`, Pillow `verify()` magic bytes (rejects renamed text, corrupted headers, empty files, and SVG), `exif_transpose`, max `1600px` resize, EXIF/metadata stripping via pixel copy, temp storage in `tempfile.gettempdir()/kisanai_uploads`, and guaranteed deletion in `finally:` (even when `detect_disease()` raises). Preview is inline `data:image/jpeg;base64,...` (`<=480px`).
- **Strict numeric validation:** Rejects `NaN`, `Infinity`, `-Infinity` (`math.isfinite`), booleans, malformed JSON, and out-of-bounds values with controlled `400` responses across `/predict`, `/api/predict`, `/api/finance`, and `/api/weather`.
- **Sliding-window rate limiter:** Thread-safe per-IP limiter (`RATE_LIMIT_ENABLED=True`, `RATE_LIMIT_PER_MINUTE=60` via env) protecting `/api/predict`, `POST /predict`, `/api/tts`, `/api/weather`, and `/api/finance`. Returns **`429 Too Many Requests`** with `Retry-After` (JSON on `/api/*`, styled HTML on `/predict`). Health probes are exempt.
- **Security headers on all responses:** `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, `Permissions-Policy: geolocation=(self), camera=(self)`, and strict `Content-Security-Policy` (`'self'`, `cdn.jsdelivr.net`, `fonts.googleapis.com`, `fonts.gstatic.com`, `data:`, `blob:`, `api.open-meteo.com`).
- **Atomic TTS cache:** `tempfile.mkstemp` + `os.replace`, cleaning `.tmp`/0-byte files and capping cache size at 40 files.

---

## REST API & Health Endpoints

| Method | Endpoint | Purpose | Responses |
| :---: | --- | --- | --- |
| `GET` | `/health/live` | Fast liveness probe (exempt from rate limit, never touches ML) | `200` JSON |
| `GET` | `/health/ready` | Readiness probe (verifies `models/yield_artifact_v4.joblib` loaded) | `200` ready, `503` not ready |
| `GET` | `/health` | Lightweight compatibility status endpoint | `200` JSON |
| `GET` | `/api/metrics` | Serves precomputed `models/model_metadata.json` (`< 3 ms`) | `200` JSON, `503` missing |
| `GET` | `/api/crops` | Lists ML-supported vs extended screening crops/soils + artifact info | `200` JSON |
| `POST` | `/api/predict` | Yield estimate (`yield_value`, `units_verified: false`), economics, screening (`strict: true` → `400` on unsupported) | `200` JSON, `400`, `429` |
| `POST` | `/api/finance` | User-supplied Revenue / Cost / Net Profit / BCR calculator | `200` JSON, `400`, `429` |
| `GET` | `/api/weather` | Open-Meteo proxy (`?district=guntur` or `?lat=16.3&lon=80.4`) with fallback | `200` JSON, `400`, `429` |
| `POST` | `/api/tts` | On-demand bilingual TTS (`{"text": "...", "lang": "en"\|"te"}`, max 900 chars) | `200` JSON, `400`, `429`, `503` |
| `GET` | `/` | Main bilingual analysis UI | `200` HTML |
| `POST` | `/predict` | Form submission + optional private leaf photo screening | `200` HTML, `400`, `413`, `429` |
| `GET` | `/methodology` | Live Model Insights & dataset audit dashboard | `200` HTML |
| `GET` | `/api-docs` | Interactive REST API documentation | `200` HTML |
| `GET` | `/favicon.ico` / `/robots.txt` | SVG icon redirect (`301`) & crawler disallows (`200`) | `301` / `200` |

---

## Local Setup, Deployment & Rollback

### Local Development & Tests
```bash
git clone <your-repo-url>
cd crop_solution
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Verify precomputed ML artifact & run full test suite
python train.py --verify
python -m pytest -v

# Optional: enable AI-assisted vision screening
export ANTHROPIC_API_KEY="your-key-here"   # PowerShell: $env:ANTHROPIC_API_KEY="..."

# Run dev server
python app.py
```

### Docker
```bash
docker compose up --build
```
`Dockerfile` uses a non-root `appuser`, sets `HEALTHCHECK` on `/health/live`, and launches Gunicorn with `--workers 2 --threads 4 --preload --timeout 60`.

### Render Staging Blueprint (`render.yaml`)
> Intentionally configured as a **separate staging service** (`kisanai-v4-staging`, branch `release/kisanai-v4`) so the existing live production service (`crop_solution`, commit `e293696`) remains untouched until staging acceptance QA passes.
- **Runtime:** Python `3.13.5` (matches `.python-version`, `Dockerfile`, CI, and `models/model_metadata.json`)
- **Build:** `pip install -r requirements.txt && python train.py --verify`
- **Start:** `gunicorn --bind 0.0.0.0:$PORT --workers 2 --threads 4 --preload --timeout 60 app:app`
- **Health check:** `/health/ready`
- **Env vars:** `PYTHON_VERSION="3.13.5"`, `RATE_LIMIT_PER_MINUTE="60"`, `ANTHROPIC_API_KEY` (`sync: false`)

### Rollback Procedure
- **Rolling back `crop_solution` production to `e293696` (legacy release):**
  1. In the Render Dashboard for **`crop_solution`**, roll back to commit `e293696` (or `git revert` on `main` once merged).
  2. **Important probe difference:** Legacy commit `e293696` supports **`GET /health` ONLY** (it does **not** define `/health/live` or `/health/ready`). Verify rollback with `GET /health` (`200`) and `GET /` (`200`), and ensure Render's health check path for `crop_solution` is set to `/health` if running `e293696`.
- **Rolling back a v4.x staging/future release:**
  1. Revert to the previous v4.x commit / Docker tag (keeping `models/yield_artifact_v4.joblib` and `models/model_metadata.json` paired).
  2. Restart Gunicorn so `load_model_artifact()` loads the rolled-back artifact once at startup.
  3. Confirm `GET /health/live` (`200`), `GET /health/ready` (`200` with expected `model_version` and `model_id`), and `GET /api/metrics` (`dataset_fingerprint`).

---

## Interview Talking Points (Q&A)

**Q: Why did you choose Ridge Regression over Gradient Boosting?**  
On a strict stratified 60/20/20 split with 5-fold CV on the train set, `Ridge` (`CV R² 0.5873 ± 0.0060`, untouched test `0.5880`) beat both `GBR` (`0.5853`) and `Random Forest` (`0.5790`). It is also ~91× smaller (`1.56 KB` pipeline vs `142.28 KB`), uses 2.5× less peak memory, runs in ~`5.15 ms`, and is directly interpretable. Picking a simpler model that wins on data and operations is better engineering than chasing complexity.

**Q: What did the Rainfall-Only baseline reveal?**  
A single-feature `Ridge` on `rainfall` alone reached test `R² = 0.5824` — adding `temperature`, `soil_quality`, `soil_type`, and `crop_type` only gained `ΔR² = +0.0056`. That proved the dataset's predictive bottleneck is feature richness (missing irrigation, cultivar, fertilizer, weather timing), not model architecture.

**Q: How do you separate liveness vs readiness and prevent slow health checks?**  
An earlier version lazily trained on the first HTTP request (`~21 s` cold `/health`). Now `train.py` exports a versioned joblib artifact and precomputed JSON metadata offline. `app.py` loads once at startup, `/health/live` returns `200` in `< 2 ms` without touching ML, and `/health/ready` checks the loaded flag and returns `503` if unloaded.

**Q: How do you handle uncertainty calibration?**  
Instead of `±10%` guesses or training residuals, I hold out a dedicated 20% **calibration split** (`13,997` rows) to compute empirical P10/P90 quantiles (`-1508.4` / `+1471.2`) and symmetric conformal-80 half-width (`1489.4`). Verified coverage on the untouched 20% test split is **`80.56%`** (P10–P90) and **`80.40%`** (conformal-80).

**Q: Why flag `units_verified: false`?**  
No source URL, geography, license, or unit header exists in the repository or git history confirming whether the CSV `yield` column is `kg/acre` or `kg/hectare`. Explicitly surfacing `"yield units (unverified)"` prevents silently presenting unverified research numbers as bankable farm advice.
