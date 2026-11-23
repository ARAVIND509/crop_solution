"""
Crop Disease Diagnosis & Treatment Service
Provides plant pathology analysis, chemical sprays, and organic remedies.
"""

import os
import base64
import json
import logging
import urllib.request

logger = logging.getLogger(__name__)

# Complete Disease, Chemical, and Organic Database
CROP_DISEASE_DB = {
    "rice": {
        "diseases": ["Rice Blast", "Bacterial Leaf Blight", "Brown Spot", "Sheath Blight", "False Smut", "Healthy"],
        "disease_info": {
            "Rice Blast": {
                "telugu": "వరి బ్లాస్ట్ (అగ్గి తెగులు)",
                "pesticide": "Tricyclazole 75 WP @ 0.6 g/L or Kasugamycin 3% SL @ 2 ml/L",
                "organic": "Pseudomonas fluorescens @ 10 g/L or Panchagavya 3% spray",
                "fertilizer": "Potassium Silicate + MOP (Avoid excess Nitrogen urea)",
                "tips": "Spray during early morning or evening; drain field standing water."
            },
            "Bacterial Leaf Blight": {
                "telugu": "బ్యాక్టీరియల్ ఆకు మాడు తెగులు",
                "pesticide": "Copper Oxychloride 50 WP @ 3 g/L + Streptocycline @ 0.1 g/L",
                "organic": "Cow dung filtrate spray (20%) or Neem oil 5 ml/L",
                "fertilizer": "Potassium Nitrate @ 2 g/L (apply MOP to strengthen leaf cuticle)",
                "tips": "Avoid clipping seedling tips; minimize field flooding."
            },
            "Brown Spot": {
                "telugu": "గోధుమ మచ్చ తెగులు",
                "pesticide": "Mancozeb 75 WP @ 2.5 g/L or Edifenphos 50 EC @ 1 ml/L",
                "organic": "Trichoderma viride 5 g/L foliar spray + Jeevamrutham",
                "fertilizer": "Zinc Sulfate 2 g/L + Potassium (address nutrient deficiency)",
                "tips": "Maintain proper soil fertility and balanced N-P-K."
            },
            "Sheath Blight": {
                "telugu": "వరి తొడుగు తెగులు",
                "pesticide": "Validamycin 3 SL @ 2 ml/L or Hexaconazole 5 EC @ 2 ml/L",
                "organic": "Neem cake soil application (150 kg/acre) + Bio-fungicide",
                "fertilizer": "Balanced NPK 15-15-15 (avoid dense planting)",
                "tips": "Keep bunds weed-free; ensure adequate spacing."
            },
            "False Smut": {
                "telugu": "అబద్ధపు నల్ల తెగులు",
                "pesticide": "Propiconazole 25 EC @ 1 ml/L at boot leaf stage",
                "organic": "Sour buttermilk spray (50 ml/L water)",
                "fertilizer": "NPK 10-10-10 (stop top-dressing urea at flowering)",
                "tips": "Spray strictly before flower opening; remove infected panicles."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది (వ్యాధి లేదు)",
                "pesticide": "No chemical spray needed",
                "organic": "Jeevamrutham spray every 15 days for vigor",
                "fertilizer": "Standard recommended NPK schedule + Micronutrient mix",
                "tips": "Continue regular pest scouting and water management."
            },
        }
    },
    "tomato": {
        "diseases": ["Late Blight", "Early Blight", "Leaf Mold", "Septoria Leaf Spot", "Yellow Leaf Curl Virus", "Healthy"],
        "disease_info": {
            "Late Blight": {
                "telugu": "లేట్ బ్లైట్ (మసక తెగులు)",
                "pesticide": "Metalaxyl + Mancozeb (Ridomil Gold) @ 2.5 g/L",
                "organic": "Bordeaux mixture (1%) or Copper soap spray",
                "fertilizer": "Calcium Nitrate 2 g/L + Potassium Phosphonate 3 ml/L",
                "tips": "Avoid overhead watering; remove and burn infected foliage."
            },
            "Early Blight": {
                "telugu": "ఎర్లీ బ్లైట్ (ముందస్తు ఆకు మాడు)",
                "pesticide": "Chlorothalonil 75 WP @ 2 g/L or Mancozeb @ 2.5 g/L",
                "organic": "Neem oil 5 ml/L + Baking soda (5 g/L) foliar spray",
                "fertilizer": "NPK 19-19-19 + Magnesium Sulfate 2 g/L",
                "tips": "Mulch the soil base to prevent fungal spores splashing from soil."
            },
            "Leaf Mold": {
                "telugu": "ఆకు బూజు తెగులు",
                "pesticide": "Copper Hydroxide 77 WP @ 2 g/L",
                "organic": "Sulfur 80 WDG @ 3 g/L or sour whey spray",
                "fertilizer": "Potassium Silicate 2 ml/L",
                "tips": "Increase ventilation and reduce greenhouse/field humidity."
            },
            "Septoria Leaf Spot": {
                "telugu": "సెప్టోరియా ఆకు మచ్చ",
                "pesticide": "Mancozeb 75 WP @ 2.5 g/L or Zineb 75 WP @ 2 g/L",
                "organic": "Trichoderma harzianum spray @ 5 g/L",
                "fertilizer": "Zinc Sulfate 0.5 g/L + Potassium Humate",
                "tips": "Practice crop rotation; do not plant solanaceous crops consecutively."
            },
            "Yellow Leaf Curl Virus": {
                "telugu": "ఆకు ముడత వైరస్ (జెమినీ వైరస్)",
                "pesticide": "Diafenthiuron 50 WP @ 1.2 g/L or Imidacloprid @ 0.5 ml/L (vector control)",
                "organic": "Yellow sticky traps (15 traps/acre) + 5% Neem seed kernel extract (NSKE)",
                "fertilizer": "NPK 19-19-19 + Micronutrient foliar spray",
                "tips": "Virus is transmitted by whiteflies; control whiteflies early."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది",
                "pesticide": "No chemical spray needed",
                "organic": "Panchagavya foliar nutrition",
                "fertilizer": "NPK 19-19-19 + Boron 0.2 g/L",
                "tips": "Stake plants properly to keep leaves off the wet soil."
            },
        }
    },
    "cotton": {
        "diseases": ["Bacterial Blight", "Alternaria Leaf Spot", "Fusarium Wilt", "Bollworm Damage", "Healthy"],
        "disease_info": {
            "Bacterial Blight": {
                "telugu": "బ్యాక్టీరియల్ తెగులు (నల్ల ఆకు తెగులు)",
                "pesticide": "Copper Oxychloride 50 WP @ 3 g/L + Streptocycline @ 0.1 g/L",
                "organic": "Neem oil 5 ml/L + Cow urine (5%) foliar spray",
                "fertilizer": "Potassium Nitrate 3 g/L + Zinc Sulfate",
                "tips": "Destroy crop residues after harvest; avoid excess urea."
            },
            "Alternaria Leaf Spot": {
                "telugu": "ఆల్టర్నేరియా ఆకు మచ్చ",
                "pesticide": "Propiconazole 25 EC @ 1 ml/L or Mancozeb @ 2.5 g/L",
                "organic": "Trichoderma viride 5 g/L spray",
                "fertilizer": "Balanced NPK + Boron 1 g/L",
                "tips": "Maintain field drainage during heavy rains."
            },
            "Fusarium Wilt": {
                "telugu": "ఫ్యుజేరియం వాడు తెగులు",
                "pesticide": "Carbendazim 50 WP @ 1 g/L soil drenching around stem base",
                "organic": "Trichoderma harzianum enriched farmyard manure (FYM)",
                "fertilizer": "Potassium Sulfate (MOP) to improve stem resistance",
                "tips": "Avoid continuous cotton cultivation; rotate with sorghum or pulses."
            },
            "Bollworm Damage": {
                "telugu": "కాయ తొలుచు పురుగు / గులాబీ రంగు బొల్వార్మ్",
                "pesticide": "Spinosad 45 SC @ 0.3 ml/L or Emamectin Benzoate 5 SG @ 0.4 g/L",
                "organic": "Pheromone traps (8/acre) + Beauveria bassiana @ 5 g/L",
                "fertilizer": "Calcium Nitrate + Potassium foliar spray",
                "tips": "Install light traps and monitor male moths regularly."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది",
                "pesticide": "No spray required",
                "organic": "Bio-fertilizer booster (Azospirillum)",
                "fertilizer": "NPK 20-10-20 + Magnesium Sulfate 5 kg/acre",
                "tips": "Keep fields weed-free to prevent pest harborage."
            },
        }
    },
    "chilli": {
        "diseases": ["Powdery Mildew", "Leaf Curl Virus", "Fruit Rot (Anthracnose)", "Bacterial Wilt", "Healthy"],
        "disease_info": {
            "Powdery Mildew": {
                "telugu": "బూడిద తెగులు",
                "pesticide": "Hexaconazole 5 EC @ 1 ml/L or Wettable Sulfur 80 WDG @ 3 g/L",
                "organic": "Sour buttermilk 50 ml/L or Neem oil 5 ml/L",
                "fertilizer": "Potassium Silicate + NPK 12-6-22",
                "tips": "Spray on both upper and lower leaf surfaces."
            },
            "Leaf Curl Virus": {
                "telugu": "మిరప ఆకు ముడత (జెమిని వైరస్)",
                "pesticide": "Fipronil 5 SC @ 2 ml/L or Diafenthiuron 50 WP @ 1.2 g/L",
                "organic": "Blue and yellow sticky traps + Agni Astra herbal spray",
                "fertilizer": "NPK 19-19-19 + Zinc + Boron micronutrients",
                "tips": "Thrips and mites cause curl; spray targeted acaricide or neem."
            },
            "Fruit Rot (Anthracnose)": {
                "telugu": "కాయ కుళ్ళు తెగులు (ఆంత్రాక్నోస్)",
                "pesticide": "Azoxystrobin 23 SC @ 1 ml/L or Difenoconazole 25 EC @ 0.5 ml/L",
                "organic": "Pseudomonas fluorescens 10 g/L spray",
                "fertilizer": "Calcium Nitrate 2 g/L + Potassium for fruit firmness",
                "tips": "Pick and destroy rotten chillies immediately; do not let dry on plant."
            },
            "Bacterial Wilt": {
                "telugu": "బ్యాక్టీరియల్ వాడు తెగులు",
                "pesticide": "Copper Hydroxide 53.8 DF @ 2 g/L stem drench",
                "organic": "Trichoderma + Pseudomonas soil drenching",
                "fertilizer": "Potassium Nitrate + Gypsum soil application",
                "tips": "Uproot wilted plants and lime the infected soil spot."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది",
                "pesticide": "No spray required",
                "organic": "Panchagavya 3% monthly spray",
                "fertilizer": "NPK 19-19-19 + Micronutrient cocktail",
                "tips": "Ensure raised nursery beds and drip irrigation."
            },
        }
    },
    "maize": {
        "diseases": ["Common Rust", "Northern Leaf Blight", "Gray Leaf Spot", "Fall Armyworm Damage", "Healthy"],
        "disease_info": {
            "Common Rust": {
                "telugu": "సాధారణ తుప్పు తెగులు",
                "pesticide": "Tebuconazole 25.9 EC @ 1 ml/L or Mancozeb @ 2.5 g/L",
                "organic": "Sulfur 80 WG @ 3 g/L foliar spray",
                "fertilizer": "NPK 20-10-10 + Sulfur 10 kg/acre",
                "tips": "Apply when pustules first appear on lower canopy."
            },
            "Northern Leaf Blight": {
                "telugu": "ఉత్తర ఆకు మాడు తెగులు",
                "pesticide": "Propiconazole 25 EC @ 1 ml/L or Azoxystrobin @ 1 ml/L",
                "organic": "Trichoderma viride 5 g/L foliar application",
                "fertilizer": "NPK 15-15-15 + Silicon nutrient spray",
                "tips": "Practice early planting and balanced potash application."
            },
            "Gray Leaf Spot": {
                "telugu": "బూడిద రంగు చార మచ్చ",
                "pesticide": "Pyraclostrobin 20 WG @ 1 g/L",
                "organic": "Bio-formulation spray of Bacillus subtilis",
                "fertilizer": "Potassium Sulfate + Zinc EDTA",
                "tips": "Plow under crop debris after harvest."
            },
            "Fall Armyworm Damage": {
                "telugu": "కత్తెర పురుగు దాడి",
                "pesticide": "Chlorantraniliprole 18.5 SC @ 0.4 ml/L into plant whorl",
                "organic": "Metarhizium anisopliae @ 5 g/L or sand + ash whorl placement",
                "fertilizer": "Urea foliar 1% to stimulate compensatory leaf growth",
                "tips": "Spray directed directly into the central whorl in late afternoon."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది",
                "pesticide": "No spray needed",
                "organic": "Vermicompost top-dressing",
                "fertilizer": "NPK 20-10-10 split dose at knee-high and tasseling stages",
                "tips": "Maintain moisture during tasseling and grain filling."
            },
        }
    },
    "groundnut": {
        "diseases": ["Tikka Disease (Leaf Spot)", "Rust", "Stem Rot (Collar Rot)", "Healthy"],
        "disease_info": {
            "Tikka Disease (Leaf Spot)": {
                "telugu": "టిక్కా ఆకు మచ్చ తెగులు",
                "pesticide": "Mancozeb 75 WP @ 2.5 g/L or Carbendazim @ 1 g/L",
                "organic": "Neem seed kernel extract (NSKE 5%) spray",
                "fertilizer": "Gypsum 200 kg/acre at 45 days + NPK 10-26-26",
                "tips": "Apply gypsum during peg formation; ensures bold pod development."
            },
            "Rust": {
                "telugu": "వేరుశెనగ తుప్పు తెగులు",
                "pesticide": "Chlorothalonil 75 WP @ 2 g/L or Hexaconazole @ 1 ml/L",
                "organic": "Sour buttermilk 50 ml/L or Sulfur bio-spray",
                "fertilizer": "Potassium Sulfate + balanced micronutrients",
                "tips": "Spray at 35-40 days after sowing if rust patches appear."
            },
            "Stem Rot (Collar Rot)": {
                "telugu": "కాండం కుళ్ళు తెగులు",
                "pesticide": "Carbendazim + Mancozeb (Saaf) @ 2 g/L collar drench",
                "organic": "Trichoderma harzianum 2 kg mixed in 100 kg FYM per acre",
                "fertilizer": "Calcium and Sulfur through Gypsum application",
                "tips": "Treat seeds with Trichoderma before sowing."
            },
            "Healthy": {
                "telugu": "ఆరోగ్యంగా ఉంది",
                "pesticide": "No spray needed",
                "organic": "Rhizobium seed treatment + Jeevamrutham",
                "fertilizer": "NPK 10-26-26 + Gypsum 200 kg/acre",
                "tips": "Keep soil moist but well-drained during pod development."
            },
        }
    },
}

