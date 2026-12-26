"""
KisanAI / Crop AI Solution (v4.0)
Fast, secure, bilingual (Telugu + English) Flask Web App & REST API
with pre-trained offline ML Yield Prediction (split-calibrated 60/20/20 pipeline),
Rule-Based / Optional AI-Assisted Crop Screening, Live Open-Meteo Weather,
Editable Farm Economics Calculator, Sliding-Window Rate Limiting,
and On-Demand Bilingual TTS.

Zero runtime model training and zero CSV reading inside HTTP requests.
"""

import base64
import collections
import io
import logging
import math
import os
import tempfile
import threading
import time
import uuid
from typing import Deque, Dict, List, Optional, Tuple

from dotenv import load_dotenv
from flask import Flask, Response, jsonify, redirect, render_template, request, url_for
from PIL import Image, ImageOps, UnidentifiedImageError
from werkzeug.exceptions import BadRequest

from utils.disease import detect_disease, get_screening_crops
from utils.metrics import get_model_performance_metrics, load_precomputed_metadata
from utils.tts import get_or_create_tts
from utils.weather import DISTRICT_COORDINATES, get_district_weather, get_weather_data
from utils.yield_predictor import (
    ML_SUPPORTED_CROPS,
    ML_SUPPORTED_SOILS,
    calculate_economics,
    get_artifact_info,
    get_supported_categories,
    is_model_loaded,
    load_model_artifact,
    predict_crop_yield_detailed,
)

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("KisanAI")

APP_VERSION = "4.0.0"
APP_START_TIME = time.time()

# Load pre-trained ML artifact & precomputed evaluation metadata ONCE at startup
# (never inside request handlers or health probes).
_ARTIFACT_LOADED_AT_STARTUP = load_model_artifact()
_METADATA_LOADED_AT_STARTUP = load_precomputed_metadata() is not None
logger.info(
    "Startup complete: version=%s artifact_loaded=%s metadata_loaded=%s",
    APP_VERSION,
    _ARTIFACT_LOADED_AT_STARTUP,
    _METADATA_LOADED_AT_STARTUP,
)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _env_int(name: str, default: int, min_val: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        val = int(raw.strip())
        return max(min_val, val)
    except (ValueError, TypeError):
        return default


app = Flask(__name__)
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB strict cap
app.config["MAX_CONTENT_LENGTH"] = MAX_IMAGE_BYTES
app.config["RATE_LIMIT_ENABLED"] = _env_bool("RATE_LIMIT_ENABLED", True)
app.config["RATE_LIMIT_PER_MINUTE"] = _env_int("RATE_LIMIT_PER_MINUTE", 60, min_val=1)

PRIVATE_UPLOAD_DIR = os.path.join(tempfile.gettempdir(), "kisanai_uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ALLOWED_PIL_FORMATS = {"PNG": "png", "JPEG": "jpg", "WEBP": "webp"}
MAX_IMAGE_SIDE = 1600
THUMBNAIL_MAX_SIDE = 480
ORPHAN_TEMP_MAX_AGE_SECONDS = 300

# Decompression-bomb guardrail (~25 MP)
Image.MAX_IMAGE_PIXELS = 25_000_000

# Default numeric inputs (strictly inside CSV training domain when unspecified)
DEFAULT_ACRE = 2.0
DEFAULT_RAINFALL_MM = 550.0
DEFAULT_TEMPERATURE_C = 28.0
DEFAULT_SOIL_QUALITY = 6.5

COST_FIELDS = ("seed", "labour", "fertilizer", "irrigation", "other")

# Rate limiter configuration (in-memory, thread-safe sliding window)
RATE_LIMIT_WINDOW_SECONDS = 60.0
RATE_LIMIT_PATHS = {"/api/predict", "/predict", "/api/tts", "/api/weather", "/api/finance"}
_RATE_LIMIT_MAX_CLIENTS = 5000
_rate_limit_lock = threading.Lock()
_rate_limit_buckets: Dict[str, Deque[float]] = {}

# Bilingual crop & soil catalogs (no OS emojis in data labels)
CROP_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "barley": {"te": "బార్లీ", "en": "Barley"},
    "cotton": {"te": "పత్తి", "en": "Cotton"},
    "maize": {"te": "మొక్కజొన్న", "en": "Maize (Corn)"},
    "rice": {"te": "వరి", "en": "Rice (Paddy)"},
    "soybean": {"te": "సోయాబీన్", "en": "Soybean"},
    "wheat": {"te": "గోధుమ", "en": "Wheat"},
    "chilli": {"te": "మిరప", "en": "Chilli"},
    "groundnut": {"te": "వేరుశెనగ", "en": "Groundnut"},
    "tomato": {"te": "టమాటా", "en": "Tomato"},
    "sugarcane": {"te": "చెరకు", "en": "Sugarcane"},
    "green gram": {"te": "పెసలు", "en": "Green Gram"},
    "red gram": {"te": "కందులు", "en": "Red Gram (Toor)"},
    "jowar": {"te": "జొన్న", "en": "Jowar (Sorghum)"},
    "sunflower": {"te": "పొద్దుతిరుగుడు", "en": "Sunflower"},
    "turmeric": {"te": "పసుపు", "en": "Turmeric"},
    "potato": {"te": "బంగాళాదుంప", "en": "Potato"},
    "watermelon": {"te": "పుచ్చకాయ", "en": "Watermelon"},
}

SOIL_TRANSLATIONS: Dict[str, Dict[str, str]] = {
    "chalky": {"te": "సున్నపు నేల", "en": "Chalky Soil"},
    "clay": {"te": "బంకమట్టి నేల", "en": "Clay Soil"},
    "loam": {"te": "లోమీ / సారవంతమైన నేల", "en": "Loam Soil"},
    "peaty": {"te": "పీటీ నేల", "en": "Peaty Soil"},
    "sandy": {"te": "ఇసుక నేల", "en": "Sandy Soil"},
    "silt": {"te": "పూడిక నేల", "en": "Silt Soil"},
    "black": {"te": "నల్ల రేగడి నేల", "en": "Black Soil"},
    "red": {"te": "ఎర్ర నేల", "en": "Red Soil"},
    "alluvial": {"te": "ఒండ్రు నేల", "en": "Alluvial Soil"},
}

SYMPTOM_OPTIONS: List[Dict[str, str]] = [
    {"value": "yellow spots", "te": "పసుపు / గోధుమ మచ్చలు", "en": "Yellow / Brown Spots"},
    {"value": "powdery white dust", "te": "తెల్లని బూజు పొడి", "en": "Powdery White Dust"},
    {"value": "leaf curl wrinkle", "te": "ఆకు ముడత", "en": "Leaf Curl / Wrinkle"},
    {"value": "wilting droop", "te": "వాడిపోవడం", "en": "Wilting / Drooping"},
    {"value": "fruit rot black", "te": "కాయ / కాండం కుళ్ళు", "en": "Fruit / Stem Rot"},
    {"value": "rust orange pustules", "te": "తుప్పు మచ్చలు", "en": "Orange Rust Spots"},
    {"value": "worm holes caterpillar", "te": "పురుగు రంధ్రాలు", "en": "Worm / Pest Holes"},
]

SCREENING_CROPS_SET = set(get_screening_crops())
ML_CROPS_DICT = {k: CROP_TRANSLATIONS[k] for k in ML_SUPPORTED_CROPS if k in CROP_TRANSLATIONS}
EXTENDED_CROPS_DICT = {k: v for k, v in CROP_TRANSLATIONS.items() if k not in ML_SUPPORTED_CROPS}
ML_SOILS_DICT = {k: SOIL_TRANSLATIONS[k] for k in ML_SUPPORTED_SOILS if k in SOIL_TRANSLATIONS}
EXTENDED_SOILS_DICT = {k: v for k, v in SOIL_TRANSLATIONS.items() if k not in ML_SUPPORTED_SOILS}

CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "script-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
    "font-src 'self' https://fonts.gstatic.com; "
    "img-src 'self' data: blob:; "
    "media-src 'self' data: blob:; "
    "connect-src 'self' https://api.open-meteo.com https://cdn.jsdelivr.net; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "form-action 'self'; "
    "frame-ancestors 'none'"
)


