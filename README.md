# Crop Solution Assistance (v4.1.0)

**Crop Solution Assistance** (*పంట పరిష్కార సహాయకుడు*) is a bilingual (**English / తెలుగు**) agricultural decision-support web platform and REST API built with Flask, scikit-learn, SQLAlchemy 2.x, Alembic, and PostgreSQL (Neon Free compatible).

Guests retain **full, zero-login access** to the crop analyzer, weather proxy, methodology dashboard, and API docs. Users who optionally create an account unlock private farm management, persisted prediction/screening/financial history, actual-harvest outcome tracking, crop analytics, and JSON/CSV data export.

---

## Core Engineering Highlights

- **Scientific Honesty First:**
  - Yield forecasts come from an offline reproducible **60/20/20 stratified holdout + 5-fold CV** pipeline ([`train.py`](train.py)) exporting a versioned `Ridge Regression` artifact (`4.84 KB`).
  - Original dataset provenance, geography, license, and yield units are **not documented** in the repo or git history → flagged **`units_verified: false`** (`"yield units (unverified)"`).
  - Unsupported crops/soils explicitly return `unsupported_category` (`yield_value: null`) — never silently coerced to label `0`.
  - No fabricated disease confidence percentages, no bundled fake CNN/ViT claims, and no automatic pesticide prescriptions when unassessed.
- **Zero Runtime Training:** `app.py` loads `models/yield_artifact_v4.joblib` and precomputed `models/model_metadata.json` once at startup. Probes (`/health/live`, `/health/ready`, `/api/metrics`) respond in **< 7 ms**.
- **PostgreSQL Persistence & Optional Auth:** 10 normalized SQLAlchemy 2.x tables, Alembic reversible migrations, `bcrypt` (cost 12), SHA-256-hashed server sessions in `HttpOnly` `SameSite=Lax` cookies, session-bound CSRF tokens, strict `user_id` ownership scoping (`404` across users), `NUMERIC(14, 2)` money columns, and graceful degradation when DB is unavailable.
- **Upload Privacy & Security:** Uploaded leaf photos are magic-byte validated, EXIF-stripped, processed in a private temp dir deleted in `finally:` (even on exceptions), and previewed inline as `480px` base64 data URIs. Zero images or file paths are stored in `static/uploads/` or PostgreSQL.

---

## System Architecture

```mermaid
flowchart LR
    subgraph Offline ["Offline ML Pipeline (train.py)"]
        CSV[data/clean_final_dataset.csv<br/>SHA-256: aa287d68980d…] --> SPLIT[Stratified 60/20/20<br/>Train / Cal / Untouched Test]
        SPLIT --> ART[models/yield_artifact_v4.joblib<br/>Ridge v4.0.0 — 4.84 KB]
        SPLIT --> META[models/model_metadata.json]
    end

    U[Guest or Signed-In User] -->|HTTPS + CSRF + Rate Limiter| F[Flask App v4.1.0]

    subgraph Web ["Blueprints & Services"]
        F --> GUEST[Guest Routes: /, /predict, /api/predict,<br/>/api/weather, /api/tts, /api/finance]
        F --> AUTH[routes/auth.py<br/>bcrypt + SHA-256 Sessions + CSRF]
        F --> V1[routes/api_v1.py<br/>User-Scoped REST API]
        F --> DASH[routes/dashboard.py<br/>Dashboard, Farms, History, Harvests]
    end

    subgraph Data ["Data & Privacy"]
        ART & META --> ML[utils/yield_predictor.py & metrics.py]
        F --> PRIV[Private Temp Dir -> Deleted in finally<br/>Inline Base64 Preview]
        AUTH & V1 & DASH --> DB[(PostgreSQL 16 / Neon Free<br/>SQLAlchemy 2.x + Alembic)]
    end

    GUEST --> ML & PRIV
    GUEST --> WX[Open-Meteo Proxy] & TTS[Atomic gTTS Cache]
```

---