# Crop name normalizer
CROP_ALIASES = {
    "paddy": "rice", "vari": "rice",
    "tamata": "tomato", "tamatar": "tomato",
    "patti": "cotton", "kapas": "cotton",
    "mirchi": "chilli", "chillies": "chilli", "chili": "chilli",
    "mokkajonna": "maize", "corn": "maize",
    "verusenaga": "groundnut", "peanut": "groundnut", "peanuts": "groundnut",
}


def normalize_crop_name(crop: str) -> str:
    c = str(crop).lower().strip()
    return CROP_ALIASES.get(c, c)


def get_treatment_plan(crop_type: str, disease_name: str) -> dict:
    """
    Returns full chemical, organic, and fertilizer advisory for a disease.
    """
    crop_key = normalize_crop_name(crop_type)
    crop_data = CROP_DISEASE_DB.get(crop_key, CROP_DISEASE_DB["rice"])
    disease_info = crop_data["disease_info"]

    # Match exact
    if disease_name in disease_info:
        data = disease_info[disease_name]
        return {
            "disease": disease_name,
            "telugu_name": data["telugu"],
            "pesticide": data["pesticide"],
            "organic": data["organic"],
            "fertilizer": data["fertilizer"],
            "tips": data["tips"],
        }

    # Match substring/fuzzy
    d_lower = disease_name.lower()
    for name, data in disease_info.items():
        if d_lower in name.lower() or name.lower() in d_lower:
            return {
                "disease": name,
                "telugu_name": data["telugu"],
                "pesticide": data["pesticide"],
                "organic": data["organic"],
                "fertilizer": data["fertilizer"],
                "tips": data["tips"],
            }

    # Default healthy fallback
    healthy_data = disease_info.get("Healthy", {
        "telugu": "ఆరోగ్యంగా ఉంది",
        "pesticide": "No spray needed",
        "organic": "Panchagavya nutrition",
        "fertilizer": "NPK 19-19-19 balanced maintenance",
        "tips": "Continue regular pest scouting."
    })
    return {
        "disease": "Healthy",
        "telugu_name": healthy_data["telugu"],
        "pesticide": healthy_data["pesticide"],
        "organic": healthy_data["organic"],
        "fertilizer": healthy_data["fertilizer"],
        "tips": healthy_data["tips"],
    }


