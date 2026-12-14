"""Context-aware hybrid chatbot state machine, journey extraction, live complaint tracking bridge."""
from __future__ import annotations

from datetime import date
import json
import logging
import re
from typing import Any, Callable
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import ChatbotConversation, Complaint, PassengerUser
from app.services.classifier import Classification, classify_text
from app.services.estimation import estimate_complaint_resolution
from app.services.journey import is_valid_pnr, mask_pnr
from app.services.sla import get_sla_policy

logger = logging.getLogger("rail_madad.chatbot")

DISCLAIMER = (
    "Rule-based hybrid railway assistance (not a generative LLM); "
    "provides preliminary guidance and does not replace railway staff or emergency channels."
)

_VALID_TRAIN_RE = re.compile(r"^(?:[1-9]\d{4}|0\d{4}|(?:TEST|DEMO)-\d{4,5})$", re.IGNORECASE)
_VALID_COACH_RE = re.compile(r"^(?:[ABCSDEGHM]\d{1,2}|HA\d|AB\d|EC\d?|DL\d?|CC|PC|GEN|GS|UR|SLR)$")

_COMPLAINT_ID_RE = re.compile(r"\b(RM-\d{8}-[A-Z0-9]{6,24}|RM-[A-Z0-9-]{4,32})\b", re.IGNORECASE)
_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PNR_LABELED_RE = re.compile(r"\bpnr(?:\s*(?:no\.?|number|#))?\s*(?:is|=|:)?\s*(\d{10})\b", re.IGNORECASE)
_SEAT_RE = re.compile(
    r"\b(?:seat|berth)(?:\s*(?:no\.?|number|#))?(?:\s+(?:is|was|changed\s+to|to|=|:))?\s*[:=]?\s*(\d{1,3}[A-Za-z]?)\b",
    re.IGNORECASE,
)
_COACH_LABELED_RE = re.compile(
    r"\b(?:coach|bogie|compartment)(?:\s*(?:no\.?|number|#))?(?:\s+(?:is|was|changed\s+to|to|=|:))?\s*[:=]?\s*([A-Za-z0-9-]{1,8})\b",
    re.IGNORECASE,
)
_COACH_BARE_RE = re.compile(
    r"\b([ABCSDEGHM]\d{1,2}|HA\d|AB\d|EC\d?|DL\d|CC|PC|GEN|SLR)\b",
    re.IGNORECASE,
)
_TRAIN_LABELED_RE = re.compile(
    r"\btrain(?:\s*(?:no\.?|number|#))?(?:\s+(?:is|was|changed\s+to|to|=|:))?\s*[:=]?\s*([A-Za-z0-9-]{2,15})\b",
    re.IGNORECASE,
)
_BARE_DIGITS_RE = re.compile(r"\b(\d{4,10})\b")

_STOPWORDS = {
    "a", "an", "and", "are", "actually", "changed", "coach", "bogie", "compartment",
    "correction", "date", "for", "from", "hello", "hey", "hi", "i", "in", "is", "it",
    "journey", "mein", "me", "mera", "my", "no", "number", "of", "on", "or", "please",
    "pls", "pnr", "rail", "sorry", "thanks", "thank", "that", "the", "this", "to",
    "train", "updated", "was", "with", "you", "seat", "berth", "wrong", "change", "update",
}
_GREETING_RE = re.compile(
    r"^(?:hi+|hello+|hey+|hii+|namaste|namaskar|नमस्ते|good\s+(?:morning|afternoon|evening)|greetings)[!.,\s]*$",
    re.IGNORECASE,
)
_GRATITUDE_RE = re.compile(
    r"^(?:thank\s*you(?:\s+(?:very|so)\s+much)?|thanks(?:\s+(?:a\s+lot|so\s+much))?|many\s+thanks|thx|ty|shukriya|dhanyavad|धन्यवाद|शुक्रिया|ok(?:ay)?\s+thanks?|great\s+thanks?)[!.,\s]*$",
    re.IGNORECASE,
)
_NEW_COMPLAINT_RE = re.compile(
    r"^(?:start\s+(?:a\s+)?new\s+complaint|new\s+complaint|start\s+over|reset|report\s+another\s+issue)[!.\s]*$",
    re.IGNORECASE,
)
_CANCEL_RE = re.compile(
    r"^(?:cancel(?:\s+(?:this\s+|the\s+|my\s+)?(?:draft|complaint))?|discard(?:\s+(?:this\s+|the\s+)?draft)?|abort|never\s*mind)[!.\s]*$",
    re.IGNORECASE,
)
_CONFIRM_RE = re.compile(
    r"^(?:yes(?:,?\s*(?:please\s+)?(?:confirm|submit|proceed))?|y|confirm|submit|proceed|ok|okay|go\s+ahead|submit\s+complaint|confirm\s*(?:and|&)?\s*submit)[!.\s]*$",
    re.IGNORECASE,
)
_EDIT_RE = re.compile(
    r"^(?:edit|change|modify|update\s+details|edit\s+details)[!.\s]*$",
    re.IGNORECASE,
)
_HELP_USAGE_RE = re.compile(
    r"(?:how\s+(?:do|can|should|to)\s+i\s+(?:register|file|submit|lodge|raise|report|track|use|upload)|"
    r"how\s+(?:does|do)\s+(?:this|the)\s+(?:app|portal|system|chatbot|assistant|rail\s+madad)\s+work|"
    r"can\s+i\s+(?:upload|attach)\s+(?:photo|image|audio|video|evidence)|"
    r"what\s+can\s+you\s+do|help\s+me\s+use|complaint\s+kaise|kaise\s+(?:complaint|register|shikayat)|"
    r"शिकायत\s+कैसे|^help[!?\s]*$)",
    re.IGNORECASE,
)
_STATUS_ENQUIRY_RE = re.compile(
    r"(?:(?:what\s+is\s+(?:the\s+)?|check\s+|show\s+|tell\s+(?:me\s+)?|my\s+)?complaint\s+status|"
    r"status\s+of\s+(?:my\s+|the\s+)?(?:complaint|it|that|rm-)|"
    r"where\s+is\s+my\s+complaint|"
    r"track\s+(?:my\s+)?complaint|"
    r"has\s+(?:my\s+)?complaint\s+been\s+resolved|"
    r"is\s+(?:my\s+)?complaint\s+resolved|"
    r"which\s+department\s+is\s+handling|"
    r"who\s+is\s+(?:handling|assigned|working\s+on)|"
    r"list\s+my\s+complaints|check\s+my\s+complaints|"
    r"mera\s+complaint|complaint\s+ka\s+status|kahan\s+pahuncha|"
    r"शिकायत\s+की\s+स्थिति)",
    re.IGNORECASE,
)
_ETA_ENQUIRY_RE = re.compile(
    r"(?:how\s+long\s+(?:will|does|would)\s+(?:it|this|my\s+complaint)\s+take|"
    r"how\s+much\s+time\s+(?:will|does)|"
    r"when\s+will\s+(?:it|this|my\s+complaint)\s+be\s+(?:resolved|fixed|closed)|"
    r"(?:estimated|expected)\s+(?:resolution\s+)?time|"
    r"resolution\s+time|sla\s+deadline|\beta\b|"
    r"kitna\s+time|kab\s+tak\s+(?:theek|resolve)|कितना\s+समय)",
    re.IGNORECASE,
)
_REOPEN_FEEDBACK_RE = re.compile(
    r"(?:can\s+i\s+reopen|how\s+(?:do|to|can)\s+i\s+(?:reopen|give\s+feedback|submit\s+feedback|rate)|"
    r"reopen\s+(?:my\s+|this\s+)?complaint|reject\s+(?:the\s+)?resolution|"
    r"(?:give|submit|leave)\s+feedback)",
    re.IGNORECASE,
)
_EXPLICIT_REGISTER_INTENT_RE = re.compile(
    r"^(?:i\s+(?:want|need)\s+to\s+(?:register|file|submit|report)\s+(?:a\s+)?(?:complaint|issue)|"
    r"report\s+an\s+issue|file\s+a\s+complaint|register\s+a\s+complaint)[!.\s]*$",
    re.IGNORECASE,
)
_OUT_OF_SCOPE_RE = re.compile(
    r"\b(?:weather|temperature|forecast|cricket|football|ipl|world\s+cup|match\s+score|"
    r"book\s+(?:a\s+)?(?:ticket|tatkal)|tatkal\s+booking|train\s+fare|ticket\s+price|"
    r"live\s+running\s+status|where\s+is\s+the\s+train|joke|poem|recipe|stock\s+price|"
    r"bitcoin|crypto|movie|song|capital\s+of|president\s+of|write\s+(?:python|java|code))\b",
    re.IGNORECASE,
)
_COACH_SKIP_TOKENS = {"is", "was", "no", "number", "not", "in", "my", "the", "and", "to", "for", "area", "mein"}
_TRAIN_SKIP_TOKENS = {"is", "was", "no", "number", "not", "the", "and", "coach", "to", "for", "name", "mein"}