## Normalized Database Schema (ER Diagram)

10 normalized tables managed by [`alembic/versions/0001_initial_schema.py`](alembic/versions/0001_initial_schema.py):

```mermaid
erDiagram
    users ||--o{ user_sessions : has
    users ||--o{ farms : owns
    users ||--o{ yield_predictions : creates
    users ||--o{ disease_screenings : logs
    users ||--o{ financial_estimates : saves
    users ||--o{ actual_harvests : records
    users ||--o{ feedback : submits
    farms ||--o{ yield_predictions : scopes
    farms ||--o{ disease_screenings : scopes
    farms ||--o{ weather_history : observes
    farms ||--o{ actual_harvests : produces
    model_versions ||--o{ yield_predictions : predicts
    yield_predictions ||--o| disease_screenings : pairs
    yield_predictions ||--o| financial_estimates : estimates
    yield_predictions ||--o{ actual_harvests : compares
    yield_predictions ||--o{ feedback : rates
```

### Normalization & Privacy Rules
- **3NF decomposition:** User accounts, sessions, farms, model versions, predictions, disease screenings, financial estimates, weather history, harvests, and feedback are cleanly separated with explicit FKs (`CASCADE`, `SET NULL`, `RESTRICT`).
- **Financial precision:** Every monetary column uses `NUMERIC(14, 2)` and BCR uses `NUMERIC(10, 4)` (never floating point).
- **Single active ML model:** Partial unique index `uq_model_versions_single_active` ensures at most one `is_active = true` row.
- **Privacy by schema:** `disease_screenings` has **no image or file path columns**; `weather_history` stores district-level data with **no GPS lat/lon columns**.

---

## ML Benchmarks (Independent 60/20/20 Holdout + 5-Fold CV)

Reproduced from [`models/model_metadata.json`](models/model_metadata.json) (`2026-12-26T12:07:50Z`, SHA-256 `aa287d68980d9765a113100c138af49d1cf933e6515f16a28a0f773e7c9f7ad5`, `69,982` clean rows):

| Model | 5-Fold CV R² | Test R² | Test MAE | Test RMSE | P10–P90 Cov | Size | Peak Mem | Role |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | --- |
| **Ridge Regression (OHE + Scaled)** | **`0.5873 ± 0.0060`** | **`0.5880`** | **`885.7`** | **`1081.6`** | **`80.56%`** | **`1.56 KB`** | **`1069.11 KB`** | **Selected** |
| Gradient Boosting Regressor (OHE) | `0.5841 ± 0.0060` | `0.5853` | `888.7` | `1085.3` | `80.37%` | `142.28 KB` | `2638.04 KB` | Benchmark |
| Rainfall-Only Baseline (Ridge) | `0.5791 ± 0.0063` | `0.5824` | `892.5` | `1089.0` | `80.69%` | `1.04 KB` | `1067.88 KB` | Baseline |
| Random Forest (`80` trees, depth `12`) | `0.5766 ± 0.0059` | `0.5790` | `895.4` | `1093.4` | `80.12%` | `7263.33 KB` | `26870.78 KB` | Benchmark |
| Dummy Baseline (Mean) | `-0.0001 ± 0.0001` | `-0.0001` | `1383.2` | `1685.3` | `80.35%` | `0.52 KB` | `1066.70 KB` | Baseline |

- **Why Ridge?** Highest CV & untouched test R², ~91× smaller pipeline than GBR, 2.5× lower memory, and directly interpretable. Adding non-rainfall features gains only `ΔR² = +0.0056` over Rainfall-Only (`0.5824`).
- **Split-calibration intervals (`13,997` cal rows):** `P10 = -1508.4`, `P90 = +1471.2`, conformal-80 half-width `1489.4`, achieved test coverage **`80.56%`** (P10–P90) / **`80.40%`** (conformal-80).
- **Units status:** `units_verified: false` (`"yield units (unverified)"`). Actual-vs-predicted analytics enforce a `unit_mismatch_or_unverified` guardrail until units match and are verified.