def reset_rate_limiter() -> None:
    """Clears in-memory rate-limit counters (intended for unit tests)."""
    with _rate_limit_lock:
        _rate_limit_buckets.clear()


def _get_client_ip() -> str:
    forwarded = request.headers.get("X-Forwarded-For", "").strip()
    if forwarded:
        first_hop = forwarded.split(",", 1)[0].strip()
        if first_hop:
            return first_hop[:64]
    return (request.remote_addr or "unknown")[:64]


def _check_rate_limit(client_ip: str, limit: int) -> Tuple[bool, int]:
    """Returns (allowed, retry_after_seconds)."""
    now = time.monotonic()
    cutoff = now - RATE_LIMIT_WINDOW_SECONDS

    with _rate_limit_lock:
        # Bound memory by pruning stale clients if bucket count grows large
        if len(_rate_limit_buckets) > _RATE_LIMIT_MAX_CLIENTS:
            stale_keys = [
                ip for ip, dq in _rate_limit_buckets.items() if not dq or dq[-1] <= cutoff
            ]
            for ip in stale_keys:
                _rate_limit_buckets.pop(ip, None)

        dq = _rate_limit_buckets.get(client_ip)
        if dq is None:
            dq = collections.deque()
            _rate_limit_buckets[client_ip] = dq

        while dq and dq[0] <= cutoff:
            dq.popleft()

        if len(dq) >= limit:
            retry_after = max(1, int(math.ceil(RATE_LIMIT_WINDOW_SECONDS - (now - dq[0]))))
            return False, retry_after

        dq.append(now)
        return True, 0


@app.before_request
def enforce_rate_limit():
    if not app.config.get("RATE_LIMIT_ENABLED", True):
        return None
    if request.path not in RATE_LIMIT_PATHS:
        return None
    if request.path == "/predict" and request.method != "POST":
        return None

    limit = max(1, int(app.config.get("RATE_LIMIT_PER_MINUTE", 60)))
    allowed, retry_after = _check_rate_limit(_get_client_ip(), limit)
    if allowed:
        return None

    if request.path.startswith("/api/"):
        resp = jsonify({
            "success": False,
            "error": "Rate limit exceeded. Please wait before retrying.",
            "retry_after_seconds": retry_after,
        })
        resp.status_code = 429
    else:
        resp = Response(
            render_template(
                "error.html",
                code=429,
                title_en="Too Many Requests",
                title_te="చాలా అభ్యర్థనలు పంపబడ్డాయి",
                message_en=f"Rate limit exceeded. Please wait {retry_after} seconds and try again.",
                message_te=f"దయచేసి {retry_after} సెకన్లు వేచి ఉండి మళ్ళీ ప్రయత్నించండి.",
                app_version=APP_VERSION,
            ),
            status=429,
            mimetype="text/html",
        )
    resp.headers["Retry-After"] = str(retry_after)
    return resp


@app.template_filter("fmt_num")
def fmt_num(value, decimals: int = 1):
    if value is None:
        return "—"
    try:
        num = float(value)
        if not math.isfinite(num):
            return "—"
        return f"{num:,.{decimals}f}"
    except (ValueError, TypeError):
        return value


@app.after_request
def add_security_headers(response: Response) -> Response:
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "geolocation=(self), camera=(self)"
    response.headers["Content-Security-Policy"] = CONTENT_SECURITY_POLICY
    return response


def _is_vision_api_configured() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY", "").strip())


def _ensure_private_upload_dir() -> str:
    os.makedirs(PRIVATE_UPLOAD_DIR, mode=0o700, exist_ok=True)
    return PRIVATE_UPLOAD_DIR


