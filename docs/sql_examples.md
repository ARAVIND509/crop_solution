# Crop Solution Assistance v4.1 — PostgreSQL SQL Showcase

Practical, production-grade SQL queries aligned directly with the normalized 10-table schema in [`db/models.py`](../db/models.py) and [`alembic/versions/0001_initial_schema.py`](../alembic/versions/0001_initial_schema.py).

> **Note on Units & Privacy:**
> - All monetary columns use `NUMERIC(14, 2)` (never `FLOAT`).
> - `disease_screenings` stores **zero** image bytes or file paths.
> - `weather_history` stores district-level observations with **zero** GPS latitude/longitude columns.
> - Error calculations between `actual_harvests` and `yield_predictions` **must** guard against unit mismatches (`units_verified = false`) and division by zero (`NULLIF`).

---

## 1. User-Wise Analysis History (`INNER JOIN` + `LEFT JOIN` + Pagination)

Fetch a user's recent predictions alongside optional farm names, disease screenings, and financial estimates — strictly scoped by `user_id`.

```sql
SELECT
    yp.id                 AS prediction_id,
    yp.created_at,
    yp.crop_type,
    yp.soil_type,
    yp.prediction_mode,
    yp.predicted_yield,
    yp.yield_unit,
    yp.units_verified,
    f.farm_name,
    ds.assessment_method,
    ds.screening_result,
    fe.gross_revenue,
    fe.total_cost,
    fe.net_profit,
    fe.benefit_cost_ratio,
    mv.version            AS model_version
FROM yield_predictions AS yp
INNER JOIN model_versions AS mv
    ON mv.id = yp.model_version_id
LEFT JOIN farms AS f
    ON f.id = yp.farm_id
LEFT JOIN disease_screenings AS ds
    ON ds.prediction_id = yp.id
LEFT JOIN financial_estimates AS fe
    ON fe.prediction_id = yp.id
WHERE yp.user_id = :user_id
ORDER BY yp.created_at DESC
LIMIT :per_page OFFSET :offset;
```

---

## 2. Crop-Wise Analytics (`GROUP BY` + `HAVING` + Aggregates)

Summarize predictions per crop for a user, keeping only crops with at least 2 recorded analyses.

```sql
SELECT
    yp.crop_type,
    COUNT(*)                                          AS total_analyses,
    COUNT(*) FILTER (WHERE yp.prediction_mode = 'ml_model')
                                                      AS ml_predictions,
    ROUND(AVG(yp.rainfall)::numeric, 2)               AS avg_rainfall,
    ROUND(AVG(yp.temperature)::numeric, 2)            AS avg_temperature,
    ROUND(AVG(yp.predicted_yield)::numeric, 2)        AS avg_predicted_yield,
    SUM(yp.area_acres)                                AS total_area_acres
FROM yield_predictions AS yp
WHERE yp.user_id = :user_id
GROUP BY yp.crop_type
HAVING COUNT(*) >= 2
ORDER BY total_analyses DESC, yp.crop_type ASC;
```

---

## 3. Monthly Activity Trend with CTE & Window Function (`LAG`)

Compute month-over-month change in analyses per user using a Common Table Expression and `LAG()`.

```sql
WITH monthly_counts AS (
    SELECT
        DATE_TRUNC('month', yp.created_at) AS month_bucket,
        COUNT(*)                           AS analysis_count,
        COUNT(DISTINCT yp.crop_type)       AS distinct_crops
    FROM yield_predictions AS yp
    WHERE yp.user_id = :user_id
    GROUP BY DATE_TRUNC('month', yp.created_at)
)
SELECT
    TO_CHAR(month_bucket, 'YYYY-MM')                                    AS month,
    analysis_count,
    distinct_crops,
    LAG(analysis_count) OVER (ORDER BY month_bucket)                    AS prev_month_count,
    analysis_count - COALESCE(
        LAG(analysis_count) OVER (ORDER BY month_bucket),
        0
    )                                                                   AS mom_delta
FROM monthly_counts
ORDER BY month_bucket ASC;
```

