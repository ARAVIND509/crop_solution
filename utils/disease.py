"""
Crop Disease Screening & Curated Extension Reference Service

Scientific integrity guarantees:
1. No fabricated or hardcoded confidence percentages (confidence is ALWAYS None because
   no calibrated local classifier is bundled and LLM self-reported probabilities are uncalibrated).
2. Missing image AND missing symptoms -> 'no_assessment' / 'Not Assessed' with NO fake
   'Healthy' diagnosis and NO automatic pesticide prescription.
3. Image uploaded without ANTHROPIC_API_KEY -> 'vision_unavailable' with honest status
   and NO guessed disease/pesticide unless symptoms were explicitly reported.
4. Symptom selection -> 'symptom_rule_match' explicitly labeled as a possible condition
   from rule-based screening (not a lab diagnosis), with curated extension reference guidance.
"""

import base64
import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# Curated Reference Database (general extension guidance — NOT a lab diagnosis)
CROP_DISEASE_DB: Dict[str, Dict[str, Any]] = {
    "rice": {
        "diseases": ["Rice Blast", "Bacterial Leaf Blight", "Brown Spot", "Sheath Blight", "False Smut"],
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
        },
    },
    "tomato": {
        "diseases": ["Late Blight", "Early Blight", "Leaf Mold", "Septoria Leaf Spot", "Yellow Leaf Curl Virus"],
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
        },
    },
    "cotton": {
        "diseases": ["Bacterial Blight", "Alternaria Leaf Spot", "Fusarium Wilt", "Bollworm Damage"],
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
        },
    },
    "chilli": {
        "diseases": ["Powdery Mildew", "Leaf Curl Virus", "Fruit Rot (Anthracnose)", "Bacterial Wilt"],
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
        },
    },
    "maize": {
        "diseases": ["Common Rust", "Northern Leaf Blight", "Gray Leaf Spot", "Fall Armyworm Damage"],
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
        },
    },
    "groundnut": {
        "diseases": ["Tikka Disease (Leaf Spot)", "Rust", "Stem Rot (Collar Rot)"],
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
        },
    },
}

SCREENING_CROPS = sorted(CROP_DISEASE_DB.keys())

# Crop name normalizer (for disease reference DB only — NOT for ML yield encoding)
CROP_ALIASES = {
    "paddy": "rice",
    "vari": "rice",
    "tamata": "tomato",
    "tamatar": "tomato",
    "patti": "cotton",
    "kapas": "cotton",
    "mirchi": "chilli",
    "chillies": "chilli",
    "chili": "chilli",
    "mokkajonna": "maize",
    "corn": "maize",
    "verusenaga": "groundnut",
    "peanut": "groundnut",
    "peanuts": "groundnut",
}

_PREVENTIVE_HYGIENE_NOTE = (
    "General preventive hygiene only: scout fields regularly, remove heavily infected plant debris, "
    "avoid prolonged leaf wetness/overcrowding, and consult a local agronomist or Krishi Vigyan Kendra "
    "(KVK) before applying any chemical treatment."
)

_EXTENSION_DISCLAIMER = (
    "Reference guidance only — not a laboratory diagnosis. Verify identification, label rates, "
    "and local regulations with an agricultural extension officer or KVK before spraying."
)


def normalize_crop_name(crop: str) -> str:
    c = str(crop).lower().strip()
    return CROP_ALIASES.get(c, c)


def get_screening_crops() -> List[str]:
    """Returns crops that have curated disease reference sheets."""
    return list(SCREENING_CROPS)