def _sweep_stale_temp_uploads() -> None:
    """Best-effort cleanup of any orphaned private temp images older than 5 minutes."""
    try:
        if not os.path.isdir(PRIVATE_UPLOAD_DIR):
            return
        now = time.time()
        for name in os.listdir(PRIVATE_UPLOAD_DIR):
            path = os.path.join(PRIVATE_UPLOAD_DIR, name)
            if os.path.isfile(path) and (now - os.path.getmtime(path)) > ORPHAN_TEMP_MAX_AGE_SECONDS:
                try:
                    os.remove(path)
                except OSError:
                    pass
    except Exception as exc:
        logger.debug("Temp upload sweep skipped: %s", exc)


def _strip_metadata_copy(img: Image.Image, save_fmt: str) -> Image.Image:
    """Rebuilds a fresh image from pixels so EXIF, GPS, ICC, and comments are stripped."""
    img = ImageOps.exif_transpose(img)
    if save_fmt == "JPEG":
        target_mode = "L" if img.mode == "L" else "RGB"
        if img.mode != target_mode:
            if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
                rgba = img.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[-1])
                img = bg
            else:
                img = img.convert(target_mode)
    else:
        has_alpha = img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info)
        target_mode = "RGBA" if has_alpha else ("L" if img.mode == "L" else "RGB")
        if img.mode != target_mode:
            img = img.convert(target_mode)

    clean = Image.new(target_mode, img.size)
    clean.paste(img)
    return clean