---

## 4. Most Recent Prediction per Farm (`ROW_NUMBER` Window Function)

Return exactly the latest analysis for each farm owned by a user (avoiding correlated subqueries or N+1 fetches).

```sql
WITH ranked_predictions AS (
    SELECT
        f.id         AS farm_id,
        f.farm_name,
        f.district,
        yp.id        AS prediction_id,
        yp.crop_type,
        yp.predicted_yield,
        yp.created_at,
        ROW_NUMBER() OVER (
            PARTITION BY f.id
            ORDER BY yp.created_at DESC
        )            AS rn
    FROM farms AS f
    LEFT JOIN yield_predictions AS yp
        ON yp.farm_id = f.id
       AND yp.user_id = f.user_id
    WHERE f.user_id = :user_id
)
SELECT
    farm_id,
    farm_name,
    district,
    prediction_id,
    crop_type,
    predicted_yield,
    created_at
FROM ranked_predictions
WHERE rn = 1
ORDER BY farm_name ASC;
```

---

## 5. Ranking Farms by Total Recorded Net Profit (`RANK` + `COALESCE`)

Aggregate only user-entered financial estimates (`NUMERIC(14, 2)` precision).

```sql
WITH farm_finance AS (
    SELECT
        f.id                               AS farm_id,
        f.farm_name,
        COUNT(fe.id)                       AS estimate_count,
        COALESCE(SUM(fe.gross_revenue), 0) AS sum_revenue,
        COALESCE(SUM(fe.total_cost), 0)    AS sum_cost,
        COALESCE(SUM(fe.net_profit), 0)    AS sum_net_profit
    FROM farms AS f
    LEFT JOIN yield_predictions AS yp
        ON yp.farm_id = f.id
    LEFT JOIN financial_estimates AS fe
        ON fe.prediction_id = yp.id
       AND fe.user_id = :user_id
    WHERE f.user_id = :user_id
    GROUP BY f.id, f.farm_name
)
SELECT
    RANK() OVER (ORDER BY sum_net_profit DESC) AS profit_rank,
    farm_name,
    estimate_count,
    sum_revenue,
    sum_cost,
    sum_net_profit,
    ROUND(
        (sum_revenue / NULLIF(sum_cost, 0))::numeric,
        4
    )                                          AS portfolio_bcr
FROM farm_finance
ORDER BY profit_rank, farm_name;
```

---

## 6. Actual-vs-Predicted Evaluation (Zero-Division & Unit-Match Guardrail)

Only compute absolute/percentage error when **both** conditions hold:
1. `yp.units_verified = TRUE`
2. `LOWER(ah.measurement_unit) = LOWER(yp.yield_unit)`

Otherwise return `NULL` error columns and an explicit `'unit_mismatch_or_unverified'` status — never silently subtract incompatible units!

```sql
SELECT
    ah.id                                            AS harvest_id,
    ah.crop_type,
    ah.harvest_date,
    ah.actual_yield,
    ah.measurement_unit,
    yp.predicted_yield,
    yp.yield_unit,
    yp.units_verified,
    CASE
        WHEN yp.id IS NULL THEN 'unlinked_harvest'
        WHEN yp.predicted_yield IS NULL THEN 'no_ml_prediction'
        WHEN yp.units_verified IS NOT TRUE
          OR LOWER(ah.measurement_unit) <> LOWER(yp.yield_unit)
            THEN 'unit_mismatch_or_unverified'
        ELSE 'comparable'
    END                                              AS comparison_status,
    CASE
        WHEN yp.units_verified IS TRUE
         AND yp.predicted_yield IS NOT NULL
         AND LOWER(ah.measurement_unit) = LOWER(yp.yield_unit)
            THEN ROUND(ABS(ah.actual_yield - yp.predicted_yield)::numeric, 2)
        ELSE NULL
    END                                              AS abs_error,
    CASE
        WHEN yp.units_verified IS TRUE
         AND yp.predicted_yield IS NOT NULL
         AND LOWER(ah.measurement_unit) = LOWER(yp.yield_unit)
            THEN ROUND(
                (ABS(ah.actual_yield - yp.predicted_yield)
                 / NULLIF(ah.actual_yield, 0) * 100)::numeric,
                2
            )
        ELSE NULL
    END                                              AS ape_pct
FROM actual_harvests AS ah
LEFT JOIN yield_predictions AS yp
    ON yp.id = ah.prediction_id
   AND yp.user_id = ah.user_id
WHERE ah.user_id = :user_id
ORDER BY ah.harvest_date DESC;
```