---

## Authentication & Security Flow

- **Optional sign-in:** Guests use every v4.0 endpoint without a DB or login.
- **Passwords:** `bcrypt` cost `12` with unique per-user salts; never stored or logged in plaintext.
- **Server-side sessions:** CSPRNG 32-byte token in `csa_session` cookie (`HttpOnly`, `SameSite=Lax`, `Secure` via `SESSION_COOKIE_SECURE`). PostgreSQL stores **only** the SHA-256 hex digest in `user_sessions`.
- **CSRF protection:** Session-bound token required via `csrf_token` form field or `X-CSRF-Token` header on all mutating routes (`403` otherwise).
- **Dual sliding-window rate limiter:** `RATE_LIMIT_PER_MINUTE=60` on analysis routes; `AUTH_RATE_LIMIT_PER_MINUTE=10` on login/register (`429` + `Retry-After`).
- **Least-privilege DB role:** Runtime uses `csa_app` (DML-only via [`scripts/create_app_role.sql`](scripts/create_app_role.sql)); migrations run via `DIRECT_DATABASE_URL`.
- **Strict isolation & safe export:** Every `/api/v1/*` record is scoped by `user_id` (`404` across users); CSV exports neutralize formula injection (`=`, `+`, `-`, `@`).
- **Explicit guest import:** Importing `localStorage` history requires an explicit user click sending `"consent": true` (`400` without consent).

---

## API Reference

### Guest & Operational Routes (No Auth Required)
| Method | Endpoint | Purpose |
| :---: | --- | --- |
| `GET` | `/health/live` | Instant liveness probe (`200`, exempt from rate limit) |
| `GET` | `/health/ready` | Readiness probe (`200` / `503`, includes sanitized `database_status`) |
| `GET` | `/health` | Compatibility health status |
| `GET` | `/api/metrics` | Precomputed `models/model_metadata.json` (`< 3 ms`) |
| `GET` | `/api/crops` | ML-supported vs extended screening categories |
| `POST` | `/api/predict` | Yield forecast (`units_verified: false`), economics, screening |
| `POST` | `/api/finance` | User-supplied Revenue / Cost / Net Profit / BCR |
| `GET` | `/api/weather` | Open-Meteo proxy (`?district=` or `?lat=&lon=`) + fallback |
| `POST` | `/api/tts` | On-demand bilingual TTS (`en`/`te`, max 900 chars) |

### Auth & Authenticated REST API v1 (`csa_session` + `X-CSRF-Token`)
| Method | Endpoint | Purpose |
| :---: | --- | --- |
| `POST` | `/api/v1/auth/register` \| `login` \| `logout` | Account lifecycle (`201` / `200` / `401` / `409` / `429`) |
| `GET` / `PATCH` / `DELETE` | `/api/v1/auth/me` | Profile read/update & password-confirmed cascading delete |
| `POST` | `/api/v1/auth/import-guest` | Opt-in guest history import (`"consent": true` required) |
| `GET` / `POST` | `/api/v1/farms` | List & create farms (`409` duplicate name) |
| `GET` / `PATCH` / `DELETE` | `/api/v1/farms/<id>` | Farm read/update/delete (`404` cross-user) |
| `GET` | `/api/v1/predictions` | Filtered, paginated prediction history (`per_page <= 100`) |
| `GET` / `DELETE` | `/api/v1/predictions/<id>` | Single prediction read/delete |
| `GET` | `/api/v1/screenings` \| `financial-estimates` \| `weather-history` | User-scoped related records |
| `GET` / `POST` / `PATCH` | `/api/v1/harvests` (`/<id>`) | Actual harvest tracking (`actual_yield = 0` safe) |
| `POST` | `/api/v1/feedback` | Rating (`1..5`), `consent_for_research` defaults `false` |
| `GET` | `/api/v1/dashboard` \| `analytics` | Real DB KPIs & unit-safe crop/trend analytics |
| `GET` | `/api/v1/export?format=json\|csv` | Formula-injection-safe user data export |