def _is_valid_train(value: str | None) -> bool:
    clean = (value or "").strip()
    if not clean:
        return False
    return bool(_VALID_TRAIN_RE.fullmatch(clean)) and clean != "00000"


def _normalize_coach(raw: str | None) -> str | None:
    clean = re.sub(r"[\s-]+", "", (raw or "").strip().upper())
    if not clean:
        return None
    if _VALID_COACH_RE.fullmatch(clean):
        return clean
    return None


def _safe_classify(text: str) -> Classification:
    """Invoke classifier safely, falling back cleanly if an unexpected error occurs."""
    try:
        return classify_text(text)
    except Exception as exc:
        logger.warning("Chatbot fallback classification triggered due to classifier error: %s", type(exc).__name__)
        return Classification(
            category="Other",
            subcategory="General complaint",
            severity="Medium",
            priority_score=50,
            department="General Helpdesk",
            confidence=0.25,
            summary="Fallback triage applied because the classifier was unavailable.",
            matched_terms=[],
        )


def extract_journey_details(
    text: str,
    *,
    explicit_train: str | None = None,
    explicit_coach: str | None = None,
    explicit_seat: str | None = None,
    explicit_date: str | None = None,
    explicit_pnr: str | None = None,
) -> dict[str, Any]:
    """Extract and validate train, coach, seat, date, and PNR from natural language + optional form fields."""
    raw = text or ""
    extracted: dict[str, Any] = {}
    invalid: dict[str, str] = {}
    matched_spans: list[str] = []

    # 1. Journey date
    date_candidate = (explicit_date or "").strip()
    date_match = _DATE_RE.search(raw)
    if date_match:
        date_candidate = date_match.group(1)
        matched_spans.append(date_match.group(0))
    if date_candidate:
        try:
            extracted["journey_date"] = date.fromisoformat(date_candidate)
        except ValueError:
            invalid["journey_date"] = "Journey date must use YYYY-MM-DD."

    # 2. PNR (10 digits)
    pnr_candidate = (explicit_pnr or "").strip()
    pnr_match = _PNR_LABELED_RE.search(raw)
    if pnr_match:
        pnr_candidate = pnr_match.group(1)
        matched_spans.append(pnr_match.group(0))
    if pnr_candidate:
        if is_valid_pnr(pnr_candidate):
            extracted["pnr_masked"] = mask_pnr(pnr_candidate)
        else:
            invalid["pnr"] = "PNR must be exactly 10 digits."

    # 3. Seat / berth number
    seat_candidate = (explicit_seat or "").strip()
    seat_match = _SEAT_RE.search(raw)
    if seat_match:
        seat_candidate = seat_match.group(1).upper()
        matched_spans.append(seat_match.group(0))
    if seat_candidate:
        extracted["seat_number"] = seat_candidate

    # 4. Coach number (explicit label or standalone railway coach pattern)
    coach_candidate = (explicit_coach or "").strip()
    labeled_coach = _COACH_LABELED_RE.search(raw)
    if labeled_coach:
        token = labeled_coach.group(1).strip()
        if token.lower() not in _COACH_SKIP_TOKENS:
            matched_spans.append(labeled_coach.group(0))
            norm = _normalize_coach(token)
            if norm:
                coach_candidate = norm
            else:
                invalid["coach_number"] = (
                    f"Coach '{token}' was not recognised. Enter a valid coach code such as B2, S4, A1, C1, or GEN."
                )
    if not coach_candidate and "coach_number" not in invalid:
        scrubbed = _DATE_RE.sub(" ", raw)
        scrubbed = _SEAT_RE.sub(" ", scrubbed)
        scrubbed = _COMPLAINT_ID_RE.sub(" ", scrubbed)
        bare_coach = _COACH_BARE_RE.search(scrubbed)
        if bare_coach:
            norm = _normalize_coach(bare_coach.group(1))
            if norm:
                coach_candidate = norm
                matched_spans.append(bare_coach.group(0))
    elif coach_candidate:
        norm = _normalize_coach(coach_candidate)
        if norm:
            coach_candidate = norm
        else:
            invalid["coach_number"] = (
                f"Coach '{coach_candidate}' was not recognised. Enter a valid coach code such as B2, S4, A1, C1, or GEN."
            )
            coach_candidate = ""

    if coach_candidate:
        extracted["coach_number"] = coach_candidate

    # 5. Train number (valid 5-digit railway train number or TEST/DEMO ID)
    train_candidate = (explicit_train or "").strip()
    labeled_train = _TRAIN_LABELED_RE.search(raw)
    if labeled_train:
        token = labeled_train.group(1).strip()
        if token.lower() not in _TRAIN_SKIP_TOKENS:
            matched_spans.append(labeled_train.group(0))
            train_candidate = token
    if not train_candidate:
        scrubbed = _DATE_RE.sub(" ", raw)
        scrubbed = _SEAT_RE.sub(" ", scrubbed)
        scrubbed = _PNR_LABELED_RE.sub(" ", scrubbed)
        scrubbed = _COACH_LABELED_RE.sub(" ", scrubbed)
        scrubbed = _COMPLAINT_ID_RE.sub(" ", scrubbed)
        for num_match in _BARE_DIGITS_RE.finditer(scrubbed):
            num = num_match.group(1)
            if len(num) == 10:
                continue
            train_candidate = num
            matched_spans.append(num)
            break

    if train_candidate:
        if _is_valid_train(train_candidate):
            extracted["train_number"] = train_candidate.upper()
        else:
            invalid["train_number"] = (
                f"Train number '{train_candidate}' is invalid. Please enter a valid 5-digit train number (for example, 12951)."
            )

    return {
        "extracted": extracted,
        "invalid": invalid,
        "matched_spans": matched_spans,
    }