---

## 7. Indexes Designed for Query Patterns

Defined in `alembic/versions/0001_initial_schema.py`:

```sql
-- Composite indexes for paginated per-user feeds & crop filtering
CREATE INDEX ix_farms_user_created ON farms (user_id, created_at);
CREATE INDEX ix_yield_predictions_user_created ON yield_predictions (user_id, created_at);
CREATE INDEX ix_yield_predictions_user_crop_created ON yield_predictions (user_id, crop_type, created_at);
CREATE INDEX ix_user_sessions_user_expires ON user_sessions (user_id, expires_at);

-- Partial unique index guaranteeing at most one active ML model version
CREATE UNIQUE INDEX uq_model_versions_single_active
    ON model_versions (is_active)
    WHERE is_active = true;
```

---

## 8. Explicit Transaction Safety (`BEGIN` / `COMMIT` / `ROLLBACK`)

Persisting an analysis bundles prediction, screening, and optional financial estimate inside **one atomic transaction**: if any insert fails, nothing partial is saved.

```sql
BEGIN;

INSERT INTO yield_predictions (
    id, user_id, farm_id, model_version_id,
    crop_type, soil_type, rainfall, temperature, soil_quality, area_acres,
    predicted_yield, total_yield, yield_unit, units_verified,
    prediction_mode, input_sources, domain_warnings, created_at
) VALUES (
    :pred_id, :user_id, :farm_id, :model_version_id,
    'rice', 'clay', 548.6, 27.5, 7.5, 2.0,
    4631.8, 9263.6, 'yield units (unverified)', FALSE,
    'ml_model', '{"rainfall": "user"}'::jsonb, '[]'::jsonb, NOW()
);

INSERT INTO disease_screenings (
    id, user_id, farm_id, prediction_id,
    crop_type, symptoms, screening_result,
    assessment_method, assessment_status, recommendations, created_at
) VALUES (
    :screen_id, :user_id, :farm_id, :pred_id,
    'rice', '[]'::jsonb, 'Not Assessed',
    'no_assessment', 'no_assessment', '{}'::jsonb, NOW()
);

INSERT INTO financial_estimates (
    id, user_id, prediction_id,
    selling_price, seed_cost, labour_cost, fertilizer_cost,
    irrigation_cost, other_cost, total_cost, gross_revenue,
    net_profit, benefit_cost_ratio, currency, created_at
) VALUES (
    :fin_id, :user_id, :pred_id,
    25.00, 3000.00, 8000.00, 5000.00,
    2000.00, 2000.00, 20000.00, 231590.00,
    211590.00, 11.5795, 'INR', NOW()
);

COMMIT;
-- On any constraint or runtime error: ROLLBACK;
```

---

## 9. Least-Privilege Application Role (`scripts/create_app_role.sql`)

The runtime Flask process connects as `csa_app` with **DML-only** privileges (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) — no `CREATE`, `ALTER`, or `DROP` DDL rights. Schema migrations run separately via `DIRECT_DATABASE_URL` in CI/CD or release jobs.

```sql
-- Example check of table grants for csa_app
SELECT grantee, table_name, privilege_type
FROM information_schema.role_table_grants
WHERE grantee = 'csa_app'
ORDER BY table_name, privilege_type;
```