### HTML Dashboard Pages
`/login`, `/register`, `/logout`, `/dashboard`, `/farms`, `/history`, `/harvests`, `/profile` (guests redirect cleanly to `/login?next=...`).

---

## Setup, Migrations & Neon Free Deployment

### Environment Variables (see [`.env.example`](.env.example))
```ini
DATABASE_URL=postgresql://user:pass@ep-example-pooler.region.aws.neon.tech/neondb?sslmode=require
DIRECT_DATABASE_URL=postgresql://user:pass@ep-example.region.aws.neon.tech/neondb?sslmode=require
SECRET_KEY=<generate-with-python-secrets-token_hex-32>
SESSION_COOKIE_SECURE=true
RATE_LIMIT_PER_MINUTE=60
AUTH_RATE_LIMIT_PER_MINUTE=10
ANTHROPIC_API_KEY=<optional>
```

### Local Setup & Alembic Commands
```bash
python -m venv .venv
# Windows: .venv\Scripts\activate  |  macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt

# Verify ML artifact
python train.py --verify

# Apply migrations & seed active model (uses DIRECT_DATABASE_URL or DATABASE_URL)
alembic upgrade head
python -m db.seed

# Run full pytest suite (SQLite offline locally; PostgreSQL 16 when TEST_DATABASE_URL is set)
python -m pytest -v

# Start server
python app.py
```

### SQL Showcase
See [`docs/sql_examples.md`](docs/sql_examples.md) for practical PostgreSQL queries covering `INNER JOIN`, `LEFT JOIN`, `GROUP BY`/`HAVING`, CTEs, `ROW_NUMBER`/`LAG`/`RANK`, partial & composite indexes, explicit transactions, and zero-division/unit-mismatch-safe actual-vs-predicted queries.

### CI Pipeline ([`.github/workflows/ci.yml`](.github/workflows/ci.yml))
GitHub Actions runs a real **`postgres:16` service container** executing:
1. `python train.py --verify`
2. `alembic upgrade head` → `alembic downgrade base` → `alembic upgrade head`
3. Idempotent `python -m db.seed` (twice)
4. Stale upload/MP3 check & hardcoded secret regex scan
5. `python -m pytest -v` against live PostgreSQL 16

---

## Honest Limitations
- Original dataset units, geography, source URL, and license remain **unverified** (`units_verified: false`).
- Email-based password reset is intentionally disabled until an SMTP/email provider is configured.
- No local CNN/ViT leaf disease classifier is bundled; Vision API requires `ANTHROPIC_API_KEY`.
- In-memory rate limiting resets on process restart and is per-worker (use Redis for multi-instance production scaling).

---

## Interview Talking Points (Q&A)

- **Why keep login optional?** Farmers shouldn't hit a wall just to run a yield estimate or symptom check. Keeping guest routes DB-free guarantees 100% availability even during database outages, while signed-in users get persistent farms, history, harvests, and exports.
- **Why store SHA-256 hashes of session tokens?** If a database backup leaks, raw session cookies cannot be replayed directly — identical defense-in-depth to hashing passwords with `bcrypt`.
- **Why `NUMERIC(14, 2)` instead of `FLOAT` for money?** Binary floating-point introduces rounding drift (`0.1 + 0.2 != 0.3`). Fixed-point `NUMERIC` preserves exact paisa precision across sums, profit calculations, and audits.
- **Why refuse actual-vs-predicted error calculation when units are unverified?** Subtracting `kg/acre` farmer harvests from unverified CSV units creates silent nonsense metrics. The `unit_mismatch_or_unverified` guardrail ensures analytical honesty.
- **Why separate `DIRECT_DATABASE_URL` and `DATABASE_URL`?** Neon's PgBouncer pooler is ideal for short web requests, while Alembic DDL migrations need a direct non-pooled session.