def _make_preview_data_uri(clean_img: Image.Image) -> str:
    """Encodes a resized JPEG thumbnail as an inline data URI (no public static upload)."""
    thumb = clean_img.copy()
    if thumb.mode == "RGBA":
        bg = Image.new("RGB", thumb.size, (255, 255, 255))
        bg.paste(thumb, mask=thumb.split()[-1])
        thumb = bg
    elif thumb.mode != "RGB":
        thumb = thumb.convert("RGB")

    if max(thumb.size) > THUMBNAIL_MAX_SIDE:
        thumb.thumbnail((THUMBNAIL_MAX_SIDE, THUMBNAIL_MAX_SIDE), Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    thumb.save(buf, format="JPEG", quality=82, optimize=True)
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"


def _validate_and_process_image(
    file_storage,
) -> Tuple[Optional[str], Optional[str], Optional[str], int]:
    """
    Validates uploaded image using extension, size cap, and Pillow magic bytes.
    Strips EXIF/metadata, enforces MAX_IMAGE_SIDE, writes to PRIVATE_UPLOAD_DIR
    (deleted immediately after screening), and returns an inline data URI preview.

    Returns (temp_abs_path, preview_data_uri, error_message, http_status).
    """
    if not file_storage or not file_storage.filename:
        return None, None, None, 200

    raw_name = file_storage.filename
    if "." not in raw_name:
        return None, None, "Invalid file: please upload a JPG, PNG, or WebP leaf image.", 400

    ext = raw_name.rsplit(".", 1)[1].lower().strip()
    if ext not in ALLOWED_EXTENSIONS:
        return (
            None,
            None,
            f"Unsupported file type '.{ext}'. Only JPG, PNG, and WebP leaf photos are accepted.",
            400,
        )

    raw_bytes = file_storage.read()
    if not raw_bytes:
        return None, None, "Uploaded file is empty. Please select a valid leaf photo.", 400
    if len(raw_bytes) > MAX_IMAGE_BYTES:
        return (
            None,
            None,
            "Uploaded image exceeds the 5 MB limit. Please choose a smaller photo.",
            413,
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img_check:
            img_check.verify()

        with Image.open(io.BytesIO(raw_bytes)) as img:
            fmt = (img.format or "").upper()
            if fmt not in ALLOWED_PIL_FORMATS:
                return (
                    None,
                    None,
                    "Invalid image format. Only real JPG, PNG, and WebP photos are allowed.",
                    400,
                )

            out_ext = ALLOWED_PIL_FORMATS[fmt]
            clean_img = _strip_metadata_copy(img, fmt)

            if max(clean_img.size) > MAX_IMAGE_SIDE:
                clean_img.thumbnail((MAX_IMAGE_SIDE, MAX_IMAGE_SIDE), Image.Resampling.LANCZOS)

            preview_data_uri = _make_preview_data_uri(clean_img)

            _sweep_stale_temp_uploads()
            upload_dir = _ensure_private_upload_dir()
            temp_path = os.path.join(upload_dir, f"{uuid.uuid4().hex}.{out_ext}")
            save_kwargs = {"quality": 88, "optimize": True} if fmt == "JPEG" else {}
            clean_img.save(temp_path, format=fmt, **save_kwargs)
            return temp_path, preview_data_uri, None, 200
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        return (
            None,
            None,
            "The uploaded file is not a valid image (corrupted, oversized dimensions, or renamed file). "
            "Please upload a clear JPG, PNG, or WebP leaf photo.",
            400,
        )


def _delete_temp_file(path: Optional[str]) -> None:
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except OSError as exc:
        logger.debug("Could not remove temp upload: %s", exc)


def _parse_bounded_float(
    raw_value,
    default: Optional[float],
    min_val: float,
    max_val: float,
    field_name: str,
    decimals: int = 2,
) -> Tuple[Optional[float], Optional[str], bool]:
    """
    Parses a finite numeric value within [min_val, max_val].
    Returns (value, error_message, was_provided).
    Rejects booleans, non-numeric strings, NaN, Infinity, and -Infinity.
    """
    if raw_value is None or (isinstance(raw_value, str) and raw_value.strip() == ""):
        return default, None, False
    if isinstance(raw_value, bool):
        return None, f"Invalid numeric value for '{field_name}'.", False
    try:
        val = float(raw_value)
    except (ValueError, TypeError):
        return None, f"Invalid numeric value for '{field_name}'.", False
    if not math.isfinite(val):
        return None, f"'{field_name}' must be a finite number (NaN/Infinity rejected).", False
    if val < min_val or val > max_val:
        return None, f"'{field_name}' must be between {min_val} and {max_val}.", False
    return round(val, decimals), None, True


def _parse_optional_finance_inputs(
    data,
) -> Tuple[Optional[float], Optional[Dict[str, Optional[float]]], Optional[str]]:
    """Parses optional user-entered selling price and cost breakdown without inventing defaults."""
    selling_price, err, _ = _parse_bounded_float(
        data.get("selling_price_per_kg"),
        default=None,
        min_val=0.0,
        max_val=100_000.0,
        field_name="selling_price_per_kg",
    )
    if err:
        return None, None, err

    nested_costs = data.get("costs") if isinstance(data, dict) else None
    if nested_costs is not None and not isinstance(nested_costs, dict):
        return None, None, "'costs' must be an object mapping cost categories to numbers."

    costs: Dict[str, Optional[float]] = {}
    any_cost = False
    for key in COST_FIELDS:
        raw = None
        if isinstance(nested_costs, dict) and key in nested_costs:
            raw = nested_costs.get(key)
        else:
            raw = data.get(f"cost_{key}")
        val, err, provided = _parse_bounded_float(
            raw,
            default=None,
            min_val=0.0,
            max_val=100_000_000.0,
            field_name=f"cost_{key}",
        )
        if err:
            return None, None, err
        costs[key] = val
        if provided:
            any_cost = True

    return selling_price, (costs if any_cost else None), None


def _normalize_source_tag(raw_source: Optional[str], was_provided: bool) -> str:
    if not was_provided:
        return "default"
    tag = str(raw_source or "").strip().lower()
    if tag in ("user", "weather_api"):
        return tag
    return "user"


def _home_context(error: Optional[str] = None) -> dict:
    default_district = "guntur"
    weather = get_district_weather(default_district)
    artifact = get_artifact_info()
    return dict(
        crops=CROP_TRANSLATIONS,
        ml_crops=ML_CROPS_DICT,
        extended_crops=EXTENDED_CROPS_DICT,
        ml_crop_ids=list(ML_SUPPORTED_CROPS),
        soils=SOIL_TRANSLATIONS,
        ml_soils=ML_SOILS_DICT,
        extended_soils=EXTENDED_SOILS_DICT,
        ml_soil_ids=list(ML_SUPPORTED_SOILS),
        screening_crops=sorted(SCREENING_CROPS_SET),
        symptoms=SYMPTOM_OPTIONS,
        districts=DISTRICT_COORDINATES,
        default_district=default_district,
        weather=weather,
        error=error,
        app_version=APP_VERSION,
        vision_api_configured=_is_vision_api_configured(),
        artifact_info=artifact,
        units_verified=artifact.get("units_verified", False),
        yield_unit_label=artifact.get("yield_unit_label", "yield units (unverified)"),
    )


def _build_analysis_payload(
    crop_type: str,
    soil_type: str,
    acre: float,
    rainfall: float,
    temperature: float,
    soil_quality: float,
    symptoms: List[str],
    image_abs_path: Optional[str] = None,
    selling_price_per_kg: Optional[float] = None,
    costs: Optional[Dict[str, Optional[float]]] = None,
) -> dict:
    # 1. Honest disease screening pipeline
    disease_result = detect_disease(
        image_path=image_abs_path,
        crop_type=crop_type,
        symptoms=symptoms,
    )

    # 2. Pre-trained ML yield prediction (never substitutes unknown categories)
    yield_detail = predict_crop_yield_detailed(
        rainfall=rainfall,
        temperature=temperature,
        soil_quality=soil_quality,
        soil_type=soil_type,
        crop_type=crop_type,
    )
    yield_value = yield_detail.get("yield_value")
    if yield_value is None:
        yield_value = yield_detail.get("yield_per_acre_kg")
    total_yield = round(yield_value * acre, 1) if yield_value is not None else None

    # 3. Transparent user-entered economics (never fabricates prices or costs)
    economics = calculate_economics(
        total_yield_kg=total_yield,
        selling_price_per_kg=selling_price_per_kg,
        costs=costs,
    )

    return {
        "disease": disease_result,
        "yield_detail": yield_detail,
        "yield_per_acre": yield_value,
        "total_yield": total_yield,
        "economics": economics,
    }


def _build_speech_texts(
    crop_info: Dict[str, str],
    acre: float,
    yield_value: Optional[float],
    total_yield: Optional[float],
    yield_unit_label: str,
    units_verified: bool,
    economics: dict,
    disease: dict,
) -> Tuple[str, str]:
    te_parts: List[str] = []
    en_parts: List[str] = []

    if yield_value is not None and total_yield is not None:
        unit_en = "kilograms per acre" if units_verified else yield_unit_label
        te_parts.append(
            f"{crop_info['te']} పంటకు ప్రయోగాత్మక అంచనా దిగుబడి {yield_value:.0f} యూనిట్లు "
            f"(మూల డేటా యూనిట్లు నిర్ధారించబడలేదు). మొత్తం {acre} ఎకరాలకు {total_yield:.0f} యూనిట్లు."
        )
        en_parts.append(
            f"Experimental estimate for {crop_info['en']} is {yield_value:.0f} {unit_en}. "
            f"Scaled over {acre} acres: {total_yield:.0f} total units."
        )
    else:
        te_parts.append(
            f"{crop_info['te']} లేదా ఎంపిక చేసిన నేల రకానికి ML దిగుబడి మోడల్ శిక్షణ లేదు. "
            f"కాబట్టి దిగుబడి అంచనా చూపించలేదు."
        )
        en_parts.append(
            f"The selected crop ({crop_info['en']}) or soil type is not in the trained ML dataset, "
            f"so no yield estimate is produced."
        )

    if economics.get("formatted_revenue"):
        te_parts.append(f"అంచనా ఆదాయం {economics['formatted_revenue']}.")
        en_parts.append(f"Estimated gross revenue is {economics['formatted_revenue']}.")

    te_parts.append(f"పంట ఆరోగ్య స్థితి: {disease.get('disease_telugu') or disease.get('disease')}.")
    en_parts.append(f"Crop screening status: {disease.get('disease_label') or disease.get('disease')}.")

    if disease.get("pesticide"):
        te_parts.append(f"సూచన: {disease['pesticide']}.")
        en_parts.append(f"Reference guidance: {disease['pesticide']}.")
    if disease.get("organic"):
        te_parts.append(f"సేంద్రియ పద్ధతి: {disease['organic']}.")
        en_parts.append(f"Organic option: {disease['organic']}.")

    return " ".join(te_parts)[:900], " ".join(en_parts)[:900]


def _serialize_category_list(mapping: Dict[str, Dict[str, str]], ml_set: set, is_crop: bool) -> List[dict]:
    items = []
    for key, labels in mapping.items():
        entry = {
            "id": key,
            "name_en": labels["en"],
            "name_te": labels["te"],
            "ml_supported": key in ml_set,
        }
        if is_crop:
            entry["screening_supported"] = key in SCREENING_CROPS_SET
        items.append(entry)
    return items


@app.route("/")
def home():
    """Renders the main bilingual KisanAI advisor & screening dashboard."""
    return render_template("index.html", **_home_context())


@app.route("/methodology")
def methodology():
    """Transparent Model Card powered by precomputed 60/20/20 CV & test metadata."""
    live_metrics = get_model_performance_metrics()
    artifact = get_artifact_info()
    return render_template(
        "methodology.html",
        metrics=live_metrics,
        artifact_info=artifact,
        ml_crops=ML_CROPS_DICT,
        extended_crops=EXTENDED_CROPS_DICT,
        ml_soils=ML_SOILS_DICT,
        extended_soils=EXTENDED_SOILS_DICT,
        screening_crops=sorted(SCREENING_CROPS_SET),
        crop_count=len(CROP_TRANSLATIONS),
        soil_count=len(SOIL_TRANSLATIONS),
        ml_crop_count=len(ML_CROPS_DICT),
        ml_soil_count=len(ML_SOILS_DICT),
        units_verified=artifact.get("units_verified", False),
        yield_unit_label=artifact.get("yield_unit_label", "yield units (unverified)"),
        app_version=APP_VERSION,
    )


@app.route("/api-docs")
def api_docs():
    """Interactive REST API developer documentation."""
    artifact = get_artifact_info()
    return render_template(
        "api_docs.html",
        ml_crops=list(ML_SUPPORTED_CROPS),
        ml_soils=list(ML_SUPPORTED_SOILS),
        extended_crops=sorted(EXTENDED_CROPS_DICT.keys()),
        extended_soils=sorted(EXTENDED_SOILS_DICT.keys()),
        screening_crops=sorted(SCREENING_CROPS_SET),
        artifact_info=artifact,
        rate_limit_per_minute=app.config.get("RATE_LIMIT_PER_MINUTE", 60),
        app_version=APP_VERSION,
    )


@app.route("/predict", methods=["POST"])
def predict():
    """Unified yield prediction, screening, and optional economics page (fast, non-blocking)."""
    crop_type = str(request.form.get("crop_type", "rice")).lower().strip()
    soil_type = str(request.form.get("soil_type", "clay")).lower().strip()
    district = str(request.form.get("district", "guntur")).lower().strip()

    if crop_type not in CROP_TRANSLATIONS:
        return render_template("index.html", **_home_context(error=f"Unsupported crop '{crop_type}'.")), 400
    if soil_type not in SOIL_TRANSLATIONS:
        return render_template("index.html", **_home_context(error=f"Unsupported soil type '{soil_type}'.")), 400

    acre, err, acre_given = _parse_bounded_float(
        request.form.get("acre"), DEFAULT_ACRE, 0.1, 1000.0, "Area (Acres)", decimals=2
    )
    if err:
        return render_template("index.html", **_home_context(error=err)), 400

    rainfall, err, rain_given = _parse_bounded_float(
        request.form.get("rainfall"), DEFAULT_RAINFALL_MM, 0.0, 4000.0, "Rainfall (mm)", decimals=2
    )
    if err:
        return render_template("index.html", **_home_context(error=err)), 400

    temperature, err, temp_given = _parse_bounded_float(
        request.form.get("temperature"), DEFAULT_TEMPERATURE_C, 0.0, 55.0, "Temperature (°C)", decimals=2
    )
    if err:
        return render_template("index.html", **_home_context(error=err)), 400

    soil_quality, err, sq_given = _parse_bounded_float(
        request.form.get("soil_quality"), DEFAULT_SOIL_QUALITY, 1.0, 10.0, "Soil Quality", decimals=2
    )
    if err:
        return render_template("index.html", **_home_context(error=err)), 400

    selling_price, costs, fin_err = _parse_optional_finance_inputs(request.form)
    if fin_err:
        return render_template("index.html", **_home_context(error=fin_err)), 400

    symptoms = [s.strip() for s in request.form.getlist("symptoms") if s.strip()]

    input_sources = {
        "rainfall": _normalize_source_tag(request.form.get("rainfall_source"), rain_given),
        "temperature": _normalize_source_tag(request.form.get("temperature_source"), temp_given),
        "soil_quality": "user" if sq_given else "default",
        "acre": "user" if acre_given else "default",
        "district": district if district in DISTRICT_COORDINATES else "default",
    }

    # Validate & process leaf photo privately (never written to static/uploads/)
    temp_img_path, image_data_uri, upload_err, upload_status = _validate_and_process_image(
        request.files.get("image")
    )
    if upload_err:
        return render_template("index.html", **_home_context(error=upload_err)), upload_status

    try:
        payload = _build_analysis_payload(
            crop_type=crop_type,
            soil_type=soil_type,
            acre=acre,
            rainfall=rainfall,
            temperature=temperature,
            soil_quality=soil_quality,
            symptoms=symptoms,
            image_abs_path=temp_img_path,
            selling_price_per_kg=selling_price,
            costs=costs,
        )
    finally:
        # Always erase private temporary image on both success and exception paths
        _delete_temp_file(temp_img_path)

    crop_info = CROP_TRANSLATIONS[crop_type]
    soil_info = SOIL_TRANSLATIONS[soil_type]
    district_info = DISTRICT_COORDINATES.get(district, DISTRICT_COORDINATES["guntur"])
    yield_detail = payload["yield_detail"]
    econ = payload["economics"]
    dis = payload["disease"]
    units_verified = yield_detail.get("units_verified", False)
    yield_unit_label = yield_detail.get("yield_unit_label", "yield units (unverified)")

    te_speech, en_speech = _build_speech_texts(
        crop_info=crop_info,
        acre=acre,
        yield_value=payload["yield_per_acre"],
        total_yield=payload["total_yield"],
        yield_unit_label=yield_unit_label,
        units_verified=units_verified,
        economics=econ,
        disease=dis,
    )

    return render_template(
        "result.html",
        crop_type=crop_type,
        crop_info=crop_info,
        soil_type=soil_type,
        soil_info=soil_info,
        district=district if district in DISTRICT_COORDINATES else "guntur",
        district_name=district_info["name"],
        acre=acre,
        rainfall=rainfall,
        temperature=temperature,
        soil_quality=soil_quality,
        symptoms=symptoms,
        input_sources=input_sources,
        yield_detail=yield_detail,
        mode=yield_detail.get("mode"),
        ml_prediction_available=yield_detail.get("ml_prediction_available", False),
        yield_value=payload["yield_per_acre"],
        yield_per_acre=payload["yield_per_acre"],
        total_yield=payload["total_yield"],
        yield_unit_label=yield_unit_label,
        units_verified=units_verified,
        prediction_disclaimer=yield_detail.get("prediction_disclaimer"),
        model_id=yield_detail.get("model_id"),
        model_name=yield_detail.get("model_name"),
        model_version=yield_detail.get("model_version"),
        economics=econ,
        disease=dis,
        image_data_uri=image_data_uri,
        image_path=image_data_uri,
        te_speech=te_speech,
        en_speech=en_speech,
        ml_crop_ids=list(ML_SUPPORTED_CROPS),
        ml_soil_ids=list(ML_SUPPORTED_SOILS),
        artifact_info=get_artifact_info(),
        app_version=APP_VERSION,
    )


@app.route("/api/weather")
def weather_endpoint():
    """Real-time weather API proxy powered by Open-Meteo (no key required)."""
    raw_lat = request.args.get("lat")
    raw_lon = request.args.get("lon")
    district = request.args.get("district")

    if raw_lat is not None or raw_lon is not None:
        if raw_lat is None or raw_lon is None:
            return jsonify({"success": False, "error": "Both 'lat' and 'lon' parameters are required."}), 400
        lat, lat_err, _ = _parse_bounded_float(raw_lat, None, -90.0, 90.0, "lat", decimals=4)
        if lat_err or lat is None:
            return jsonify({"success": False, "error": lat_err or "Invalid latitude."}), 400
        lon, lon_err, _ = _parse_bounded_float(raw_lon, None, -180.0, 180.0, "lon", decimals=4)
        if lon_err or lon is None:
            return jsonify({"success": False, "error": lon_err or "Invalid longitude."}), 400
        return jsonify(get_weather_data(lat, lon))

    if district is not None:
        key = district.strip().lower()
        if not key:
            return jsonify({"success": False, "error": "District parameter cannot be empty."}), 400
        result = get_district_weather(key)
        result["known_district"] = key in DISTRICT_COORDINATES
        return jsonify(result)

    return jsonify({"success": False, "error": "Provide either lat/lon or district parameter."}), 400


@app.route("/api/predict", methods=["POST"])
def api_predict():
    """Strictly validated REST JSON API for scenario simulation and external clients."""
    if request.is_json:
        try:
            data = request.get_json(silent=False)
        except (BadRequest, ValueError):
            return jsonify({"success": False, "error": "Malformed JSON request body."}), 400
        if not isinstance(data, dict):
            return jsonify({"success": False, "error": "JSON body must be an object."}), 400
    else:
        data = request.form.to_dict(flat=True)
        if not data:
            return jsonify({"success": False, "error": "Request body is required."}), 400

    crop_type = str(data.get("crop_type", "rice")).lower().strip()
    soil_type = str(data.get("soil_type", "clay")).lower().strip()
    raw_strict = data.get("strict", False)
    if isinstance(raw_strict, str):
        strict = raw_strict.strip().lower() in ("true", "1", "yes")
    else:
        strict = bool(raw_strict)

    if crop_type not in CROP_TRANSLATIONS:
        return jsonify({
            "success": False,
            "error": f"Unsupported crop_type '{crop_type}'.",
            "ml_supported_crops": list(ML_SUPPORTED_CROPS),
            "all_crops": sorted(CROP_TRANSLATIONS.keys()),
        }), 400
    if soil_type not in SOIL_TRANSLATIONS:
        return jsonify({
            "success": False,
            "error": f"Unsupported soil_type '{soil_type}'.",
            "ml_supported_soils": list(ML_SUPPORTED_SOILS),
            "all_soils": sorted(SOIL_TRANSLATIONS.keys()),
        }), 400

    if strict and (crop_type not in ML_SUPPORTED_CROPS or soil_type not in ML_SUPPORTED_SOILS):
        return jsonify({
            "success": False,
            "mode": "unsupported_category",
            "ml_prediction_available": False,
            "error": (
                f"Strict mode rejected unsupported ML category: crop='{crop_type}', soil='{soil_type}'. "
                "The trained ML model supports only CSV categories."
            ),
            "supported_crops": list(ML_SUPPORTED_CROPS),
            "supported_soils": list(ML_SUPPORTED_SOILS),
        }), 400

    acre, err, acre_given = _parse_bounded_float(data.get("acre"), 1.0, 0.1, 1000.0, "acre", decimals=2)
    if err:
        return jsonify({"success": False, "error": err}), 400
    rainfall, err, rain_given = _parse_bounded_float(
        data.get("rainfall"), DEFAULT_RAINFALL_MM, 0.0, 4000.0, "rainfall", decimals=2
    )
    if err:
        return jsonify({"success": False, "error": err}), 400
    temperature, err, temp_given = _parse_bounded_float(
        data.get("temperature"), DEFAULT_TEMPERATURE_C, 0.0, 55.0, "temperature", decimals=2
    )
    if err:
        return jsonify({"success": False, "error": err}), 400
    soil_quality, err, sq_given = _parse_bounded_float(
        data.get("soil_quality"), DEFAULT_SOIL_QUALITY, 1.0, 10.0, "soil_quality", decimals=2
    )
    if err:
        return jsonify({"success": False, "error": err}), 400

    selling_price, costs, fin_err = _parse_optional_finance_inputs(data)
    if fin_err:
        return jsonify({"success": False, "error": fin_err}), 400

    raw_symptoms = data.get("symptoms", [])
    if isinstance(raw_symptoms, str):
        symptoms = [raw_symptoms.strip()] if raw_symptoms.strip() else []
    elif isinstance(raw_symptoms, list):
        if not all(isinstance(item, str) for item in raw_symptoms):
            return jsonify({"success": False, "error": "'symptoms' items must be strings."}), 400
        symptoms = [item.strip() for item in raw_symptoms if item.strip()]
    else:
        return jsonify({"success": False, "error": "'symptoms' must be a list of strings."}), 400

    payload = _build_analysis_payload(
        crop_type=crop_type,
        soil_type=soil_type,
        acre=acre,
        rainfall=rainfall,
        temperature=temperature,
        soil_quality=soil_quality,
        symptoms=symptoms,
        selling_price_per_kg=selling_price,
        costs=costs,
    )
    yd = payload["yield_detail"]

    return jsonify({
        "success": True,
        "mode": yd.get("mode"),
        "ml_prediction_available": yd.get("ml_prediction_available", False),
        "crop": crop_type,
        "soil": soil_type,
        "acre": acre,
        "inputs": {
            "rainfall": rainfall,
            "temperature": temperature,
            "soil_quality": soil_quality,
        },
        "input_sources": {
            "rainfall": _normalize_source_tag(data.get("rainfall_source"), rain_given),
            "temperature": _normalize_source_tag(data.get("temperature_source"), temp_given),
            "soil_quality": "user" if sq_given else "default",
            "acre": "user" if acre_given else "default",
        },
        "yield_value": payload["yield_per_acre"],
        "yield_unit_label": yd.get("yield_unit_label", "yield units (unverified)"),
        "units_verified": yd.get("units_verified", False),
        "prediction_disclaimer": yd.get("prediction_disclaimer"),
        "yield_per_acre_kg": payload["yield_per_acre"],
        "total_yield_kg": payload["total_yield"],
        "yield_detail": yd,
        "economics": payload["economics"],
        "diagnosis": payload["disease"],
    })


@app.route("/api/finance", methods=["POST"])
def api_finance():
    """Calculates Revenue, Total Cost, Net Profit, and BCR strictly from user-entered values."""
    if not request.is_json:
        return jsonify({"success": False, "error": "JSON request body is required."}), 400
    try:
        data = request.get_json(silent=False)
    except (BadRequest, ValueError):
        return jsonify({"success": False, "error": "Malformed JSON request body."}), 400
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "JSON body must be an object."}), 400

    total_yield_kg, err, _ = _parse_bounded_float(
        data.get("total_yield_kg"),
        default=None,
        min_val=0.0,
        max_val=100_000_000.0,
        field_name="total_yield_kg",
        decimals=2,
    )
    if err:
        return jsonify({"success": False, "error": err}), 400

    selling_price, costs, fin_err = _parse_optional_finance_inputs(data)
    if fin_err:
        return jsonify({"success": False, "error": fin_err}), 400

    economics = calculate_economics(
        total_yield_kg=total_yield_kg,
        selling_price_per_kg=selling_price,
        costs=costs,
    )
    return jsonify({"success": True, "economics": economics})


