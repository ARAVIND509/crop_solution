"""
Crop Solution Assistance v4.1 — Normalized SQLAlchemy 2.x ORM Models (10 tables)

Design & Privacy guarantees:
- Portable types compiling cleanly to PostgreSQL (UUID, NUMERIC, TIMESTAMPTZ, JSONB, CHAR)
  and SQLite for isolated unit/CI tests.
- All monetary columns use exact NUMERIC(14, 2) (never Float).
- Zero raw session tokens stored (only SHA-256 hash CHAR(64)).
- Zero leaf images or upload paths stored in `disease_screenings`.
- Zero precise GPS latitude/longitude stored in `weather_history`.
"""

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Dict, List, Optional
import uuid

from sqlalchemy import (
    Boolean,
    CHAR,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


# Portable dialect-aware column types
UUID_PK = Uuid(as_uuid=True)
JSON_DOC = JSON().with_variant(JSONB(), "postgresql")
TS_TZ = DateTime(timezone=True)
MONEY = Numeric(14, 2)
BCR_TYPE = Numeric(10, 4)
QTY_NUM = Numeric(12, 4)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base shared by all Crop Solution Assistance ORM models."""


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("email = lower(email)", name="ck_users_email_lowercase"),
        CheckConstraint("preferred_language IN ('en', 'te')", name="ck_users_preferred_language"),
        CheckConstraint("role IN ('user', 'admin')", name="ck_users_role"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    full_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    preferred_language: Mapped[str] = mapped_column(
        String(2), nullable=False, default="en", server_default="en"
    )
    role: Mapped[str] = mapped_column(
        String(16), nullable=False, default="user", server_default="user"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )
    last_login: Mapped[Optional[datetime]] = mapped_column(TS_TZ, nullable=True)

    sessions: Mapped[List["UserSession"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    farms: Mapped[List["Farm"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    predictions: Mapped[List["YieldPrediction"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    screenings: Mapped[List["DiseaseScreening"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    financial_estimates: Mapped[List["FinancialEstimate"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    harvests: Mapped[List["ActualHarvest"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    feedback_entries: Mapped[List["Feedback"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class UserSession(Base):
    __tablename__ = "user_sessions"
    __table_args__ = (
        Index("ix_user_sessions_user_expires", "user_id", "expires_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    session_token_hash: Mapped[str] = mapped_column(CHAR(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(TS_TZ, nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(TS_TZ, nullable=True)

    user: Mapped["User"] = relationship(back_populates="sessions")


class Farm(Base):
    __tablename__ = "farms"
    __table_args__ = (
        UniqueConstraint("user_id", "farm_name", name="uq_farms_user_farm_name"),
        CheckConstraint("area_acres > 0", name="ck_farms_area_positive"),
        Index("ix_farms_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    farm_name: Mapped[str] = mapped_column(String(120), nullable=False)
    state: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    district: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    area_acres: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    soil_type: Mapped[str] = mapped_column(String(40), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="farms")
    predictions: Mapped[List["YieldPrediction"]] = relationship(back_populates="farm")
    screenings: Mapped[List["DiseaseScreening"]] = relationship(back_populates="farm")
    harvests: Mapped[List["ActualHarvest"]] = relationship(back_populates="farm")
    weather_records: Mapped[List["WeatherHistory"]] = relationship(back_populates="farm")


class ModelVersion(Base):
    __tablename__ = "model_versions"
    __table_args__ = (
        Index(
            "uq_model_versions_single_active",
            "is_active",
            unique=True,
            postgresql_where=text("is_active = true"),
            sqlite_where=text("is_active = 1"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    model_name: Mapped[str] = mapped_column(String(160), nullable=False)
    version: Mapped[str] = mapped_column(String(40), nullable=False, unique=True)
    algorithm: Mapped[str] = mapped_column(String(120), nullable=False)
    dataset_fingerprint: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    training_date: Mapped[Optional[datetime]] = mapped_column(TS_TZ, nullable=True)
    r2_score: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 4), nullable=True)
    mae: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    rmse: Mapped[Optional[Decimal]] = mapped_column(Numeric(12, 2), nullable=True)
    interval_coverage: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    supported_categories: Mapped[Dict[str, Any]] = mapped_column(JSON_DOC, nullable=False)
    units_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    predictions: Mapped[List["YieldPrediction"]] = relationship(back_populates="model_version")


class YieldPrediction(Base):
    __tablename__ = "yield_predictions"
    __table_args__ = (
        CheckConstraint("rainfall >= 0", name="ck_yield_predictions_rainfall_nonneg"),
        CheckConstraint(
            "soil_quality >= 1 AND soil_quality <= 10",
            name="ck_yield_predictions_soil_quality_range",
        ),
        CheckConstraint("area_acres > 0", name="ck_yield_predictions_area_positive"),
        CheckConstraint(
            "prediction_mode IN ('ml_model', 'unsupported_category', 'model_unavailable')",
            name="ck_yield_predictions_mode",
        ),
        Index("ix_yield_predictions_user_created", "user_id", "created_at"),
        Index("ix_yield_predictions_user_crop_created", "user_id", "crop_type", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    farm_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("farms.id", ondelete="SET NULL"), nullable=True
    )
    model_version_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("model_versions.id", ondelete="RESTRICT"), nullable=True
    )
    crop_type: Mapped[str] = mapped_column(String(60), nullable=False)
    soil_type: Mapped[str] = mapped_column(String(40), nullable=False)
    rainfall: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    temperature: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    soil_quality: Mapped[Decimal] = mapped_column(Numeric(5, 2), nullable=False)
    area_acres: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    predicted_yield: Mapped[Optional[Decimal]] = mapped_column(QTY_NUM, nullable=True)
    total_yield: Mapped[Optional[Decimal]] = mapped_column(QTY_NUM, nullable=True)
    yield_unit: Mapped[str] = mapped_column(
        String(64), nullable=False, default="yield units (unverified)"
    )
    units_verified: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    prediction_mode: Mapped[str] = mapped_column(String(32), nullable=False)
    input_sources: Mapped[Dict[str, Any]] = mapped_column(JSON_DOC, nullable=False, default=dict)
    domain_warnings: Mapped[List[str]] = mapped_column(JSON_DOC, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="predictions")
    farm: Mapped[Optional["Farm"]] = relationship(back_populates="predictions")
    model_version: Mapped[Optional["ModelVersion"]] = relationship(back_populates="predictions")
    screenings: Mapped[List["DiseaseScreening"]] = relationship(
        back_populates="prediction", cascade="all, delete-orphan"
    )
    financial_estimates: Mapped[List["FinancialEstimate"]] = relationship(
        back_populates="prediction", cascade="all, delete-orphan"
    )
    harvests: Mapped[List["ActualHarvest"]] = relationship(back_populates="prediction")
    feedback_entries: Mapped[List["Feedback"]] = relationship(back_populates="prediction")


class DiseaseScreening(Base):
    """Stores strictly non-image screening metadata (ZERO image bytes or file paths)."""

    __tablename__ = "disease_screenings"
    __table_args__ = (
        CheckConstraint(
            "assessment_method IN ("
            "'ai_assisted_screening', 'symptom_rule_match', 'no_assessment', 'vision_unavailable'"
            ")",
            name="ck_disease_screenings_method",
        ),
        Index("ix_disease_screenings_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    farm_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("farms.id", ondelete="SET NULL"), nullable=True
    )
    prediction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("yield_predictions.id", ondelete="CASCADE"), nullable=True
    )
    crop_type: Mapped[str] = mapped_column(String(60), nullable=False)
    symptoms: Mapped[List[str]] = mapped_column(JSON_DOC, nullable=False, default=list)
    screening_result: Mapped[str] = mapped_column(String(200), nullable=False)
    assessment_method: Mapped[str] = mapped_column(String(40), nullable=False)
    assessment_status: Mapped[str] = mapped_column(String(64), nullable=False)
    recommendations: Mapped[Dict[str, Any]] = mapped_column(JSON_DOC, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="screenings")
    farm: Mapped[Optional["Farm"]] = relationship(back_populates="screenings")
    prediction: Mapped[Optional["YieldPrediction"]] = relationship(back_populates="screenings")


class FinancialEstimate(Base):
    """Stores strictly user-supplied price/cost inputs using exact NUMERIC(14, 2)."""

    __tablename__ = "financial_estimates"
    __table_args__ = (
        CheckConstraint("selling_price IS NULL OR selling_price >= 0", name="ck_fin_price_nonneg"),
        CheckConstraint("seed_cost IS NULL OR seed_cost >= 0", name="ck_fin_seed_nonneg"),
        CheckConstraint("labour_cost IS NULL OR labour_cost >= 0", name="ck_fin_labour_nonneg"),
        CheckConstraint(
            "fertilizer_cost IS NULL OR fertilizer_cost >= 0", name="ck_fin_fert_nonneg"
        ),
        CheckConstraint(
            "irrigation_cost IS NULL OR irrigation_cost >= 0", name="ck_fin_irr_nonneg"
        ),
        CheckConstraint("other_cost IS NULL OR other_cost >= 0", name="ck_fin_other_nonneg"),
        Index("ix_financial_estimates_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    prediction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("yield_predictions.id", ondelete="CASCADE"), nullable=True
    )
    selling_price: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    seed_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    labour_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    fertilizer_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    irrigation_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    other_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    total_cost: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    gross_revenue: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    net_profit: Mapped[Optional[Decimal]] = mapped_column(MONEY, nullable=True)
    benefit_cost_ratio: Mapped[Optional[Decimal]] = mapped_column(BCR_TYPE, nullable=True)
    currency: Mapped[str] = mapped_column(
        CHAR(3), nullable=False, default="INR", server_default="INR"
    )
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="financial_estimates")
    prediction: Mapped[Optional["YieldPrediction"]] = relationship(
        back_populates="financial_estimates"
    )


class WeatherHistory(Base):
    """Stores district-level weather snapshots ONLY (no precise GPS lat/lon)."""

    __tablename__ = "weather_history"
    __table_args__ = (
        Index("ix_weather_history_district_observed", "district", "observed_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    farm_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("farms.id", ondelete="SET NULL"), nullable=True
    )
    district: Mapped[str] = mapped_column(String(80), nullable=False)
    temperature: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2), nullable=True)
    humidity: Mapped[Optional[Decimal]] = mapped_column(Numeric(6, 2), nullable=True)
    rainfall: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), nullable=True)
    wind_speed: Mapped[Optional[Decimal]] = mapped_column(Numeric(8, 2), nullable=True)
    weather_source: Mapped[str] = mapped_column(String(40), nullable=False, default="open_meteo")
    observed_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    farm: Mapped[Optional["Farm"]] = relationship(back_populates="weather_records")


class ActualHarvest(Base):
    __tablename__ = "actual_harvests"
    __table_args__ = (
        CheckConstraint("actual_yield >= 0", name="ck_actual_harvests_yield_nonneg"),
        CheckConstraint("harvested_area > 0", name="ck_actual_harvests_area_positive"),
        CheckConstraint(
            "verification_status IN ('user_reported', 'agronomist_verified', 'rejected')",
            name="ck_actual_harvests_status",
        ),
        Index("ix_actual_harvests_user_date", "user_id", "harvest_date"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    farm_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("farms.id", ondelete="SET NULL"), nullable=True
    )
    prediction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("yield_predictions.id", ondelete="SET NULL"), nullable=True
    )
    crop_type: Mapped[str] = mapped_column(String(60), nullable=False)
    actual_yield: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    measurement_unit: Mapped[str] = mapped_column(String(48), nullable=False)
    harvested_area: Mapped[Decimal] = mapped_column(QTY_NUM, nullable=False)
    harvest_date: Mapped[date] = mapped_column(Date, nullable=False)
    verification_status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="user_reported", server_default="user_reported"
    )
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="harvests")
    farm: Mapped[Optional["Farm"]] = relationship(back_populates="harvests")
    prediction: Mapped[Optional["YieldPrediction"]] = relationship(back_populates="harvests")


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (
        CheckConstraint("rating >= 1 AND rating <= 5", name="ck_feedback_rating_range"),
        Index("ix_feedback_user_created", "user_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID_PK, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID_PK, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    prediction_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        UUID_PK, ForeignKey("yield_predictions.id", ondelete="SET NULL"), nullable=True
    )
    rating: Mapped[int] = mapped_column(Integer, nullable=False)
    feedback_text: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correction: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    consent_for_research: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        TS_TZ, nullable=False, default=_utcnow, server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="feedback_entries")
    prediction: Mapped[Optional["YieldPrediction"]] = relationship(
        back_populates="feedback_entries"
    )