def diagnose_by_symptoms(crop_type: str, symptoms: list) -> str:
    """
    Diagnoses likely disease based on farmer-selected visual symptoms.
    """
    crop_key = normalize_crop_name(crop_type)
    sym_text = " ".join([s.lower() for s in symptoms])

    if "curl" in sym_text or "wrinkle" in sym_text:
        return "Leaf Curl Virus" if crop_key in ["chilli", "tomato"] else "Yellow Leaf Curl Virus"
    if "white" in sym_text or "powder" in sym_text or "dust" in sym_text:
        return "Powdery Mildew"
    if "rust" in sym_text or "orange" in sym_text or "red spot" in sym_text:
        return "Common Rust" if crop_key == "maize" else "Rust"
    if "wilt" in sym_text or "droop" in sym_text or "drying" in sym_text:
        return "Bacterial Wilt" if crop_key in ["chilli", "tomato"] else "Fusarium Wilt"
    if "rot" in sym_text or "black" in sym_text or "collar" in sym_text:
        return "Fruit Rot (Anthracnose)" if crop_key == "chilli" else "Stem Rot (Collar Rot)"
    if "spot" in sym_text or "brown" in sym_text or "blight" in sym_text:
        if crop_key == "rice":
            return "Rice Blast"
        if crop_key == "groundnut":
            return "Tikka Disease (Leaf Spot)"
        return "Early Blight"
    if "caterpillar" in sym_text or "hole" in sym_text or "worm" in sym_text:
        return "Bollworm Damage" if crop_key == "cotton" else "Fall Armyworm Damage"

    return "Healthy"