@app.route("/api/tts", methods=["POST"])
def api_tts():
    """On-demand bilingual TTS endpoint (cached, atomic write, max 900 chars)."""
    if not request.is_json:
        return jsonify({"success": False, "error": "JSON request body is required."}), 400
    try:
        data = request.get_json(silent=False)
    except (BadRequest, ValueError):
        return jsonify({"success": False, "error": "Malformed JSON request body."}), 400
    if not isinstance(data, dict):
        return jsonify({"success": False, "error": "JSON body must be an object."}), 400

    raw_text = data.get("text", "")
    if not isinstance(raw_text, str):
        return jsonify({"success": False, "error": "'text' must be a string."}), 400
    text = raw_text.strip()
    lang = str(data.get("lang", "te")).lower().strip()

    if not text:
        return jsonify({"success": False, "error": "Text is required."}), 400
    if len(text) > 900:
        return jsonify({"success": False, "error": "Text exceeds 900 character limit."}), 400
    if lang not in ("te", "en"):
        return jsonify({"success": False, "error": "Language must be 'te' or 'en'."}), 400

    audio_rel = get_or_create_tts(text, lang=lang)
    if not audio_rel:
        return jsonify({
            "success": False,
            "fallback": "web_speech",
            "error": "Server TTS unavailable; use browser Web Speech API fallback.",
        }), 503

    return jsonify({"success": True, "audio_url": "/" + audio_rel, "lang": lang})


