"""
Yield Predictor & Agricultural Economics Service
Provides resilient yield estimation and financial revenue projections.
"""

import os
import logging
import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# Government Minimum Support Price (MSP) & Mandi Average Price (INR per kg)
CROP_MARKET_PRICES_INR = {
    "rice": 23.0,
    "wheat": 22.75,
    "cotton": 71.20,
    "maize": 20.90,
    "tomato": 16.0,
    "potato": 14.0,
    "chilli": 180.0,
    "groundnut": 63.77,
    "soybean": 46.00,
    "sugarcane": 3.40,
    "green gram": 85.58,
    "red gram": 75.50,
    "jowar": 31.80,
    "sunflower": 67.60,
    "turmeric": 125.0,
    "barley": 18.50,
    "watermelon": 12.0,
}

# Standard Indian Agronomic Baseline Yields (kg per acre)
CROP_BASELINES = {
    "rice": {"base": 2100.0, "opt_rain": 1100.0, "opt_temp": 28.0},
    "wheat": {"base": 1650.0, "opt_rain": 450.0, "opt_temp": 21.0},
    "cotton": {"base": 850.0, "opt_rain": 750.0, "opt_temp": 30.0},
    "maize": {"base": 2200.0, "opt_rain": 650.0, "opt_temp": 26.0},
    "tomato": {"base": 8500.0, "opt_rain": 600.0, "opt_temp": 24.0},
    "potato": {"base": 8800.0, "opt_rain": 500.0, "opt_temp": 20.0},
    "chilli": {"base": 950.0, "opt_rain": 700.0, "opt_temp": 27.0},
    "groundnut": {"base": 950.0, "opt_rain": 600.0, "opt_temp": 28.0},
    "soybean": {"base": 800.0, "opt_rain": 700.0, "opt_temp": 26.0},
    "sugarcane": {"base": 36000.0, "opt_rain": 1500.0, "opt_temp": 31.0},
    "green gram": {"base": 450.0, "opt_rain": 500.0, "opt_temp": 28.0},
    "red gram": {"base": 600.0, "opt_rain": 650.0, "opt_temp": 29.0},
    "jowar": {"base": 750.0, "opt_rain": 550.0, "opt_temp": 29.0},
    "sunflower": {"base": 650.0, "opt_rain": 550.0, "opt_temp": 26.0},
    "turmeric": {"base": 4500.0, "opt_rain": 1200.0, "opt_temp": 28.0},
    "barley": {"base": 1350.0, "opt_rain": 400.0, "opt_temp": 20.0},
    "watermelon": {"base": 11000.0, "opt_rain": 500.0, "opt_temp": 29.0},
}

SOIL_MULTIPLIERS = {
    "alluvial": 1.15,
    "black": 1.12,
    "loam": 1.10,
    "loamy": 1.10,
    "clay": 0.98,
    "clayey": 0.98,
    "red": 0.95,
    "silt": 1.02,
    "sandy": 0.85,
    "peaty": 0.90,
    "chalky": 0.88,
}

_model = None
_le_crop = None
_le_soil = None

def _initialize_model():
    """Safely loads or retrains the ML regression model."""
    global _model, _le_crop, _le_soil
    import joblib

    model_path = os.path.join(os.path.dirname(__file__), "..", "models", "yield_model.pkl")
    dataset_path = os.path.join(os.path.dirname(__file__), "..", "data", "clean_final_dataset.csv")

    if os.path.exists(model_path):
        try:
            saved = joblib.load(model_path)
            _model = saved["model"]
            _le_crop = saved.get("le_crop")
            _le_soil = saved.get("le_soil")
            logger.info("Successfully loaded ML yield model from %s", model_path)
            return
        except Exception as e:
            logger.warning("Existing pickle model incompatible (%s). Retraining...", e)

    # If load failed or not found, try retraining if dataset exists
    if os.path.exists(dataset_path):
        try:
            from sklearn.ensemble import GradientBoostingRegressor
            from sklearn.preprocessing import LabelEncoder

            data = pd.read_csv(dataset_path).dropna().reset_index(drop=True)
            data["crop_type"] = data["crop_type"].str.lower().str.strip()
            data["soil_type"] = data["soil_type"].str.lower().str.strip()

            le_crop = LabelEncoder()
            le_soil = LabelEncoder()
            data["crop_enc"] = le_crop.fit_transform(data["crop_type"])
            data["soil_enc"] = le_soil.fit_transform(data["soil_type"])

            X = data[["rainfall", "temperature", "soil_quality", "soil_enc", "crop_enc"]]
            y = data["yield"]

            regr = GradientBoostingRegressor(
                n_estimators=100, max_depth=5, learning_rate=0.08, random_state=42
            )
            regr.fit(X, y)

            _model = regr
            _le_crop = le_crop
            _le_soil = le_soil

            os.makedirs(os.path.dirname(model_path), exist_ok=True)
            joblib.dump({"model": regr, "le_crop": le_crop, "le_soil": le_soil, "version": "3.0"}, model_path)
            logger.info("Fresh yield model trained and saved to %s", model_path)
        except Exception as err:
            logger.error("Failed to train ML model: %s. Using expert agronomic fallback.", err)