def _strip_journey_prose(text: str, matched_spans: list[str]) -> str:
    remaining = text or ""
    for span in sorted(matched_spans, key=len, reverse=True):
        remaining = re.sub(re.escape(span), " ", remaining, flags=re.IGNORECASE)
    tokens = re.findall(r"[A-Za-z0-9]+", remaining.lower())
    meaningful = [t for t in tokens if t not in _STOPWORDS]
    return " ".join(meaningful).strip()


def _load_json_dict(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        val = json.loads(raw)
        return val if isinstance(val, dict) else {}
    except json.JSONDecodeError:
        return {}


def _load_recent_messages(raw: str | None) -> list[dict[str, str]]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except json.JSONDecodeError:
        return []


def _append_recent_turn(
    conv: ChatbotConversation,
    *,
    intent: str,
    user_text: str,
    reply: str,
) -> None:
    history = _load_recent_messages(getattr(conv, "recent_messages_json", "[]"))
    if user_text:
        history.append({"role": "user", "intent": intent, "text": user_text[:200]})
    if reply:
        history.append({"role": "assistant", "intent": intent, "text": reply[:240]})
    conv.recent_messages_json = json.dumps(history[-6:], ensure_ascii=False)
    conv.current_intent = intent


def _missing_fields_for(conv: ChatbotConversation) -> list[str]:
    missing: list[str] = []
    if not (conv.original_description or "").strip():
        missing.append("complaint description")
    if not (conv.train_number or "").strip():
        missing.append("train number")
    if not (conv.coach_number or "").strip():
        missing.append("coach number")
    return missing


def _build_summary_card(conv: ChatbotConversation) -> dict[str, Any] | None:
    if not (conv.original_description or "").strip():
        return None
    return {
        "description": conv.original_description,
        "category": conv.category,
        "subcategory": conv.subcategory,
        "severity": conv.severity,
        "department": conv.department,
        "train_number": conv.train_number,
        "coach_number": conv.coach_number,
        "seat_number": conv.seat_number,
        "journey_date": conv.journey_date.isoformat() if conv.journey_date else None,
        "pnr_masked": conv.pnr_masked,
        "submission_status": conv.submission_status,
        "complaint_id": conv.submitted_complaint_id,
    }


def _build_quick_replies(
    conv: ChatbotConversation,
    invalid_fields: dict[str, str],
    *,
    custom_replies: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    if custom_replies is not None:
        return custom_replies
    if conv.stage == "submitted":
        return [
            {"label": "Check status", "message": f"What is the status of {conv.submitted_complaint_id or 'my complaint'}?"},
            {"label": "Estimated time", "message": "How long will it take?"},
            {"label": "Start new complaint", "action": "new_complaint"},
        ]
    if conv.stage == "await_confirmation":
        return [
            {"label": "Confirm & Submit", "action": "confirm"},
            {"label": "Edit details", "action": "edit"},
            {"label": "Cancel draft", "action": "cancel"},
            {"label": "Start new complaint", "action": "new_complaint"},
        ]
    replies: list[dict[str, str]] = []
    if not (conv.original_description or "").strip():
        replies.extend([
            {"label": "Fan not working", "message": "The fan is not working"},
            {"label": "No water in washroom", "message": "No water in washroom tap"},
            {"label": "Check my complaint status", "message": "What is the status of my complaint?"},
            {"label": "How do I register?", "message": "How do I register a complaint?"},
        ])
    elif not (conv.train_number or "").strip() and not (conv.coach_number or "").strip():
        replies.append({"label": "Sample: Train 12951, Coach B2", "message": "Train 12951 coach B2"})
    elif invalid_fields.get("train_number") or not (conv.train_number or "").strip():
        replies.append({"label": "Use sample train 12951", "message": "Train number is 12951"})
    elif invalid_fields.get("coach_number") or not (conv.coach_number or "").strip():
        replies.append({"label": "Use sample coach B2", "message": "Coach B2"})
    if (conv.original_description or "").strip():
        replies.append({"label": "Cancel draft", "action": "cancel"})
        replies.append({"label": "Start new complaint", "action": "new_complaint"})
    return replies


def _format_bot_reply(
    conv: ChatbotConversation,
    *,
    newly_captured: list[str],
    invalid_fields: dict[str, str],
    just_submitted: bool = False,
    already_submitted: bool = False,
    edit_requested: bool = False,
) -> str:
    is_emergency = conv.severity == "Critical"
    prefix = ""
    if is_emergency:
        prefix = (
            "EMERGENCY: Contact on-board railway staff (TTE/RPF) or call Railway Helpline 139 / Emergency 112 immediately — "
            "do not wait for app processing. Chat cannot dispatch emergency responders automatically. "
        )

    if just_submitted and conv.submitted_complaint_id:
        return (
            prefix
            + f"Your complaint has been registered under {conv.category} ({conv.department}) with tracking ID {conv.submitted_complaint_id}. "
            + "You can open its tracking timeline directly from the button below."
        )
    if already_submitted and conv.submitted_complaint_id:
        return (
            f"This complaint was already submitted with tracking ID {conv.submitted_complaint_id}. "
            "Use Track complaint below or click Start new complaint to file another issue."
        )

    parts: list[str] = []
    if invalid_fields:
        parts.extend(invalid_fields.values())

    ack = ""
    if newly_captured and not edit_requested:
        ack = f"Noted {', '.join(newly_captured)}. "

    missing = _missing_fields_for(conv)
    if missing:
        if "complaint description" in missing and len(missing) == 3:
            body = "Please describe the issue you are experiencing so I can prepare your complaint."
        elif "complaint description" in missing:
            body = f"{ack}Please describe the issue you are facing so I can classify and prepare your complaint."
        else:
            missing_journey = [m for m in missing if m != "complaint description"]
            if invalid_fields:
                if "train number" in missing_journey and "coach number" in missing_journey:
                    body = f"{ack}Please also share a valid 5-digit train number and coach number."
                elif "train number" in missing_journey and not invalid_fields.get("train_number"):
                    body = f"{ack}Please provide your 5-digit train number."
                elif "coach number" in missing_journey and not invalid_fields.get("coach_number"):
                    body = f"{ack}Please provide your coach number (for example, B2 or S4)."
                else:
                    body = ack.strip()
            else:
                body = f"{ack}Please provide your {' and '.join(missing_journey)}."
    elif edit_requested:
        body = (
            "You can reply with updated details (for example, a corrected coach, train number, seat, or extra issue notes), "
            "or press Confirm & Submit below when ready."
        )
    else:
        journey_desc = f"Train {conv.train_number}, Coach {conv.coach_number}"
        if conv.seat_number:
            journey_desc += f", Seat {conv.seat_number}"
        body = (
            f"{ack}Ready to submit under {conv.category} ({conv.department}) for {journey_desc}. "
            "Review the summary below and confirm to register your complaint."
        )

    parts.append(body)
    return prefix + " ".join(p for p in parts if p).strip()


def _create_fresh_conversation(db: Session, passenger: PassengerUser) -> ChatbotConversation:
    conv = ChatbotConversation(
        conversation_id=f"CHAT-{uuid4().hex[:16].upper()}",
        passenger_user_id=passenger.id,
        stage="collect_description",
        submission_status="draft",
        current_intent="greeting",
        recent_messages_json="[]",
    )
    db.add(conv)
    db.flush()
    return conv


def _find_referenced_complaint_id(text: str) -> str | None:
    match = _COMPLAINT_ID_RE.search(text or "")
    return match.group(1).upper() if match else None


def _resolve_passenger_complaint_target(
    db: Session,
    passenger: PassengerUser,
    conv: ChatbotConversation,
    *,
    explicit_cid: str | None = None,
    prefer_active: bool = False,
) -> tuple[str, Complaint | None, list[Complaint]]:
    """Resolve passenger-owned complaint strictly; never leak another passenger's complaint."""
    if explicit_cid:
        owned = (
            db.query(Complaint)
            .filter(
                Complaint.complaint_id == explicit_cid,
                Complaint.passenger_user_id == passenger.id,
            )
            .first()
        )
        if owned is None:
            return "not_found_or_unauthorized", None, []
        return "single", owned, [owned]

    all_owned = (
        db.query(Complaint)
        .filter(Complaint.passenger_user_id == passenger.id)
        .order_by(Complaint.created_at.desc(), Complaint.id.desc())
        .all()
    )
    if not all_owned:
        return "none", None, []

    ref_id = conv.referenced_complaint_id or conv.submitted_complaint_id
    if ref_id:
        for item in all_owned:
            if item.complaint_id == ref_id:
                return "single", item, all_owned

    candidates = [c for c in all_owned if c.status not in ("Resolved", "Closed")] if prefer_active else all_owned
    if len(candidates) == 1:
        return "single", candidates[0], all_owned
    if len(all_owned) == 1:
        return "single", all_owned[0], all_owned
    return "ambiguous", None, (candidates[:4] if candidates else all_owned[:4])


def _handle_status_enquiry(
    db: Session,
    passenger: PassengerUser,
    conv: ChatbotConversation,
    clean_msg: str,
    explicit_cid: str | None,
) -> tuple[str, str | None, list[dict[str, str]]]:
    outcome, target, list_items = _resolve_passenger_complaint_target(
        db,
        passenger,
        conv,
        explicit_cid=explicit_cid,
        prefer_active=False,
    )
    if outcome == "not_found_or_unauthorized":
        return (
            f"I could not find complaint {explicit_cid} under your account. "
            "For privacy, only complaints registered with your signed-in account can be viewed here.",
            None,
            [{"label": "List my complaints", "message": "List my complaints"}, {"label": "Start new complaint", "action": "new_complaint"}],
        )
    if outcome == "none":
        draft_note = (
            " You currently have an unsent complaint draft in this chat — complete any missing details and confirm to submit it."
            if (conv.original_description or "").strip() and conv.submission_status != "submitted"
            else " Describe an issue whenever you want to register one."
        )
        return ("You have no submitted complaints under your account yet." + draft_note, None, _build_quick_replies(conv, {}))
    if outcome == "ambiguous":
        lines = [
            f"{c.complaint_id} ({c.category} · {c.status})"
            for c in list_items
        ]
        chips = [
            {"label": f"Check {c.complaint_id}", "message": f"What is the status of {c.complaint_id}?"}
            for c in list_items[:3]
        ]
        if (conv.original_description or "").strip() and conv.submission_status != "submitted":
            chips.append({"label": "Continue current draft", "action": "edit"})
        return (
            "You have multiple complaints under your account: " + "; ".join(lines) + ". Which complaint would you like to check?",
            None,
            chips,
        )

    assert target is not None
    conv.referenced_complaint_id = target.complaint_id
    assigned_note = f"assigned to {target.assigned_to}" if target.assigned_to else "awaiting staff assignment"
    extra = ""
    if target.status == "Resolved":
        extra = (
            f" Resolution note: \"{target.resolution_note or 'Completed'}\" — please Accept & Close or Reject & Reopen from tracking."
        )
    elif target.reopen_count:
        extra = f" (Reopened {target.reopen_count} time{'s' if target.reopen_count != 1 else ''}.)"
    reply = (
        f"Complaint {target.complaint_id} ({target.category}) is currently {target.status} "
        f"under {target.department} ({assigned_note}).{extra}"
    )
    chips = [
        {"label": "Estimated resolution time", "message": f"How long will {target.complaint_id} take?"},
    ]
    if target.status == "Resolved":
        chips.append({"label": "Can I reopen this?", "message": f"Can I reopen {target.complaint_id}?"})
    if (conv.original_description or "").strip() and conv.submission_status != "submitted":
        chips.append({"label": "Continue current draft", "action": "edit"})
    else:
        chips.append({"label": "Start new complaint", "action": "new_complaint"})
    return reply, target.complaint_id, chips


def _handle_eta_enquiry(
    db: Session,
    passenger: PassengerUser,
    conv: ChatbotConversation,
    explicit_cid: str | None,
) -> tuple[str, str | None, list[dict[str, str]]]:
    outcome, target, list_items = _resolve_passenger_complaint_target(
        db,
        passenger,
        conv,
        explicit_cid=explicit_cid,
        prefer_active=True,
    )
    if outcome == "not_found_or_unauthorized":
        return (
            f"I could not find complaint {explicit_cid} under your account, so I cannot retrieve its resolution estimate.",
            None,
            [{"label": "List my complaints", "message": "List my complaints"}],
        )
    if outcome == "ambiguous":
        lines = [f"{c.complaint_id} ({c.category} · {c.status})" for c in list_items]
        chips = [
            {"label": f"ETA for {c.complaint_id}", "message": f"How long will {c.complaint_id} take?"}
            for c in list_items[:3]
        ]
        return (
            "You have multiple complaints: " + "; ".join(lines) + ". Which complaint should I estimate?",
            None,
            chips,
        )
    if outcome == "none":
        try:
            targets = get_sla_policy(db)
        except Exception:
            targets = {"Critical": 15, "High": 60, "Medium": 240, "Low": 1440}
        if (conv.original_description or "").strip() and conv.submission_status != "submitted":
            sev = conv.severity or "Medium"
            mins = targets.get(sev, 240)
            target_label = f"{mins} min" if mins < 120 else f"{round(mins / 60, 1):g} hours"
            return (
                f"Your current {conv.category} draft ({sev} severity) has a prototype SLA target of about {target_label} once submitted. "
                "This is an advisory prototype target, not a guaranteed railway response time.",
                None,
                _build_quick_replies(conv, {}),
            )
        return (
            "You do not have an active submitted complaint yet. Prototype SLA targets range from 15 min (Critical) and 60 min (High) to 4 hours (Medium) and 24 hours (Low), depending on severity and department workload.",
            None,
            _build_quick_replies(conv, {}),
        )

    assert target is not None
    conv.referenced_complaint_id = target.complaint_id
    try:
        est = estimate_complaint_resolution(target, db=db)
        summary = est.get("display_summary") or "Estimate unavailable"
        source_label = est.get("source_label") or "Prototype SLA target"
        note = est.get("disclaimer") or "Advisory estimate only; not a guaranteed railway resolution time."
        return (
            f"For {target.complaint_id} ({target.category}, {target.status}): {summary} ({source_label}). {note}",
            target.complaint_id,
            [{"label": "Check latest status", "message": f"What is the status of {target.complaint_id}?"}],
        )
    except Exception as exc:
        logger.warning("Chatbot estimation fallback after error: %s", type(exc).__name__)
        return (
            f"Resolution estimation is temporarily unavailable for {target.complaint_id}, though your complaint remains in {target.status} status under {target.department}.",
            target.complaint_id,
            [{"label": "Check status", "message": f"What is the status of {target.complaint_id}?"}],
        )


def _handle_reopen_feedback_enquiry(
    db: Session,
    passenger: PassengerUser,
    conv: ChatbotConversation,
    explicit_cid: str | None,
) -> tuple[str, str | None, list[dict[str, str]]]:
    outcome, target, _ = _resolve_passenger_complaint_target(
        db, passenger, conv, explicit_cid=explicit_cid, prefer_active=False
    )
    if outcome == "single" and target is not None:
        conv.referenced_complaint_id = target.complaint_id
        if target.status == "Resolved":
            return (
                f"Complaint {target.complaint_id} is currently Resolved awaiting your verification. Open it from tracking to either Accept & Close it or Reject & Reopen with a short reason.",
                target.complaint_id,
                [{"label": "Check status", "message": f"Status of {target.complaint_id}"}],
            )
        if target.status == "Closed":
            return (
                f"Complaint {target.complaint_id} is Closed. You can submit passenger feedback directly on its tracking card in My Complaints.",
                target.complaint_id,
                [{"label": "Check status", "message": f"Status of {target.complaint_id}"}],
            )
        return (
            f"Complaint {target.complaint_id} is still {target.status}. You can review and reopen a complaint if needed once railway staff mark it Resolved.",
            target.complaint_id,
            [{"label": "Estimated resolution time", "message": f"How long will {target.complaint_id} take?"}],
        )
    return (
        "Once railway staff mark your complaint Resolved, you can review their note and evidence in My Complaints to Accept & Close (which enables feedback) or Reject & Reopen with a reason.",
        None,
        [{"label": "Check my complaint status", "message": "What is the status of my complaint?"}],
    )


def _detect_intent(
    clean_msg: str,
    *,
    action: str | None,
    conv: ChatbotConversation,
    msg_cls: Classification,
    explicit_cid: str | None,
    parsed_journey: dict[str, Any],
) -> str:
    if action == "cancel" or _CANCEL_RE.match(clean_msg):
        return "cancel_draft"
    if action == "new_complaint" or _NEW_COMPLAINT_RE.match(clean_msg):
        return "start_new_complaint"
    if action == "confirm" or (
        conv.stage in ("await_confirmation", "submitted") and bool(_CONFIRM_RE.match(clean_msg))
    ):
        return "confirm_submission"
    if action == "edit" or _EDIT_RE.match(clean_msg):
        return "edit_details"

    # Emergency safety guidance ALWAYS supersedes missing journey fields or other non-query prompts
    if msg_cls.severity == "Critical" and not explicit_cid:
        return "emergency_assistance"

    if explicit_cid or _STATUS_ENQUIRY_RE.search(clean_msg):
        if _ETA_ENQUIRY_RE.search(clean_msg):
            return "resolution_time_enquiry"
        return "complaint_status_enquiry"
    if _ETA_ENQUIRY_RE.search(clean_msg):
        return "resolution_time_enquiry"
    if _REOPEN_FEEDBACK_RE.search(clean_msg) and not parsed_journey["extracted"]:
        return "feedback_or_reopen_assistance"
    if _HELP_USAGE_RE.search(clean_msg):
        return "app_usage_help"
    if _GRATITUDE_RE.match(clean_msg):
        return "gratitude_closing"
    if _GREETING_RE.match(clean_msg):
        return "greeting"

    has_complaint_signal = bool(msg_cls.matched_terms)
    has_journey_signal = bool(parsed_journey["extracted"] or parsed_journey["invalid"])
    if _OUT_OF_SCOPE_RE.search(clean_msg) and not has_complaint_signal and not has_journey_signal:
        return "unsupported_out_of_scope"

    if has_journey_signal and not has_complaint_signal:
        return "detail_correction" if (conv.train_number or conv.coach_number) and re.search(
            r"\b(?:actually|change|update|correct|wrong)\b", clean_msg, re.IGNORECASE
        ) else "journey_info_submission"

    return "new_complaint_registration"


def process_chat_turn(
    db: Session,
    passenger: PassengerUser,
    *,
    message: str = "",
    conversation_id: str | None = None,
    action: str | None = None,
    train_number: str | None = None,
    coach_number: str | None = None,
    seat_number: str | None = None,
    journey_date: str | None = None,
    pnr: str | None = None,
    submit_callback: Callable[[ChatbotConversation], Any] | None = None,
) -> dict[str, Any]:
    """Advance a passenger-isolated conversation turn through the 6-stage context-aware pipeline."""
    clean_msg = (message or "").strip()
    explicit_new_action = action == "new_complaint"
    text_new_intent = bool(_NEW_COMPLAINT_RE.match(clean_msg))

    if explicit_new_action or text_new_intent:
        conv = _create_fresh_conversation(db, passenger)
        if not clean_msg or text_new_intent:
            reply = "Started a new complaint draft. What issue are you facing?"
            _append_recent_turn(conv, intent="start_new_complaint", user_text=clean_msg or "start new complaint", reply=reply)
            db.commit()
            db.refresh(conv)
            return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent="start_new_complaint")
        action = None
    elif conversation_id:
        conv = db.query(ChatbotConversation).filter(ChatbotConversation.conversation_id == conversation_id).first()
        if conv is None or conv.passenger_user_id != passenger.id:
            raise HTTPException(404, "Conversation not found")
    else:
        conv = (
            db.query(ChatbotConversation)
            .filter(
                ChatbotConversation.passenger_user_id == passenger.id,
                ChatbotConversation.submission_status != "submitted",
            )
            .order_by(ChatbotConversation.updated_at.desc(), ChatbotConversation.id.desc())
            .first()
        )
        if conv is None:
            conv = _create_fresh_conversation(db, passenger)

    # Pre-analyze message for intent detection & data extraction
    explicit_cid = _find_referenced_complaint_id(clean_msg)
    msg_cls = _safe_classify(clean_msg)
    parsed = extract_journey_details(
        clean_msg,
        explicit_train=train_number,
        explicit_coach=coach_number,
        explicit_seat=seat_number,
        explicit_date=journey_date,
        explicit_pnr=pnr,
    )
    intent = _detect_intent(
        clean_msg,
        action=action,
        conv=conv,
        msg_cls=msg_cls,
        explicit_cid=explicit_cid,
        parsed_journey=parsed,
    )

    # Handle already-submitted conversations smartly without discarding post-submission Q&A
    if conv.submission_status == "submitted":
        if intent == "confirm_submission" or not clean_msg:
            reply = _format_bot_reply(conv, newly_captured=[], invalid_fields={}, already_submitted=True)
            _append_recent_turn(conv, intent="confirm_submission", user_text=clean_msg or "confirm", reply=reply)
            db.commit()
            return _serialize_chat_response(
                conv,
                reply=reply,
                invalid_fields={},
                intent="confirm_submission",
                track_complaint_id=conv.submitted_complaint_id,
            )
        if intent in {
            "complaint_status_enquiry",
            "resolution_time_enquiry",
            "feedback_or_reopen_assistance",
            "app_usage_help",
            "greeting",
            "gratitude_closing",
            "unsupported_out_of_scope",
            "cancel_draft",
        }:
            pass  # Answer in context without creating a new blank draft
        else:
            # User started reporting a brand new complaint on a finished conversation -> isolate fresh draft
            conv = _create_fresh_conversation(db, passenger)

    # --- Stage 3/4/5 dispatch for non-registration / informational / draft-control intents ---
    if intent == "cancel_draft":
        if conv.submission_status == "submitted":
            reply = (
                f"Complaint {conv.submitted_complaint_id} is already submitted and remains active. "
                "Click Start new complaint whenever you want to report another issue."
            )
            _append_recent_turn(conv, intent=intent, user_text=clean_msg or "cancel", reply=reply)
            db.commit()
            return _serialize_chat_response(
                conv,
                reply=reply,
                invalid_fields={},
                intent=intent,
                track_complaint_id=conv.submitted_complaint_id,
            )
        conv.original_description = None
        conv.category = "Other"
        conv.subcategory = "General complaint"
        conv.severity = "Medium"
        conv.priority_score = 50
        conv.department = "General Helpdesk"
        conv.train_number = None
        conv.coach_number = None
        conv.seat_number = None
        conv.journey_date = None
        conv.pnr_masked = None
        conv.stage = "collect_description"
        conv.submission_status = "cancelled"
        conv.missing_fields_json = "[]"
        conv.invalid_fields_json = "{}"
        reply = "Your unsent complaint draft has been cancelled. Describe a new issue or ask about an existing complaint anytime."
        _append_recent_turn(conv, intent=intent, user_text=clean_msg or "cancel", reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent=intent)

    if intent == "greeting":
        draft_hint = (
            f" Your active {conv.category} draft is still saved if you want to continue."
            if (conv.original_description or "").strip() and conv.submission_status != "submitted"
            else ""
        )
        reply = (
            "Hello! I am the Rail Madad AI assistant. I can help you register a railway complaint step by step, "
            "check live complaint status, estimate resolution time, or share emergency helpline contacts."
            + draft_hint
        )
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent=intent)

    if intent == "gratitude_closing":
        reply = "You're welcome! Let me know anytime if you need help tracking a complaint or reporting another journey issue."
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(
            conv,
            reply=reply,
            invalid_fields={},
            intent=intent,
            track_complaint_id=conv.referenced_complaint_id or conv.submitted_complaint_id,
        )

    if intent == "app_usage_help":
        reply = (
            "You can register a complaint in two ways: (1) Open 'Report an issue' from the sidebar for the 4-step guided form "
            "with photo, audio, or video uploads and offline draft saving, or (2) simply describe your issue along with your 5-digit "
            "train number and coach here, review the summary, and confirm submission. Use 'My complaints' to track status, reopen resolved cases, or submit feedback."
        )
        chips = [
            {"label": "Report an issue here", "message": "I want to register a complaint"},
            {"label": "Check my complaint status", "message": "What is the status of my complaint?"},
        ]
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent=intent, custom_replies=chips)

    if intent == "complaint_status_enquiry":
        reply, track_cid, chips = _handle_status_enquiry(db, passenger, conv, clean_msg, explicit_cid)
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(
            conv,
            reply=reply,
            invalid_fields={},
            intent=intent,
            custom_replies=chips,
            track_complaint_id=track_cid,
        )

    if intent == "resolution_time_enquiry":
        reply, track_cid, chips = _handle_eta_enquiry(db, passenger, conv, explicit_cid)
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(
            conv,
            reply=reply,
            invalid_fields={},
            intent=intent,
            custom_replies=chips,
            track_complaint_id=track_cid,
        )

    if intent == "feedback_or_reopen_assistance":
        reply, track_cid, chips = _handle_reopen_feedback_enquiry(db, passenger, conv, explicit_cid)
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(
            conv,
            reply=reply,
            invalid_fields={},
            intent=intent,
            custom_replies=chips,
            track_complaint_id=track_cid,
        )

    if intent == "unsupported_out_of_scope":
        reply = (
            "I can only assist with Rail Madad AI railway grievance support — registering on-board/station complaints, "
            "tracking submitted complaint status, checking advisory resolution estimates, and emergency railway helplines (139 / 112). "
            "I cannot check live train schedules, ticket bookings, or general web topics."
        )
        chips = [
            {"label": "How do I register?", "message": "How do I register a complaint?"},
            {"label": "Check my complaint status", "message": "What is the status of my complaint?"},
        ]
        _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent=intent, custom_replies=chips)

    if _EXPLICIT_REGISTER_INTENT_RE.match(clean_msg):
        reply = "Please describe the issue you are facing (along with your 5-digit train number and coach) and I will prepare your complaint."
        _append_recent_turn(conv, intent="new_complaint_registration", user_text=clean_msg, reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={}, intent="new_complaint_registration")

    # --- Complaint registration / journey extraction / correction / confirmation flow ---
    is_confirm_intent = intent == "confirm_submission"
    is_edit_intent = intent == "edit_details"

    invalid_fields = _load_json_dict(conv.invalid_fields_json)
    newly_captured: list[str] = []

    if not is_confirm_intent and not is_edit_intent:
        ext = parsed["extracted"]
        inv = parsed["invalid"]

        if "train_number" in ext:
            if conv.train_number != ext["train_number"]:
                newly_captured.append(f"train {ext['train_number']}")
            conv.train_number = ext["train_number"]
            invalid_fields.pop("train_number", None)
        elif "train_number" in inv:
            conv.train_number = None
            invalid_fields["train_number"] = inv["train_number"]

        if "coach_number" in ext:
            if conv.coach_number != ext["coach_number"]:
                newly_captured.append(f"coach {ext['coach_number']}")
            conv.coach_number = ext["coach_number"]
            invalid_fields.pop("coach_number", None)
        elif "coach_number" in inv:
            conv.coach_number = None
            invalid_fields["coach_number"] = inv["coach_number"]

        if "seat_number" in ext:
            if conv.seat_number != ext["seat_number"]:
                newly_captured.append(f"seat {ext['seat_number']}")
            conv.seat_number = ext["seat_number"]

        if "journey_date" in ext:
            conv.journey_date = ext["journey_date"]
            invalid_fields.pop("journey_date", None)
        elif "journey_date" in inv:
            invalid_fields["journey_date"] = inv["journey_date"]

        if "pnr_masked" in ext:
            conv.pnr_masked = ext["pnr_masked"]
            invalid_fields.pop("pnr", None)
        elif "pnr" in inv:
            invalid_fields["pnr"] = inv["pnr"]

        residual = _strip_journey_prose(clean_msg, parsed["matched_spans"])
        has_complaint_keywords = bool(msg_cls.matched_terms) or msg_cls.severity == "Critical"

        if not (conv.original_description or "").strip():
            if has_complaint_keywords or len(residual) >= 4:
                conv.original_description = clean_msg
                conv.category = msg_cls.category
                conv.subcategory = msg_cls.subcategory
                conv.severity = msg_cls.severity
                conv.priority_score = msg_cls.priority_score
                conv.department = msg_cls.department
        else:
            # Existing complaint description exists -> ONLY reclassify if message adds meaningful complaint content.
            if has_complaint_keywords or (len(residual) >= 12 and not newly_captured and not inv):
                combined_desc = f"{conv.original_description}. {clean_msg}"
                new_cls = _safe_classify(combined_desc)
                conv.original_description = combined_desc
                # Never silently downgrade an active Critical complaint
                if conv.severity == "Critical" and new_cls.severity != "Critical":
                    conv.severity = "Critical"
                    conv.priority_score = 100
                else:
                    conv.category = new_cls.category
                    conv.subcategory = new_cls.subcategory
                    conv.severity = new_cls.severity
                    conv.priority_score = new_cls.priority_score
                    conv.department = new_cls.department

    missing = _missing_fields_for(conv)
    conv.missing_fields_json = json.dumps(missing)
    conv.invalid_fields_json = json.dumps(invalid_fields)

    if is_confirm_intent and not missing and not invalid_fields and submit_callback is not None:
        conv.stage = "await_confirmation"
        conv.submission_status = "ready_to_confirm"
        db.commit()
        try:
            complaint = submit_callback(conv)
        except HTTPException:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            logger.exception("Chatbot complaint submission callback failed: %s", type(exc).__name__)
            raise HTTPException(
                503,
                "Complaint registration service is temporarily unavailable. Your draft is saved; please try confirming again.",
            ) from exc

        conv.stage = "submitted"
        conv.submission_status = "submitted"
        conv.submitted_complaint_id = complaint.complaint_id
        conv.referenced_complaint_id = complaint.complaint_id
        conv.missing_fields_json = "[]"
        conv.invalid_fields_json = "{}"
        reply = _format_bot_reply(conv, newly_captured=newly_captured, invalid_fields={}, just_submitted=True)
        _append_recent_turn(conv, intent="confirm_submission", user_text=clean_msg or "confirm", reply=reply)
        db.commit()
        db.refresh(conv)
        return _serialize_chat_response(
            conv,
            reply=reply,
            invalid_fields={},
            intent="confirm_submission",
            track_complaint_id=complaint.complaint_id,
        )

    if not (conv.original_description or "").strip():
        conv.stage = "collect_description"
        conv.submission_status = "draft"
    elif missing or invalid_fields:
        conv.stage = "collect_journey"
        conv.submission_status = "draft"
    else:
        conv.stage = "await_confirmation"
        conv.submission_status = "ready_to_confirm"

    reply = _format_bot_reply(
        conv,
        newly_captured=newly_captured,
        invalid_fields=invalid_fields,
        edit_requested=is_edit_intent,
    )
    _append_recent_turn(conv, intent=intent, user_text=clean_msg, reply=reply)
    db.commit()
    db.refresh(conv)
    return _serialize_chat_response(conv, reply=reply, invalid_fields=invalid_fields, intent=intent)