@app.route("/api/metrics")
def api_metrics():
    """Returns precomputed models/model_metadata.json instantly (503 if missing; never trains)."""
    metrics = get_model_performance_metrics()
    if not metrics or not metrics.get("metadata_available", False):
        return jsonify({
            "success": False,
            "metadata_available": False,
            "error": "Precomputed model metadata is unavailable. Run train.py offline.",
        }), 503
    return jsonify(metrics)


@app.route("/api/crops")
def api_crops():
    """Catalog separating ML-supported CSV categories from extended screening-only entries."""
    ml_crops_list = _serialize_category_list(ML_CROPS_DICT, set(ML_SUPPORTED_CROPS), is_crop=True)
    ext_crops_list = _serialize_category_list(EXTENDED_CROPS_DICT, set(ML_SUPPORTED_CROPS), is_crop=True)
    ml_soils_list = _serialize_category_list(ML_SOILS_DICT, set(ML_SUPPORTED_SOILS), is_crop=False)
    ext_soils_list = _serialize_category_list(EXTENDED_SOILS_DICT, set(ML_SUPPORTED_SOILS), is_crop=False)
    artifact = get_artifact_info()

    return jsonify({
        "ml_supported_crops": ml_crops_list,
        "extended_screening_crops": ext_crops_list,
        "ml_supported_soils": ml_soils_list,
        "extended_soils": ext_soils_list,
        "ml_crop_ids": list(ML_SUPPORTED_CROPS),
        "ml_soil_ids": list(ML_SUPPORTED_SOILS),
        "screening_crops": sorted(SCREENING_CROPS_SET),
        "crops": ml_crops_list + ext_crops_list,
        "soils": SOIL_TRANSLATIONS,
        "ml_crop_count": len(ml_crops_list),
        "ml_soil_count": len(ml_soils_list),
        "count": len(ml_crops_list) + len(ext_crops_list),
        "model_id": artifact.get("model_id"),
        "model_version": artifact.get("model_version"),
        "units_verified": artifact.get("units_verified", False),
        "yield_unit_label": artifact.get("yield_unit_label", "yield units (unverified)"),
    })