def predict_crop_yield(rainfall: float, temperature: float, soil_quality: float, soil_type: str, crop_type: str) -> float:
    """
    Predicts yield per acre in kilograms using ML model with an agronomic fallback.
    """
    global _model, _le_crop, _le_soil
    if _model is None:
        _initialize_model()

    crop_clean = str(crop_type).lower().strip()
    soil_clean = str(soil_type).lower().strip()

    # If ML model is available and crop is recognized in training classes
    if _model is not None and _le_crop is not None and crop_clean in _le_crop.classes_:
        try:
            crop_enc = _le_crop.transform([crop_clean])[0]
            soil_enc = _le_soil.transform([soil_clean])[0] if soil_clean in _le_soil.classes_ else 0
            row = pd.DataFrame(
                [[rainfall, temperature, soil_quality, soil_enc, crop_enc]],
                columns=["rainfall", "temperature", "soil_quality", "soil_enc", "crop_enc"]
            )
            predicted = float(_model.predict(row)[0])
            # Ensure output is within sensible physical bounds (> 50 kg/acre)
            if predicted > 50:
                return round(predicted, 1)
        except Exception as e:
            logger.warning("ML prediction failed (%s). Falling back to agronomic formula.", e)

    # Agronomic Simulation Fallback
    baseline_info = CROP_BASELINES.get(crop_clean, {"base": 1500.0, "opt_rain": 800.0, "opt_temp": 26.0})
    base_yield = baseline_info["base"]

    # Soil multiplier
    soil_factor = SOIL_MULTIPLIERS.get(soil_clean, 1.0)

    # Soil quality rating (scale 1 to 10, baseline 5.5)
    sq_factor = 0.7 + (max(1.0, min(10.0, soil_quality)) / 10.0) * 0.55

    # Rainfall deviation penalty
    opt_rain = baseline_info["opt_rain"]
    rain_diff_pct = abs(rainfall - opt_rain) / (opt_rain + 1e-5)
    rain_factor = max(0.65, 1.15 - (rain_diff_pct * 0.45))

    # Temperature deviation penalty
    opt_temp = baseline_info["opt_temp"]
    temp_diff = abs(temperature - opt_temp)
    temp_factor = max(0.65, 1.05 - (temp_diff * 0.025))

    calculated = base_yield * soil_factor * sq_factor * rain_factor * temp_factor
    return round(float(calculated), 1)


def calculate_economics(crop_type: str, total_yield_kg: float) -> dict:
    """
    Computes estimated gross market value in INR based on current Mandi prices.
    """
    crop_clean = str(crop_type).lower().strip()
    price_per_kg = CROP_MARKET_PRICES_INR.get(crop_clean, 25.0)
    gross_revenue = round(total_yield_kg * price_per_kg, 2)
    quintals = round(total_yield_kg / 100.0, 2)

    return {
        "price_per_kg": price_per_kg,
        "price_per_quintal": round(price_per_kg * 100, 2),
        "total_quintals": quintals,
        "gross_revenue_inr": gross_revenue,
        "formatted_revenue": f"₹{gross_revenue:,.0f}",
    }
