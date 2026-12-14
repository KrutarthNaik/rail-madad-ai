"""Baseline complaint classification and urgency scoring.

The rule engine makes this starter project usable without downloading large models.
For image understanding, an optional CLIP adapter is exposed in ai_pipeline.py.
Replace/extend the keyword dictionaries with labelled railway complaint data before
using this in a real deployment.
"""
from dataclasses import dataclass
import re


CATEGORY_RULES = {
    "Cleanliness": {
        "keywords": ["dirty", "unclean", "garbage", "rubbish", "dust", "smell", "stinking", "toilet", "washroom", "bathroom", "hygiene", "mosquito", "cockroach", "rats", "cleaning", "overflowing waste", "ganda", "safai", "kachra", "badbu", "गंदा", "सफाई", "कचरा"],
        "subcategories": {"toilet": "Toilet hygiene", "washroom": "Toilet hygiene", "bathroom": "Toilet hygiene", "garbage": "Garbage disposal", "dust": "Coach cleanliness"},
        "department": "Housekeeping",
    },
    "Coach Maintenance": {
        "keywords": ["broken seat", "damaged seat", "seat broken", "berth broken", "window broken", "door broken", "damaged door", "coach damage", "cracked", "leakage", "leaking", "roof leak", "sleeper", "berth", "toota", "darwaza", "khidki", "टूटा"],
        "subcategories": {"seat": "Seat / berth damage", "door": "Door damage", "window": "Window damage", "leak": "Water leakage"},
        "department": "Coach Maintenance",
    },
    "Electrical": {
        "keywords": ["electric", "electrical", "ceiling fan", "fan", "light not working", "flickering", "bulb", "tube light", "fan not working", "fan is not working", "no power", "short circuit", "spark", "wire", "wiring", "socket", "charging point", "charging socket", "ac not working", "ac is not working", "ac not cooling", "ac is not cooling", "air conditioner", "smoke", "pankha", "bijli", "batti", "पंखा", "बिजली", "लाइट"],
        "subcategories": {"fan": "Fan issue", "pankha": "Fan issue", "पंखा": "Fan issue", "light": "Lighting issue", "ac": "Air conditioning", "smoke": "Possible electrical hazard", "wire": "Wiring issue"},
        "department": "Electrical",
    },
    "Water Supply": {
        "keywords": ["no water", "water supply", "water not", "water unavailable", "tap", "drinking water", "water cooler", "dry tap", "pani nahi", "paani nahi", "पानी नहीं", "नल"],
        "subcategories": {"drinking": "Drinking water", "tap": "Washroom water supply", "water": "Water availability"},
        "department": "Water / Sanitation",
    },
    "Staff Behaviour": {
        "keywords": ["rude", "misbehav", "abusive", "staff behaviour", "staff behavior", "attendant", "porter", "employee", "threatened", "harassed", "corruption", "bribe"],
        "subcategories": {"bribe": "Demand for money", "harass": "Harassment / misconduct", "rude": "Rude behaviour"},
        "department": "Concerned Staff Supervisor",
    },
    "Security": {
        "keywords": ["theft", "stolen", "suspicious", "unsafe", "fight", "violence", "harassment", "fire", "smoke", "emergency", "unattended bag", "threat", "security incident", "suspicious activity", "weapon", "chori", "chor", "maarpeet", "चोरी", "aag", "आग"],
        "subcategories": {"theft": "Theft / lost property", "chori": "Theft / lost property", "fire": "Fire / smoke emergency", "aag": "Fire / smoke emergency", "fight": "Violence / altercation"},
        "department": "Railway Security / RPF- GRP as applicable",
    },
    "Catering": {
        "keywords": ["food", "meal", "catering", "stale", "spoiled", "overcharged", "vendor", "pantry", "water bottle", "food quality", "khana kharab", "basi khana", "खाना खराब"],
        "subcategories": {"stale": "Food quality", "overcharged": "Overcharging", "pantry": "Pantry service"},
        "department": "Catering",
    },
    "Medical Assistance": {
        "keywords": ["medical", "injury", "injured", "bleeding", "sick", "ill", "doctor", "ambulance", "unconscious", "breathing", "chest pain", "tabiyat", "dawai", "behosh", "बेहोश", "चोट"],
        "subcategories": {"injur": "Injury", "doctor": "Medical assistance", "breathing": "Medical emergency", "behosh": "Medical emergency", "बेहोश": "Medical emergency"},
        "department": "Medical Assistance",
    },
}