@app.route("/health/live")
def health_live():
    """Lightweight liveness probe (never touches ML artifact or disk)."""
    return jsonify({
        "status": "alive",
        "service": "kisanai-crop-solution",
        "version": APP_VERSION,
        "uptime_seconds": round(time.time() - APP_START_TIME, 1),
    }), 200


@app.route("/health/ready")
def health_ready():
    """Readiness probe: 200 only when pre-trained ML artifact is loaded, else 503."""
    loaded = is_model_loaded()
    info = get_artifact_info() if loaded else {}
    metadata_loaded = load_precomputed_metadata() is not None
    status_code = 200 if loaded else 503
    return jsonify({
        "status": "ready" if loaded else "not_ready",
        "model_loaded": loaded,
        "model_id": info.get("model_id"),
        "model_name": info.get("model_name"),
        "model_version": info.get("model_version"),
        "model_source": info.get("model_source"),
        "units_verified": info.get("units_verified", False),
        "yield_unit_label": info.get("yield_unit_label", "yield units (unverified)"),
        "metadata_loaded": metadata_loaded,
        "vision_api_configured": _is_vision_api_configured(),
        "version": APP_VERSION,
    }), status_code


@app.route("/health")
def health():
    """Lightweight compatibility health endpoint (never triggers training)."""
    loaded = is_model_loaded()
    cats = get_supported_categories()
    metadata_loaded = load_precomputed_metadata() is not None
    return jsonify({
        "status": "healthy" if loaded else "degraded",
        "service": "kisanai-crop-solution",
        "version": APP_VERSION,
        "ml_model_loaded": loaded,
        "model_id": cats.get("model_id"),
        "model_version": cats.get("model_version"),
        "model_source": cats.get("model_source"),
        "units_verified": cats.get("units_verified", False),
        "yield_unit_label": cats.get("yield_unit_label", "yield units (unverified)"),
        "metadata_loaded": metadata_loaded,
        "vision_api_configured": _is_vision_api_configured(),
        "uptime_seconds": round(time.time() - APP_START_TIME, 1),
    }), 200