def _call_claude_vision(image_path: str, crop_type: str) -> dict:
    """
    Calls Claude 3.5 Sonnet / Vision API if ANTHROPIC_API_KEY is available.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return None

    crop_key = normalize_crop_name(crop_type)
    crop_info = CROP_DISEASE_DB.get(crop_key, {})
    diseases = ", ".join(crop_info.get("diseases", ["Healthy", "Leaf Spot", "Blight", "Rust"]))

    try:
        ext = os.path.splitext(image_path)[1].lower()
        mime_type = "image/jpeg" if ext in [".jpg", ".jpeg"] else "image/png"
        with open(image_path, "rb") as f:
            b64_data = base64.b64encode(f.read()).decode("utf-8")

        prompt = (
            f"You are an agricultural plant pathologist analyzing a {crop_type} crop leaf.\n"
            f"Select the exact diagnosis from: {diseases}\n"
            "Return valid JSON only:\n"
            '{"disease":"<exact_name>","confidence":<0.0_to_1.0>,"severity":"<Mild|Moderate|Severe>","symptoms":"<brief_description>"}'
        )

        payload = json.dumps({
            "model": "claude-3-5-sonnet-20241022",
            "max_tokens": 300,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": b64_data}},
                    {"type": "text", "text": prompt}
                ]
            }]
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01"
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data.get("content", [{}])[0].get("text", "")
            content = content.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(content)
            return parsed
    except Exception as e:
        logger.warning("Claude Vision failed: %s", e)
        return None


def detect_disease(image_path: str = None, crop_type: str = "rice", symptoms: list = None) -> dict:
    """
    Main disease diagnosis pipeline.
    Combines Vision API, symptom evaluation, and verified treatment databases.
    """
    crop_clean = normalize_crop_name(crop_type)
    detected_disease = "Healthy"
    confidence = 0.85
    severity = "Mild"
    symptoms_observed = "Regular green leaf tissue without significant necrotic lesions."

    # Step 1: Check Claude Vision if image provided
    if image_path and os.path.exists(image_path):
        vision_result = _call_claude_vision(image_path, crop_clean)
        if vision_result:
            detected_disease = vision_result.get("disease", "Healthy")
            confidence = float(vision_result.get("confidence", 0.85))
            severity = vision_result.get("severity", "Moderate")
            symptoms_observed = vision_result.get("symptoms", "Visual signs detected by AI Vision.")

    # Step 2: If no image or vision failed, check symptoms if selected
    if (detected_disease == "Healthy" or not image_path) and symptoms and len(symptoms) > 0:
        detected_disease = diagnose_by_symptoms(crop_clean, symptoms)
        confidence = 0.80
        severity = "Moderate"
        symptoms_observed = f"Farmer indicated symptoms: {', '.join(symptoms)}."

    # Step 3: Fetch verified chemical and organic prescription
    plan = get_treatment_plan(crop_clean, detected_disease)

    return {
        "disease": plan["disease"],
        "disease_telugu": plan["telugu_name"],
        "confidence": round(confidence * 100, 1),
        "severity": severity,
        "symptoms": symptoms_observed,
        "pesticide": plan["pesticide"],
        "organic": plan["organic"],
        "fertilizer": plan["fertilizer"],
        "tips": plan["tips"],
    }