def _serialize_chat_response(
    conv: ChatbotConversation,
    *,
    reply: str,
    invalid_fields: dict[str, str],
    intent: str | None = None,
    custom_replies: list[dict[str, str]] | None = None,
    track_complaint_id: str | None = None,
) -> dict[str, Any]:
    missing = _missing_fields_for(conv)
    resolved_intent = intent or getattr(conv, "current_intent", None) or "message"
    resolved_track_id = track_complaint_id or (conv.submitted_complaint_id if conv.stage == "submitted" else None)
    return {
        "conversation_id": conv.conversation_id,
        "intent": resolved_intent,
        "architecture_mode": "hybrid_rule_state_machine",
        "reply": reply,
        "detected_category": conv.category,
        "detected_severity": conv.severity,
        "suggested_department": conv.department,
        "subcategory": conv.subcategory,
        "missing_details": missing,
        "invalid_fields": invalid_fields,
        "is_emergency": conv.severity == "Critical",
        "stage": conv.stage,
        "submission_status": conv.submission_status,
        "complaint_id": conv.submitted_complaint_id,
        "track_complaint_id": resolved_track_id,
        "collected": {
            "description": conv.original_description,
            "train_number": conv.train_number,
            "coach_number": conv.coach_number,
            "seat_number": conv.seat_number,
            "journey_date": conv.journey_date.isoformat() if conv.journey_date else None,
            "pnr_masked": conv.pnr_masked,
        },
        "summary_card": _build_summary_card(conv) if conv.stage in {"await_confirmation", "submitted"} else None,
        "quick_replies": _build_quick_replies(conv, invalid_fields, custom_replies=custom_replies),
        "recent_messages": _load_recent_messages(getattr(conv, "recent_messages_json", "[]")),
        "disclaimer": DISCLAIMER,
    }


