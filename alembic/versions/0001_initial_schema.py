"""Initial normalized schema for Crop Solution Assistance v4.1 (10 tables)

Revision ID: 0001_initial_schema
Revises: None
Create Date: 2026-12-26 18:10:00+00:00
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

UUID_PK = sa.Uuid(as_uuid=True)
JSON_DOC = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
TS_TZ = sa.DateTime(timezone=True)
MONEY = sa.Numeric(14, 2)
BCR_TYPE = sa.Numeric(10, 4)
QTY_NUM = sa.Numeric(12, 4)


def upgrade() -> None:
    # 1. users
    op.create_table(
        "users",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("preferred_language", sa.String(length=2), nullable=False, server_default="en"),
        sa.Column("role", sa.String(length=16), nullable=False, server_default="user"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("last_login", TS_TZ, nullable=True),
        sa.CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        sa.CheckConstraint("preferred_language IN ('en', 'te')", name="ck_users_preferred_language"),
        sa.CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
        sa.UniqueConstraint("email", name="uq_users_email"),
    )
    op.create_index("ix_users_email", "users", ["email"])

    # 2. user_sessions
    op.create_table(
        "user_sessions",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("session_token_hash", sa.CHAR(length=64), nullable=False),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", TS_TZ, nullable=False),
        sa.Column("revoked_at", TS_TZ, nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("session_token_hash", name="uq_user_sessions_token_hash"),
    )
    op.create_index("ix_user_sessions_user_expires", "user_sessions", ["user_id", "expires_at"])

    # 3. farms
    op.create_table(
        "farms",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("farm_name", sa.String(length=120), nullable=False),
        sa.Column("state", sa.String(length=80), nullable=True),
        sa.Column("district", sa.String(length=80), nullable=True),
        sa.Column("area_acres", QTY_NUM, nullable=False),
        sa.Column("soil_type", sa.String(length=40), nullable=False),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.UniqueConstraint("user_id", "farm_name", name="uq_farms_user_farm_name"),
        sa.CheckConstraint("area_acres > 0", name="ck_farms_area_positive"),
    )
    op.create_index("ix_farms_user_created", "farms", ["user_id", "created_at"])

    # 4. model_versions
    op.create_table(
        "model_versions",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("model_name", sa.String(length=160), nullable=False),
        sa.Column("version", sa.String(length=40), nullable=False),
        sa.Column("algorithm", sa.String(length=120), nullable=False),
        sa.Column("dataset_fingerprint", sa.CHAR(length=64), nullable=False),
        sa.Column("training_date", TS_TZ, nullable=True),
        sa.Column("r2_score", sa.Numeric(8, 4), nullable=True),
        sa.Column("mae", sa.Numeric(12, 2), nullable=True),
        sa.Column("rmse", sa.Numeric(12, 2), nullable=True),
        sa.Column("interval_coverage", sa.Numeric(6, 2), nullable=True),
        sa.Column("supported_categories", JSON_DOC, nullable=False),
        sa.Column("units_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("version", name="uq_model_versions_version"),
    )
    op.create_index(
        "uq_model_versions_single_active",
        "model_versions",
        ["is_active"],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
        sqlite_where=sa.text("is_active = 1"),
    )

    # 5. yield_predictions
    op.create_table(
        "yield_predictions",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("farm_id", UUID_PK, nullable=True),
        sa.Column("model_version_id", UUID_PK, nullable=True),
        sa.Column("crop_type", sa.String(length=60), nullable=False),
        sa.Column("soil_type", sa.String(length=40), nullable=False),
        sa.Column("rainfall", QTY_NUM, nullable=False),
        sa.Column("temperature", QTY_NUM, nullable=False),
        sa.Column("soil_quality", sa.Numeric(5, 2), nullable=False),
        sa.Column("area_acres", QTY_NUM, nullable=False),
        sa.Column("predicted_yield", QTY_NUM, nullable=True),
        sa.Column("total_yield", QTY_NUM, nullable=True),
        sa.Column(
            "yield_unit",
            sa.String(length=64),
            nullable=False,
            server_default="yield units (unverified)",
        ),
        sa.Column("units_verified", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("prediction_mode", sa.String(length=32), nullable=False),
        sa.Column("input_sources", JSON_DOC, nullable=False),
        sa.Column("domain_warnings", JSON_DOC, nullable=False),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["model_version_id"], ["model_versions.id"], ondelete="RESTRICT"),
        sa.CheckConstraint("rainfall >= 0", name="ck_yield_predictions_rainfall_nonneg"),
        sa.CheckConstraint(
            "soil_quality >= 1 AND soil_quality <= 10",
            name="ck_yield_predictions_soil_quality_range",
        ),
        sa.CheckConstraint("area_acres > 0", name="ck_yield_predictions_area_positive"),
        sa.CheckConstraint(
            "prediction_mode IN ('ml_model', 'unsupported_category', 'model_unavailable')",
            name="ck_yield_predictions_mode",
        ),
    )
    op.create_index("ix_yield_predictions_user_created", "yield_predictions", ["user_id", "created_at"])
    op.create_index(
        "ix_yield_predictions_user_crop_created",
        "yield_predictions",
        ["user_id", "crop_type", "created_at"],
    )

    # 6. disease_screenings (NO image bytes or file paths stored)
    op.create_table(
        "disease_screenings",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("farm_id", UUID_PK, nullable=True),
        sa.Column("prediction_id", UUID_PK, nullable=True),
        sa.Column("crop_type", sa.String(length=60), nullable=False),
        sa.Column("symptoms", JSON_DOC, nullable=False),
        sa.Column("screening_result", sa.String(length=200), nullable=False),
        sa.Column("assessment_method", sa.String(length=40), nullable=False),
        sa.Column("assessment_status", sa.String(length=64), nullable=False),
        sa.Column("recommendations", JSON_DOC, nullable=False),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["prediction_id"], ["yield_predictions.id"], ondelete="CASCADE"),
        sa.CheckConstraint(
            "assessment_method IN ("
            "'ai_assisted_screening', 'symptom_rule_match', 'no_assessment', 'vision_unavailable'"
            ")",
            name="ck_disease_screenings_method",
        ),
    )
    op.create_index(
        "ix_disease_screenings_user_created", "disease_screenings", ["user_id", "created_at"]
    )

    # 7. financial_estimates (exact NUMERIC money columns)
    op.create_table(
        "financial_estimates",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("prediction_id", UUID_PK, nullable=True),
        sa.Column("selling_price", MONEY, nullable=True),
        sa.Column("seed_cost", MONEY, nullable=True),
        sa.Column("labour_cost", MONEY, nullable=True),
        sa.Column("fertilizer_cost", MONEY, nullable=True),
        sa.Column("irrigation_cost", MONEY, nullable=True),
        sa.Column("other_cost", MONEY, nullable=True),
        sa.Column("total_cost", MONEY, nullable=True),
        sa.Column("gross_revenue", MONEY, nullable=True),
        sa.Column("net_profit", MONEY, nullable=True),
        sa.Column("benefit_cost_ratio", BCR_TYPE, nullable=True),
        sa.Column("currency", sa.CHAR(length=3), nullable=False, server_default="INR"),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prediction_id"], ["yield_predictions.id"], ondelete="CASCADE"),
        sa.CheckConstraint("selling_price IS NULL OR selling_price >= 0", name="ck_fin_price_nonneg"),
        sa.CheckConstraint("seed_cost IS NULL OR seed_cost >= 0", name="ck_fin_seed_nonneg"),
        sa.CheckConstraint("labour_cost IS NULL OR labour_cost >= 0", name="ck_fin_labour_nonneg"),
        sa.CheckConstraint("fertilizer_cost IS NULL OR fertilizer_cost >= 0", name="ck_fin_fert_nonneg"),
        sa.CheckConstraint("irrigation_cost IS NULL OR irrigation_cost >= 0", name="ck_fin_irr_nonneg"),
        sa.CheckConstraint("other_cost IS NULL OR other_cost >= 0", name="ck_fin_other_nonneg"),
    )
    op.create_index(
        "ix_financial_estimates_user_created", "financial_estimates", ["user_id", "created_at"]
    )

    # 8. weather_history (district-level only; NO precise GPS lat/lon)
    op.create_table(
        "weather_history",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("farm_id", UUID_PK, nullable=True),
        sa.Column("district", sa.String(length=80), nullable=False),
        sa.Column("temperature", sa.Numeric(8, 2), nullable=True),
        sa.Column("humidity", sa.Numeric(6, 2), nullable=True),
        sa.Column("rainfall", sa.Numeric(10, 2), nullable=True),
        sa.Column("wind_speed", sa.Numeric(8, 2), nullable=True),
        sa.Column("weather_source", sa.String(length=40), nullable=False, server_default="open_meteo"),
        sa.Column("observed_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="SET NULL"),
    )
    op.create_index(
        "ix_weather_history_district_observed", "weather_history", ["district", "observed_at"]
    )

    # 9. actual_harvests
    op.create_table(
        "actual_harvests",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("farm_id", UUID_PK, nullable=True),
        sa.Column("prediction_id", UUID_PK, nullable=True),
        sa.Column("crop_type", sa.String(length=60), nullable=False),
        sa.Column("actual_yield", QTY_NUM, nullable=False),
        sa.Column("measurement_unit", sa.String(length=48), nullable=False),
        sa.Column("harvested_area", QTY_NUM, nullable=False),
        sa.Column("harvest_date", sa.Date(), nullable=False),
        sa.Column(
            "verification_status",
            sa.String(length=32),
            nullable=False,
            server_default="user_reported",
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["farm_id"], ["farms.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["prediction_id"], ["yield_predictions.id"], ondelete="SET NULL"),
        sa.CheckConstraint("actual_yield >= 0", name="ck_actual_harvests_yield_nonneg"),
        sa.CheckConstraint("harvested_area > 0", name="ck_actual_harvests_area_positive"),
        sa.CheckConstraint(
            "verification_status IN ('user_reported', 'agronomist_verified', 'rejected')",
            name="ck_actual_harvests_status",
        ),
    )
    op.create_index("ix_actual_harvests_user_date", "actual_harvests", ["user_id", "harvest_date"])

    # 10. feedback
    op.create_table(
        "feedback",
        sa.Column("id", UUID_PK, primary_key=True, nullable=False),
        sa.Column("user_id", UUID_PK, nullable=False),
        sa.Column("prediction_id", UUID_PK, nullable=True),
        sa.Column("rating", sa.Integer(), nullable=False),
        sa.Column("feedback_text", sa.Text(), nullable=True),
        sa.Column("correction", sa.Text(), nullable=True),
        sa.Column(
            "consent_for_research",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column("created_at", TS_TZ, nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["prediction_id"], ["yield_predictions.id"], ondelete="SET NULL"),
        sa.CheckConstraint("rating >= 1 AND rating <= 5", name="ck_feedback_rating_range"),
    )
    op.create_index("ix_feedback_user_created", "feedback", ["user_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_feedback_user_created", table_name="feedback")
    op.drop_table("feedback")

    op.drop_index("ix_actual_harvests_user_date", table_name="actual_harvests")
    op.drop_table("actual_harvests")

    op.drop_index("ix_weather_history_district_observed", table_name="weather_history")
    op.drop_table("weather_history")

    op.drop_index("ix_financial_estimates_user_created", table_name="financial_estimates")
    op.drop_table("financial_estimates")

    op.drop_index("ix_disease_screenings_user_created", table_name="disease_screenings")
    op.drop_table("disease_screenings")

    op.drop_index("ix_yield_predictions_user_crop_created", table_name="yield_predictions")
    op.drop_index("ix_yield_predictions_user_created", table_name="yield_predictions")
    op.drop_table("yield_predictions")

    op.drop_index("uq_model_versions_single_active", table_name="model_versions")
    op.drop_table("model_versions")

    op.drop_index("ix_farms_user_created", table_name="farms")
    op.drop_table("farms")

    op.drop_index("ix_user_sessions_user_expires", table_name="user_sessions")
    op.drop_table("user_sessions")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