CRITICAL_TERMS = [
    "fire",
    "smoke",
    "aag",
    "आग",
    "dhuan",
    "धुआं",
    "unconscious",
    "behosh",
    "बेहोश",
    "breathing difficulty",
    "not breathing",
    "cannot breathe",
    "can't breathe",
    "chest pain",
    "heart attack",
    "serious injury",
    "bleeding heavily",
    "heavy bleeding",
    "severe bleeding",
    "violence",
    "weapon",
    "assault",
    "bomb",
    "electrocution",
    "electric shock",
    "sparking wire",
    "sparks",
]
HIGH_TERMS = ["no water", "water not", "broken door", "door jammed", "electrical", "short circuit", "theft", "harassment", "injured", "medical", "overflowing toilet", "sewage"]
LOW_TERMS = ["suggestion", "feedback", "request", "information", "enquiry"]


@dataclass
class Classification:
    category: str
    subcategory: str
    severity: str
    priority_score: int
    department: str
    confidence: float
    summary: str
    matched_terms: list[str]


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").lower()).strip()


def classify_text(text: str, vision_labels: list[str] | None = None) -> Classification:
    clean = _normalise(text)
    visual_text = _normalise(" ".join(vision_labels or []))
    urgency_text = f"{clean} {visual_text}".strip()
    scores: dict[str, int] = {}
    matches: dict[str, list[str]] = {}
    for category, config in CATEGORY_RULES.items():
        found = [kw for kw in config["keywords"] if kw in clean]
        if found:
            scores[category] = sum(2 if " " in kw else 1 for kw in found)
            matches[category] = found

    # Optional visual labels are appended as weak evidence rather than blindly trusted.
    if vision_labels:
        for category, config in CATEGORY_RULES.items():
            found = [kw for kw in config["keywords"] if kw in visual_text]
            if found:
                scores[category] = scores.get(category, 0) + len(found)
                matches.setdefault(category, []).extend(found)

    if not scores:
        category, subcategory, department = "Other", "General complaint", "General Helpdesk"
        confidence = 0.35
        matched = []
    else:
        category = max(scores, key=scores.get)
        cfg = CATEGORY_RULES[category]
        department = cfg["department"]
        matched = sorted(set(matches[category]))
        subcategory = "General"
        for token, name in cfg["subcategories"].items():
            if token in clean:
                subcategory = name
                break
        total = sum(scores.values())
        confidence = min(0.95, 0.55 + (scores[category] / max(total, 1)) * 0.35)

    if any(term in urgency_text for term in CRITICAL_TERMS):
        severity, priority = "Critical", 100
    elif any(term in urgency_text for term in HIGH_TERMS):
        severity, priority = "High", 80
    elif category in ("Security", "Medical Assistance"):
        severity, priority = "High", 80
    elif any(term in clean for term in LOW_TERMS):
        severity, priority = "Low", 20
    else:
        severity, priority = "Medium", 50

    # Critical hazards must be escalated even when the category rules are uncertain.
    if severity == "Critical":
        if any(term in urgency_text for term in ["fire", "smoke", "aag", "आग", "dhuan", "धुआं", "sparking wire", "sparks", "electrocution", "electric shock"]):
            category = "Security"
            subcategory = "Fire / smoke or electrical safety emergency"
        elif any(term in urgency_text for term in ["unconscious", "behosh", "बेहोश", "breathing difficulty", "not breathing", "cannot breathe", "can't breathe", "chest pain", "heart attack", "serious injury", "bleeding heavily", "heavy bleeding", "severe bleeding"]):
            category = "Medical Assistance"
            subcategory = "Medical emergency"
        elif any(term in urgency_text for term in ["violence", "weapon", "assault", "bomb"]):
            category = "Security"
            subcategory = "Immediate security emergency"
        department = "Railway Emergency Control / Relevant Safety Team"

    summary = f"{subcategory} reported under {category}. Suggested department: {department}."
    if severity == "Critical":
        summary += " Immediate human escalation is recommended."
    return Classification(category, subcategory, severity, priority, department, round(confidence, 2), summary, matched)