def reply_to_passenger(message: str, train_number: str | None = None, coach_number: str | None = None) -> dict:
    """Stateless helper preserved for direct unit calls and fallback triage."""
    classification = _safe_classify(message)
    missing = []
    if not (train_number or "").strip():
        missing.append("train number")
    if not (coach_number or "").strip():
        missing.append("coach number")

    is_emergency = classification.severity == "Critical"
    if is_emergency:
        prompt = (
            "EMERGENCY: This may be an urgent safety or medical emergency. "
            "Contact on-board railway staff (TTE/RPF) or call Railway Helpline 139 / Emergency 112 immediately — "
            "do not wait for an app response."
        )
        if missing:
            prompt += (
                " Once you have alerted emergency help, please also share your "
                + " and ".join(missing)
                + " so control staff can locate the coach."
            )
    elif missing:
        prompt = "Please provide your " + " and ".join(missing) + " so the railway team can locate the issue."
    else:
        prompt = "Thank you. I have prepared a preliminary complaint category. Please submit the complaint with any photo, video, or audio evidence you have."

    return {
        "reply": prompt,
        "detected_category": classification.category,
        "detected_severity": classification.severity,
        "suggested_department": classification.department,
        "missing_details": missing,
        "is_emergency": is_emergency,
        "disclaimer": DISCLAIMER,
    }