def get_treatment_plan(crop_type: str, disease_name: Optional[str]) -> Dict[str, Any]:
    """
    Returns curated reference options for a matched crop & condition.
    NEVER falls back to rice or assumes 'Healthy' when unmatched.
    """
    crop_key = normalize_crop_name(crop_type)
    if not disease_name or crop_key not in CROP_DISEASE_DB:
        return {
            "available": False,
            "disease": disease_name or "Not Assessed",
            "telugu_name": "నిర్ధారణ అందుబాటులో లేదు",
            "pesticide": None,
            "organic": None,
            "fertilizer": None,
            "tips": (
                f"No curated treatment sheet is available for '{crop_key}' / '{disease_name}'. "
                "Please consult a local agronomist or KVK for verified guidance."
            ),
        }

    disease_info = CROP_DISEASE_DB[crop_key]["disease_info"]

    if disease_name in disease_info:
        data = disease_info[disease_name]
        return {
            "available": True,
            "disease": disease_name,
            "telugu_name": data["telugu"],
            "pesticide": data["pesticide"],
            "organic": data["organic"],
            "fertilizer": data["fertilizer"],
            "tips": data["tips"],
        }

    d_lower = disease_name.lower()
    for name, data in disease_info.items():
        if d_lower in name.lower() or name.lower() in d_lower:
            return {
                "available": True,
                "disease": name,
                "telugu_name": data["telugu"],
                "pesticide": data["pesticide"],
                "organic": data["organic"],
                "fertilizer": data["fertilizer"],
                "tips": data["tips"],
            }

    return {
        "available": False,
        "disease": disease_name,
        "telugu_name": "స్థానిక వ్యవసాయ అధికారిని సంప్రదించండి",
        "pesticide": None,
        "organic": None,
        "fertilizer": None,
        "tips": (
            f"No curated extension entry matched '{disease_name}' for {crop_key.title()}. "
            "Consult a local agronomist or KVK before applying any pesticide."
        ),
    }


def diagnose_by_symptoms(crop_type: str, symptoms: List[str]) -> Optional[str]:
    """
    Matches farmer-reported symptoms against simple heuristic keywords.
    Returns None when no rule matches (never assumes 'Healthy' from absence of match).
    """
    crop_key = normalize_crop_name(crop_type)
    sym_text = " ".join(str(s).lower() for s in symptoms if str(s).strip())
    if not sym_text:
        return None

    if "curl" in sym_text or "wrinkle" in sym_text:
        if crop_key == "chilli":
            return "Leaf Curl Virus"
        if crop_key == "tomato":
            return "Yellow Leaf Curl Virus"
        return "Leaf Curl Symptoms"
    if "white" in sym_text or "powder" in sym_text or "dust" in sym_text:
        return "Powdery Mildew"
    if "rust" in sym_text or "orange" in sym_text or "red spot" in sym_text:
        return "Common Rust" if crop_key == "maize" else "Rust"
    if "wilt" in sym_text or "droop" in sym_text or "drying" in sym_text:
        if crop_key in ("chilli", "tomato"):
            return "Bacterial Wilt"
        return "Fusarium Wilt"
    if "rot" in sym_text or "black" in sym_text or "collar" in sym_text:
        if crop_key == "chilli":
            return "Fruit Rot (Anthracnose)"
        return "Stem Rot (Collar Rot)"
    if "spot" in sym_text or "brown" in sym_text or "blight" in sym_text:
        if crop_key == "rice":
            return "Rice Blast"
        if crop_key == "groundnut":
            return "Tikka Disease (Leaf Spot)"
        if crop_key == "cotton":
            return "Alternaria Leaf Spot"
        if crop_key == "maize":
            return "Northern Leaf Blight"
        return "Early Blight"
    if "caterpillar" in sym_text or "hole" in sym_text or "worm" in sym_text:
        return "Bollworm Damage" if crop_key == "cotton" else "Fall Armyworm Damage"

    return None


