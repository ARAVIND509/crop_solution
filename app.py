"""
KisanAI / Crop AI Solution
Production-Ready Flask Web Application & REST API
"""

import os
import uuid
import logging
from flask import Flask, render_template, request, jsonify, redirect, url_for
from werkzeug.utils import secure_filename
from dotenv import load_dotenv

from utils.yield_predictor import predict_crop_yield, calculate_economics, CROP_MARKET_PRICES_INR
from utils.disease import detect_disease, CROP_DISEASE_DB
from utils.weather import get_district_weather, get_weather_data, DISTRICT_COORDINATES
from utils.tts import get_or_create_tts

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("CropApp")

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 10 * 1024 * 1024  # 10 MB limit
app.config["UPLOAD_FOLDER"] = os.path.join(os.path.dirname(__file__), "static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}

os.makedirs(app.config["UPLOAD_FOLDER"], exist_ok=True)


# Telugu Names Translation Dictionary
CROP_TRANSLATIONS = {
    "rice": {"te": "వరి (Paddy / Rice)", "icon": "🌾"},
    "cotton": {"te": "పత్తి (Cotton)", "icon": "☁️"},
    "chilli": {"te": "మిరప (Chilli)", "icon": "🌶️"},
    "tomato": {"te": "టమాటా (Tomato)", "icon": "🍅"},
    "maize": {"te": "మొక్కజొన్న (Maize / Corn)", "icon": "🌽"},
    "groundnut": {"te": "వేరుశెనగ (Groundnut)", "icon": "🥜"},
    "wheat": {"te": "గోధుమ (Wheat)", "icon": "🌾"},
    "soybean": {"te": "సోయాబీన్ (Soybean)", "icon": "🌱"},
    "sugarcane": {"te": "చెరకు (Sugarcane)", "icon": "🎋"},
    "green gram": {"te": "పెసలు (Green Gram)", "icon": "🥣"},
    "red gram": {"te": "కందులు (Red Gram / Toor)", "icon": "🍲"},
    "jowar": {"te": "జొన్న (Jowar / Sorghum)", "icon": "🌾"},
    "sunflower": {"te": "పొద్దుతిరుగుడు (Sunflower)", "icon": "🌻"},
    "turmeric": {"te": "పసుపు (Turmeric)", "icon": "🫚"},
    "potato": {"te": "బంగాళాదుంప (Potato)", "icon": "🥔"},
    "barley": {"te": "బార్లీ (Barley)", "icon": "🌾"},
    "watermelon": {"te": "పుచ్చకాయ (Watermelon)", "icon": "🍉"},
}

SOIL_TRANSLATIONS = {
    "black": {"te": "నల్ల రేగడి నేల (Black Soil)", "icon": "🟫"},
    "red": {"te": "ఎర్ర నేల (Red Soil)", "icon": "🟧"},
    "alluvial": {"te": "ఒండ్రు నేల (Alluvial Soil)", "icon": "🟤"},
    "loam": {"te": "లోమీ / సారవంతమైన నేల (Loam Soil)", "icon": "🌱"},
    "clay": {"te": "బంకమట్టి నేల (Clay Soil)", "icon": "🧱"},
    "sandy": {"te": "ఇసుక నేల (Sandy Soil)", "icon": "🏖️"},
    "silt": {"te": "పూడిక నేల (Silt Soil)", "icon": "🍂"},
}


def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


@app.route("/")
def home():
    """Renders the main bilingual dashboard with smart defaults."""
    default_district = "guntur"
    weather = get_district_weather(default_district)

    return render_template(
        "index.html",
        crops=CROP_TRANSLATIONS,
        soils=SOIL_TRANSLATIONS,
        districts=DISTRICT_COORDINATES,
        default_district=default_district,
        weather=weather,
    )


@app.route("/api/weather")
def weather_endpoint():
    """Real-time weather API endpoint by coordinates or district name."""
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    district = request.args.get("district", type=str)

    if lat is not None and lon is not None:
        data = get_weather_data(lat, lon)
        return jsonify(data)

    if district:
        data = get_district_weather(district)
        return jsonify(data)

    return jsonify({"error": "Provide either lat/lon or district parameter"}), 400


@app.route("/predict", methods=["POST"])
def predict():
    """Unified crop yield, disease diagnosis, and economic advisory endpoint."""
    crop_type = str(request.form.get("crop_type", "rice")).lower().strip()
    soil_type = str(request.form.get("soil_type", "black")).lower().strip()
    district = str(request.form.get("district", "guntur")).lower().strip()

    # Numeric inputs with safe bounds
    try:
        acre = max(0.1, min(500.0, float(request.form.get("acre", 2.0))))
    except (ValueError, TypeError):
        acre = 2.0

    try:
        rainfall = max(0.0, min(3500.0, float(request.form.get("rainfall", 850.0))))
    except (ValueError, TypeError):
        rainfall = 850.0

    try:
        temperature = max(10.0, min(55.0, float(request.form.get("temperature", 28.0))))
    except (ValueError, TypeError):
        temperature = 28.0

    try:
        soil_quality = max(1.0, min(10.0, float(request.form.get("soil_quality", 6.5))))
    except (ValueError, TypeError):
        soil_quality = 6.5

    # Farmer-reported symptoms list
    symptoms = request.form.getlist("symptoms")

    # Secure file upload handling
    image_rel_path = None
    file = request.files.get("image")
    if file and file.filename and allowed_file(file.filename):
        ext = file.filename.rsplit(".", 1)[1].lower()
        unique_name = f"{uuid.uuid4().hex}.{ext}"
        save_path = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)
        file.save(save_path)
        image_rel_path = f"static/uploads/{unique_name}"

    # 1. Disease Diagnosis
    disease_result = detect_disease(
        image_path=os.path.join(os.path.dirname(__file__), image_rel_path) if image_rel_path else None,
        crop_type=crop_type,
        symptoms=symptoms
    )

    # 2. Yield Prediction & Economics
    yield_per_acre = predict_crop_yield(
        rainfall=rainfall,
        temperature=temperature,
        soil_quality=soil_quality,
        soil_type=soil_type,
        crop_type=crop_type
    )
    total_yield = round(yield_per_acre * acre, 1)
    economics = calculate_economics(crop_type, total_yield)

    # 3. Bilingual Audio Generation
    crop_te = CROP_TRANSLATIONS.get(crop_type, {}).get("te", crop_type)
    soil_te = SOIL_TRANSLATIONS.get(soil_type, {}).get("te", soil_type)

    te_speech = (
        f"{crop_te} పంటకు ఎకరానికి అంచనా దిగుబడి {yield_per_acre} కిలోలు. "
        f"మొత్తం {acre} ఎకరాలకు దిగుబడి {total_yield} కిలోలు. అంచనా మార్కెట్ విలువ {economics['formatted_revenue']}. "
        f"వ్యాధి స్థితి: {disease_result['disease_telugu']}. "
        f"రసాయన మందు: {disease_result['pesticide']}. "
        f"సేంద్రియ చికిత్స: {disease_result['organic']}."
    )
    en_speech = (
        f"Expected yield for {crop_type} is {yield_per_acre} kg per acre. "
        f"Total estimated harvest is {total_yield} kg with market value of {economics['formatted_revenue']}. "
        f"Diagnosis: {disease_result['disease']}. "
        f"Chemical spray: {disease_result['pesticide']}. "
        f"Organic treatment: {disease_result['organic']}."
    )

    te_audio = get_or_create_tts(te_speech, lang="te")
    en_audio = get_or_create_tts(en_speech, lang="en")

    return render_template(
        "result.html",
        crop_type=crop_type,
        crop_info=CROP_TRANSLATIONS.get(crop_type, {"te": crop_type, "icon": "🌾"}),
        soil_type=soil_type,
        soil_info=SOIL_TRANSLATIONS.get(soil_type, {"te": soil_type, "icon": "🌱"}),
        acre=acre,
        rainfall=rainfall,
        temperature=temperature,
        soil_quality=soil_quality,
        yield_per_acre=yield_per_acre,
        total_yield=total_yield,
        economics=economics,
        disease=disease_result,
        image_path=image_rel_path,
        te_audio=te_audio,
        en_audio=en_audio,
        te_speech=te_speech,
        en_speech=en_speech,
    )


