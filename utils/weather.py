"""
Weather Integration Service
Fetches real-time weather data for Indian agricultural districts or GPS coordinates using Open-Meteo (free, no API key required).
"""

import urllib.request
import json
import logging

logger = logging.getLogger(__name__)

# Coordinates for major agricultural hubs in Andhra Pradesh & Telangana
DISTRICT_COORDINATES = {
    "guntur": {"name": "Guntur (గుంటూరు)", "lat": 16.3067, "lon": 80.4365, "avg_rain": 850},
    "warangal": {"name": "Warangal (వరంగల్)", "lat": 17.9784, "lon": 79.5941, "avg_rain": 950},
    "krishna": {"name": "Krishna / Vijayawada (కృష్ణా)", "lat": 16.5062, "lon": 80.6480, "avg_rain": 920},
    "kurnool": {"name": "Kurnool (కర్నూలు)", "lat": 15.8281, "lon": 78.0373, "avg_rain": 670},
    "east godavari": {"name": "East Godavari (తూర్పు గోదావరి)", "lat": 17.0005, "lon": 81.8040, "avg_rain": 1100},
    "west godavari": {"name": "West Godavari (పశ్చిమ గోదావరి)", "lat": 16.7107, "lon": 81.0952, "avg_rain": 1050},
    "anantapur": {"name": "Anantapur (అనంతపురం)", "lat": 14.6819, "lon": 77.6006, "avg_rain": 550},
    "karimnagar": {"name": "Karimnagar (కరీంనగర్)", "lat": 18.4386, "lon": 79.1288, "avg_rain": 900},
    "khammam": {"name": "Khammam (ఖమ్మం)", "lat": 17.2473, "lon": 80.1514, "avg_rain": 1020},
    "nalgonda": {"name": "Nalgonda (నల్గొండ)", "lat": 17.0577, "lon": 79.2684, "avg_rain": 750},
    "nizamabad": {"name": "Nizamabad (నిజామాబాద్)", "lat": 18.6725, "lon": 78.0941, "avg_rain": 980},
    "chittoor": {"name": "Chittoor (చిత్తూరు)", "lat": 13.2172, "lon": 79.1003, "avg_rain": 820},
    "kadapa": {"name": "YSR Kadapa (వైఎస్సార్ కడప)", "lat": 14.4673, "lon": 78.8242, "avg_rain": 700},
    "visakhapatnam": {"name": "Visakhapatnam (విశాఖపట్నం)", "lat": 17.6868, "lon": 83.2185, "avg_rain": 1150},
    "mahabubnagar": {"name": "Mahabubnagar (మహబూబ్‌నగర్)", "lat": 16.7488, "lon": 77.9856, "avg_rain": 680},
}


def get_weather_data(lat: float, lon: float) -> dict:
    """
    Fetches real-time temperature, humidity, and rainfall from Open-Meteo.
    """
    url = (
        f"https://api.open-meteo.com/v1/forecast?"
        f"latitude={lat:.4f}&longitude={lon:.4f}&"
        f"current=temperature_2m,relative_humidity_2m,precipitation,wind_speed_10m&"
        f"daily=precipitation_sum&timezone=auto"
    )

    try:
        req = urllib.request.Request(url, headers={"User-Agent": "CropAI-Assistant/2.0"})
        with urllib.request.urlopen(req, timeout=4) as response:
            payload = json.loads(response.read().decode("utf-8"))

        current = payload.get("current", {})
        temp = float(current.get("temperature_2m", 28.0))
        humidity = float(current.get("relative_humidity_2m", 65.0))
        daily = payload.get("daily", {})
        precip_sums = daily.get("precipitation_sum", [0.0])
        daily_rain = float(precip_sums[0]) if precip_sums else 0.0

        return {
            "success": True,
            "temperature": round(temp, 1),
            "humidity": round(humidity, 1),
            "rainfall_current": round(daily_rain, 1),
            "source": "Open-Meteo Real-Time Weather",
        }
    except Exception as e:
        logger.warning("Could not fetch real-time weather from Open-Meteo: %s", e)
        return {
            "success": False,
            "temperature": 28.5,
            "humidity": 65.0,
            "rainfall_current": 0.0,
            "source": "Seasonal Climatic Default",
        }


def get_district_weather(district_key: str) -> dict:
    """
    Returns weather for a known Indian district by name or key.
    """
    key = district_key.lower().strip()
    district = DISTRICT_COORDINATES.get(key)
    if not district:
        # Fallback to Guntur
        district = DISTRICT_COORDINATES["guntur"]

    weather = get_weather_data(district["lat"], district["lon"])
    weather["district_name"] = district["name"]
    weather["annual_rainfall_mm"] = district["avg_rain"]
    return weather
