"""
Automated Pytest Test Suite for KisanAI / Crop Solution
Tests yield estimation, economics, disease diagnosis, weather, and API endpoints.
"""

import pytest
import os
from app import app
from utils.yield_predictor import predict_crop_yield, calculate_economics
from utils.disease import detect_disease, get_treatment_plan, diagnose_by_symptoms
from utils.weather import get_district_weather


@pytest.fixture
def client():
    app.config["TESTING"] = True
    with app.test_client() as client:
        yield client


def test_health_check(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.get_json()
    assert data["status"] == "healthy"
    assert "version" in data


def test_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"KisanAI" in response.data or b"\xe0\xb0\x95\xe0\xb0\xbf\xe0\xb0\xb8\xe0\xb0\xbe\xe0\xb0\xa8\xe0\xb1\x8d" in response.data


def test_weather_endpoint(client):
    response = client.get("/api/weather?district=guntur")
    assert response.status_code == 200
    data = response.get_json()
    assert "temperature" in data
    assert "humidity" in data
    assert data["temperature"] > 0


def test_yield_prediction_basic():
    # Test common crops
    rice_yield = predict_crop_yield(rainfall=1100, temperature=28, soil_quality=7.0, soil_type="black", crop_type="rice")
    assert isinstance(rice_yield, float)
    assert rice_yield > 500  # Should be at least 500 kg/acre

    cotton_yield = predict_crop_yield(rainfall=750, temperature=30, soil_quality=6.0, soil_type="black", crop_type="cotton")
    assert isinstance(cotton_yield, float)
    assert cotton_yield > 200

    tomato_yield = predict_crop_yield(rainfall=600, temperature=24, soil_quality=8.0, soil_type="red", crop_type="tomato")
    assert isinstance(tomato_yield, float)
    assert tomato_yield > 1000


def test_economics_calculation():
    econ = calculate_economics(crop_type="rice", total_yield_kg=2000)
    assert econ["total_quintals"] == 20.0
    assert econ["price_per_kg"] == 23.0
    assert econ["gross_revenue_inr"] == 46000.0
    assert "₹46,000" in econ["formatted_revenue"]


def test_symptom_diagnosis():
    # Test symptom mapping
    mildew = diagnose_by_symptoms("chilli", ["powdery white dust on leaves"])
    assert "Mildew" in mildew

    curl = diagnose_by_symptoms("tomato", ["leaf curl wrinkle"])
    assert "Curl" in curl


def test_treatment_plan():
    plan = get_treatment_plan("rice", "Rice Blast")
    assert "Tricyclazole" in plan["pesticide"]
    assert "Pseudomonas" in plan["organic"]
    assert len(plan["tips"]) > 0


def test_predict_form_post(client):
    response = client.post("/predict", data={
        "crop_type": "rice",
        "soil_type": "black",
        "district": "guntur",
        "acre": "2.5",
        "rainfall": "900",
        "temperature": "29",
        "soil_quality": "7.0",
        "symptoms": ["yellow spots"]
    })
    assert response.status_code == 200
    assert b"Analysis Report" in response.data or b"\xe0\xb0\xa8\xe0\xb0\xbf\xe0\xb0\xb5\xe0\xb1\x87\xe0\xb0\xa6\xe0\xb0\xbf\xe0\xb0\x95" in response.data


def test_api_predict_json(client):
    response = client.post("/api/predict", json={
        "crop_type": "cotton",
        "soil_type": "black",
        "acre": 3.0,
        "rainfall": 800,
        "temperature": 31,
        "soil_quality": 6.5,
        "symptoms": ["worm holes caterpillar"]
    })
    assert response.status_code == 200
    data = response.get_json()
    assert data["success"] is True
    assert data["crop"] == "cotton"
    assert data["total_yield_kg"] > 0
    assert "economics" in data
    assert "diagnosis" in data