def _call_claude_vision(image_path: str, crop_type: str) -> Optional[Dict[str, Any]]:
    """
    Calls Anthropic Vision API strictly when ANTHROPIC_API_KEY is configured.
    Does not request or return uncalibrated confidence percentages.
    """
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        return None

    crop_key = normalize_crop_name(crop_type)
    crop_info = CROP_DISEASE_DB.get(crop_key, {})
    candidate_list = crop_info.get("diseases", ["Leaf Spot", "Blight", "Rust", "Healthy", "Indeterminate"])
    diseases = ", ".join(candidate_list)

    try:
        ext = os.path.splitext(image_path)[1].lower()
        mime_map = {
            ".jpg": "image/jpeg",
            ".jpeg": "image/jpeg",
            ".png": "image/png",
            ".webp": "image/webp",
        }
        mime_type = mime_map.get(ext, "image/jpeg")
        with open(image_path, "rb") as f:
            b64_data = base64.b64encode(f.read()).decode("utf-8")

        prompt = (
            f"You are assisting with preliminary screening of a {crop_type} crop leaf image.\n"
            f"Choose the closest label from: {diseases} (or 'Indeterminate' if unclear).\n"
            "Do NOT output a confidence probability.\n"
            "Return valid JSON only:\n"
            '{"disease":"<label>","severity":"<Unknown|Mild|Moderate|Severe>","symptoms":"<brief visible description>"}'
        )

        payload = json.dumps({
            "model": "claude-3-5-sonnet-20241022",
            "max_tokens": 300,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "image", "source": {"type": "base64", "media_type": mime_type, "data": b64_data}},
                    {"type": "text", "text": prompt},
                ],
            }],
        }).encode("utf-8")

        req = urllib.request.Request(
            "https://api.anthropic.com/v1/messages",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            content = data.get("content", [{}])[0].get("text", "")
            content = content.replace("```json", "").replace("```", "").strip()
            parsed = json.loads(content)
            return parsed if isinstance(parsed, dict) else None
    except (TimeoutError, urllib.error.URLError) as exc:
        logger.warning("Vision API request timed out or failed network call: %s", exc)
        return None
    except Exception as exc:
        logger.warning("Vision API screening call failed: %s", exc)
        return None


def detect_disease(
    image_path: Optional[str] = None,
    crop_type: str = "rice",
    symptoms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """
    Honest, multi-stage screening pipeline with NO fabricated confidence scores
    and NO automatic pesticide prescription when no evidence is provided.
    """
    crop_clean = normalize_crop_name(crop_type)
    clean_symptoms = [str(s).strip() for s in (symptoms or []) if str(s).strip()]
    has_image = bool(image_path and os.path.exists(image_path))

    # Stage 1: Vision API screening when a validated image is supplied
    if has_image:
        vision_result = _call_claude_vision(image_path, crop_clean)
        if vision_result:
            raw_disease = str(vision_result.get("disease", "Indeterminate")).strip()
            severity = str(vision_result.get("severity", "Unknown")).strip() or "Unknown"
            observed = str(
                vision_result.get("symptoms", "Visual observations returned by AI-assisted screening.")
            ).strip()
            plan = get_treatment_plan(crop_clean, raw_disease)
            return {
                "status": "ai_assisted_screening",
                "source_type": "ai_assisted_screening",
                "analysis_mode": "ai_assisted_screening",
                "disease": plan["disease"] if plan["available"] else raw_disease,
                "disease_label": f"Possible {plan['disease'] if plan['available'] else raw_disease} (AI-assisted screening — not a lab diagnosis)",
                "disease_telugu": plan["telugu_name"],
                "confidence": None,
                "confidence_note": "Uncalibrated AI-assisted screening — no probability score is reported.",
                "severity": severity,
                "image_validated": True,
                "is_baseline": False,
                "is_lab_diagnosis": False,
                "symptoms": observed,
                "pesticide": plan["pesticide"],
                "organic": plan["organic"],
                "fertilizer": plan["fertilizer"],
                "tips": plan["tips"],
                "disclaimer": _EXTENSION_DISCLAIMER,
            }

    # Stage 2: Symptom rule-based screening (if farmer selected symptoms)
    if clean_symptoms:
        matched = diagnose_by_symptoms(crop_clean, clean_symptoms)
        if matched is None:
            return {
                "status": "symptom_rule_match",
                "source_type": "symptom_rule_match",
                "analysis_mode": "symptom_rule_match",
                "disease": "Inconclusive — Unmatched Symptoms",
                "disease_label": "Inconclusive (reported symptoms did not match a rule)",
                "disease_telugu": "స్పష్టమైన నిర్ధారణ లేదు",
                "confidence": None,
                "confidence_note": "Rule-based screening does not produce confidence percentages.",
                "severity": "Unknown",
                "image_validated": has_image,
                "is_baseline": False,
                "is_lab_diagnosis": False,
                "symptoms": f"Reported symptoms ({', '.join(clean_symptoms)}) did not match a curated rule.",
                "pesticide": None,
                "organic": None,
                "fertilizer": None,
                "tips": _PREVENTIVE_HYGIENE_NOTE,
                "disclaimer": _EXTENSION_DISCLAIMER,
            }

        plan = get_treatment_plan(crop_clean, matched)
        label_name = plan["disease"] if plan["available"] else matched
        return {
            "status": "symptom_rule_match",
            "source_type": "symptom_rule_match",
            "analysis_mode": "symptom_rule_match",
            "disease": label_name,
            "disease_label": f"Possible {label_name} (rule-based screening — not a lab diagnosis)",
            "disease_telugu": plan["telugu_name"],
            "confidence": None,
            "confidence_note": "Rule-based screening does not produce calibrated confidence percentages.",
            "severity": "Unknown",
            "image_validated": has_image,
            "is_baseline": False,
            "is_lab_diagnosis": False,
            "symptoms": (
                f"Matched from reported symptoms: {', '.join(clean_symptoms)}."
                + (
                    " (Image validated, but automated Vision API is not configured.)"
                    if has_image
                    else ""
                )
            ),
            "pesticide": plan["pesticide"],
            "organic": plan["organic"],
            "fertilizer": plan["fertilizer"],
            "tips": plan["tips"],
            "disclaimer": _EXTENSION_DISCLAIMER,
        }

    # Stage 3: Image validated, but automated vision provider unavailable (no symptoms supplied)
    if has_image:
        return {
            "status": "vision_unavailable",
            "source_type": "vision_unavailable",
            "analysis_mode": "vision_unavailable",
            "disease": "Not Assessed (Vision API Unavailable)",
            "disease_label": "Not Assessed — Automated Vision Provider Not Configured",
            "disease_telugu": "ఆటోమేటెడ్ చిత్ర విశ్లేషణ అందుబాటులో లేదు",
            "confidence": None,
            "confidence_note": "No automated image diagnosis was performed.",
            "severity": "Unknown",
            "image_validated": True,
            "is_baseline": True,
            "is_lab_diagnosis": False,
            "symptoms": (
                "Leaf image passed format/integrity validation, but ANTHROPIC_API_KEY is not configured "
                "on this server. No disease was guessed and no pesticide is prescribed. Select visible "
                "symptoms for rule-based screening or configure a vision provider."
            ),
            "pesticide": None,
            "organic": None,
            "fertilizer": None,
            "tips": _PREVENTIVE_HYGIENE_NOTE,
            "disclaimer": _EXTENSION_DISCLAIMER,
        }

    # Stage 4: Neither image nor symptoms provided — honest 'no_assessment'
    return {
        "status": "no_assessment",
        "source_type": "no_assessment",
        "analysis_mode": "no_assessment",
        "disease": "Not Assessed",
        "disease_label": "Not Assessed (No Photo or Symptoms Provided)",
        "disease_telugu": "పరిశీలన జరగలేదు (ఫోటో లేదా లక్షణాలు అందించలేదు)",
        "confidence": None,
        "confidence_note": "No diagnostic input was provided.",
        "severity": "Unknown",
        "image_validated": False,
        "is_baseline": True,
        "is_lab_diagnosis": False,
        "symptoms": (
            "No leaf photo or symptoms were provided, so no disease assessment was performed "
            "and no pesticide is prescribed."
        ),
        "pesticide": None,
        "organic": None,
        "fertilizer": None,
        "tips": _PREVENTIVE_HYGIENE_NOTE,
        "disclaimer": _EXTENSION_DISCLAIMER,
    }