@app.route("/api/predict", methods=["POST"])
def api_predict():
    """REST API endpoint for mobile apps and third-party integrations."""
    data = request.get_json(silent=True) or request.form

    crop_type = str(data.get("crop_type", "rice")).lower().strip()
    soil_type = str(data.get("soil_type", "black")).lower().strip()
    acre = float(data.get("acre", 1.0))
    rainfall = float(data.get("rainfall", 800.0))
    temperature = float(data.get("temperature", 28.0))
    soil_quality = float(data.get("soil_quality", 6.0))
    symptoms = data.get("symptoms", [])
    if isinstance(symptoms, str):
        symptoms = [symptoms]

    yield_per_acre = predict_crop_yield(rainfall, temperature, soil_quality, soil_type, crop_type)
    total_yield = round(yield_per_acre * acre, 1)
    economics = calculate_economics(crop_type, total_yield)
    disease_result = detect_disease(crop_type=crop_type, symptoms=symptoms)

    return jsonify({
        "success": True,
        "crop": crop_type,
        "soil": soil_type,
        "acre": acre,
        "yield_per_acre_kg": yield_per_acre,
        "total_yield_kg": total_yield,
        "economics": economics,
        "diagnosis": disease_result,
    })


@app.route("/health")
def health():
    return jsonify({
        "status": "healthy",
        "service": "crop-solution-ai",
        "version": "3.0.0"
    }), 200


@app.errorhandler(413)
def request_entity_too_large(error):
    return render_template("index.html", error="File size exceeds 10MB limit! Please upload a smaller photo."), 413


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
