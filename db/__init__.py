"""
Crop Solution Assistance v4.1 — Database Package

Exports engine/session helpers, declarative ORM models, and model-metadata seeding.
"""

from db.engine import (
    check_db_health,
    get_engine,
    get_session_factory,
    init_db,
    is_db_configured,
    normalize_database_url,
    reset_db_state,
    session_scope,
)
from db.models import (
    ActualHarvest,
    Base,
    DiseaseScreening,
    Farm,
    Feedback,
    FinancialEstimate,
    ModelVersion,
    User,
    UserSession,
    WeatherHistory,
    YieldPrediction,
)

__all__ = [
    "ActualHarvest",
    "Base",
    "DiseaseScreening",
    "Farm",
    "Feedback",
    "FinancialEstimate",
    "ModelVersion",
    "User",
    "UserSession",
    "WeatherHistory",
    "YieldPrediction",
    "check_db_health",
    "get_engine",
    "get_session_factory",
    "init_db",
    "is_db_configured",
    "normalize_database_url",
    "reset_db_state",
    "session_scope",
]