@app.route("/favicon.ico")
def favicon():
    return redirect(url_for("static", filename="favicon.svg"), code=301)


@app.route("/robots.txt")
def robots():
    body = (
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /static/uploads/\n"
        "Disallow: /static/audio/\n"
        "Disallow: /api/predict\n"
        "Disallow: /api/finance\n"
        "Disallow: /api/tts\n"
    )
    return Response(body, mimetype="text/plain")


@app.errorhandler(404)
def not_found(error):
    if request.path.startswith("/api/"):
        return jsonify({"success": False, "error": "API endpoint not found."}), 404
    return render_template(
        "error.html",
        code=404,
        title_en="Page Not Found",
        title_te="పేజీ కనుగొనబడలేదు",
        message_en="The page you requested does not exist or has been moved.",
        message_te="మీరు వెతుకుతున్న పేజీ అందుబాటులో లేదు.",
        app_version=APP_VERSION,
    ), 404


@app.errorhandler(405)
def method_not_allowed(error):
    if request.path.startswith("/api/"):
        return jsonify({"success": False, "error": "HTTP method not allowed for this endpoint."}), 405
    return render_template(
        "error.html",
        code=405,
        title_en="Please Submit the Analysis Form",
        title_te="దయచేసి ఫారమ్ ద్వారా విశ్లేషణ ప్రారంభించండి",
        message_en="Results are generated from a form submission. Return home to start a new crop analysis.",
        message_te="ఫలితాల పేజీని నేరుగా తెరవలేము. కొత్త విశ్లేషణ కోసం హోమ్ పేజీకి వెళ్లండి.",
        app_version=APP_VERSION,
    ), 405


@app.errorhandler(413)
def request_entity_too_large(error):
    msg = "Uploaded image exceeds the 5 MB limit. Please choose a smaller photo."
    if request.path.startswith("/api/"):
        return jsonify({"success": False, "error": msg}), 413
    return render_template("index.html", **_home_context(error=msg)), 413


@app.errorhandler(500)
def internal_error(error):
    logger.exception("Unhandled server error: %s", error)
    if request.path.startswith("/api/"):
        return jsonify({"success": False, "error": "Internal server error."}), 500
    return render_template(
        "error.html",
        code=500,
        title_en="Something Went Wrong",
        title_te="సాంకేతిక లోపం ఏర్పడింది",
        message_en="An unexpected error occurred on the server. Please try again in a moment.",
        message_te="సర్వర్‌లో ఊహించని లోపం జరిగింది. కొద్దిసేపటి తర్వాత మళ్ళీ ప్రయత్నించండి.",
        app_version=APP_VERSION,
    ), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
