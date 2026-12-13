"""Context-aware chatbot state machine, journey detail extraction, and complaint registration bridge."""
from __future__ import annotations

from datetime import date
import json
import re
from typing import Any, Callable
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.models import ChatbotConversation, PassengerUser
from app.services.classifier import classify_text
from app.services.journey import is_valid_pnr, mask_pnr

DISCLAIMER = "This assistant provides preliminary guidance; it does not replace railway staff or emergency channels."

_VALID_TRAIN_RE = re.compile(r"^(?:[1-9]\d{4}|0\d{4}|(?:TEST|DEMO)-\d{4,5})$", re.IGNORECASE)
_VALID_COACH_RE = re.compile(r"^(?:[ABCSDEGHM]\d{1,2}|HA\d|AB\d|EC\d?|DL\d?|CC|PC|GEN|GS|UR|SLR)$")

_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_PNR_LABELED_RE = re.compile(r"\bpnr(?:\s*(?:no\.?|number|#))?\s*(?:is|=|:)?\s*(\d{10})\b", re.IGNORECASE)
_SEAT_RE = re.compile(r"\b(?:seat|berth)(?:\s*(?:no\.?|number|#))?\s*(?:is|=|:)?\s*(\d{1,3}[A-Za-z]?)\b", re.IGNORECASE)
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
    "journey", "my", "no", "number", "of", "on", "or", "please", "pls", "pnr", "rail",
    "sorry", "thanks", "thank", "that", "the", "this", "to", "train", "updated", "was",
    "with", "you", "seat", "berth", "wrong",
}
_GREETINGS = {"hi", "hello", "hey", "good morning", "good afternoon", "good evening", "help"}
_NEW_COMPLAINT_RE = re.compile(
    r"^(?:start\s+(?:a\s+)?new\s+complaint|new\s+complaint|start\s+over|reset|report\s+another\s+issue)\b",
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
_COACH_SKIP_TOKENS = {"is", "was", "no", "number", "not", "in", "my", "the", "and", "to", "for", "area"}
_TRAIN_SKIP_TOKENS = {"is", "was", "no", "number", "not", "the", "and", "coach", "to", "for", "name"}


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
        # Remove dates & seat matches before looking for bare coach tokens
        scrubbed = _DATE_RE.sub(" ", raw)
        scrubbed = _SEAT_RE.sub(" ", scrubbed)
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
        for num_match in _BARE_DIGITS_RE.finditer(scrubbed):
            num = num_match.group(1)
            if len(num) == 10:
                continue  # 10-digit numbers look like PNR/phone rather than a 5-digit train number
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
    # Remove remaining punctuation & stopwords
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


def _load_json_list(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        val = json.loads(raw)
        return val if isinstance(val, list) else []
    except json.JSONDecodeError:
        return []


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


def _build_quick_replies(conv: ChatbotConversation, invalid_fields: dict[str, str]) -> list[dict[str, str]]:
    if conv.stage == "submitted":
        return [{"label": "Start new complaint", "action": "new_complaint"}]
    if conv.stage == "await_confirmation":
        return [
            {"label": "Confirm & Submit", "action": "confirm"},
            {"label": "Edit details", "action": "edit"},
            {"label": "Start new complaint", "action": "new_complaint"},
        ]
    replies: list[dict[str, str]] = []
    if not (conv.original_description or "").strip():
        replies.extend([
            {"label": "Fan is not working", "message": "The fan is not working"},
            {"label": "No water in washroom", "message": "No water in washroom tap"},
            {"label": "Medical emergency", "message": "Medical emergency: passenger needs urgent help"},
        ])
    elif not (conv.train_number or "").strip() and not (conv.coach_number or "").strip():
        replies.append({"label": "Sample: Train 12951, Coach B2", "message": "Train 12951 coach B2"})
    elif invalid_fields.get("train_number") or not (conv.train_number or "").strip():
        replies.append({"label": "Use sample train 12951", "message": "Train number is 12951"})
    elif invalid_fields.get("coach_number") or not (conv.coach_number or "").strip():
        replies.append({"label": "Use sample coach B2", "message": "Coach B2"})
    if (conv.original_description or "").strip():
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
            "do not wait for app processing. "
        )

    if just_submitted and conv.submitted_complaint_id:
        return (
            prefix
            + f"Your complaint has been submitted under {conv.category} ({conv.department}) with tracking ID {conv.submitted_complaint_id}. "
            + "You can track progress directly from the button below."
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
    )
    db.add(conv)
    db.flush()
    return conv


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
    """Advance a passenger-isolated conversation turn with memory, validation, and explicit confirmation."""
    clean_msg = (message or "").strip()
    explicit_new_action = action == "new_complaint"
    text_new_intent = bool(_NEW_COMPLAINT_RE.match(clean_msg))

    if explicit_new_action or text_new_intent:
        conv = _create_fresh_conversation(db, passenger)
        if not clean_msg or text_new_intent:
            db.commit()
            db.refresh(conv)
            reply = "Started a new complaint draft. What issue are you facing?"
            return _serialize_chat_response(conv, reply=reply, invalid_fields={})
        # Clear action so subsequent turn logic extracts and classifies the accompanying initial message.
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

    if conv.submission_status == "submitted":
        if action == "confirm" or not clean_msg or _CONFIRM_RE.match(clean_msg):
            return _serialize_chat_response(
                conv,
                reply=_format_bot_reply(conv, newly_captured=[], invalid_fields={}, already_submitted=True),
                invalid_fields={},
            )
        if action is None and clean_msg:
            # User continued typing a fresh problem after a previous complaint was submitted -> isolate in a new draft.
            conv = _create_fresh_conversation(db, passenger)

    is_confirm_intent = action == "confirm" or (
        conv.stage == "await_confirmation" and bool(_CONFIRM_RE.match(clean_msg))
    )
    is_edit_intent = action == "edit" or bool(_EDIT_RE.match(clean_msg))

    invalid_fields = _load_json_dict(conv.invalid_fields_json)
    newly_captured: list[str] = []

    # Do not extract journey text from bare confirmation/edit triggers
    if not is_confirm_intent and not is_edit_intent:
        parsed = extract_journey_details(
            clean_msg,
            explicit_train=train_number,
            explicit_coach=coach_number,
            explicit_seat=seat_number,
            explicit_date=journey_date,
            explicit_pnr=pnr,
        )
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

        # Context-aware classification: distinguish complaint narrative vs pure journey/correction replies
        residual = _strip_journey_prose(clean_msg, parsed["matched_spans"])
        msg_cls = classify_text(clean_msg)
        has_complaint_keywords = bool(msg_cls.matched_terms) or msg_cls.severity == "Critical"
        is_pure_greeting = clean_msg.lower() in _GREETINGS

        if not (conv.original_description or "").strip():
            if not is_pure_greeting and (has_complaint_keywords or len(residual) >= 4):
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
                new_cls = classify_text(combined_desc)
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
        complaint = submit_callback(conv)
        conv.stage = "submitted"
        conv.submission_status = "submitted"
        conv.submitted_complaint_id = complaint.complaint_id
        conv.missing_fields_json = "[]"
        conv.invalid_fields_json = "{}"
        db.commit()
        db.refresh(conv)
        reply = _format_bot_reply(conv, newly_captured=newly_captured, invalid_fields={}, just_submitted=True)
        return _serialize_chat_response(conv, reply=reply, invalid_fields={})

    if not (conv.original_description or "").strip():
        conv.stage = "collect_description"
        conv.submission_status = "draft"
    elif missing or invalid_fields:
        conv.stage = "collect_journey"
        conv.submission_status = "draft"
    else:
        conv.stage = "await_confirmation"
        conv.submission_status = "ready_to_confirm"

    db.commit()
    db.refresh(conv)
    reply = _format_bot_reply(
        conv,
        newly_captured=newly_captured,
        invalid_fields=invalid_fields,
        edit_requested=is_edit_intent,
    )
    return _serialize_chat_response(conv, reply=reply, invalid_fields=invalid_fields)


def _serialize_chat_response(
    conv: ChatbotConversation,
    *,
    reply: str,
    invalid_fields: dict[str, str],
) -> dict[str, Any]:
    missing = _missing_fields_for(conv)
    return {
        "conversation_id": conv.conversation_id,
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
        "collected": {
            "description": conv.original_description,
            "train_number": conv.train_number,
            "coach_number": conv.coach_number,
            "seat_number": conv.seat_number,
            "journey_date": conv.journey_date.isoformat() if conv.journey_date else None,
            "pnr_masked": conv.pnr_masked,
        },
        "summary_card": _build_summary_card(conv) if conv.stage in {"await_confirmation", "submitted"} else None,
        "quick_replies": _build_quick_replies(conv, invalid_fields),
        "disclaimer": DISCLAIMER,
    }


def reply_to_passenger(message: str, train_number: str | None = None, coach_number: str | None = None) -> dict:
    """Stateless helper preserved for direct unit calls and fallback triage."""
    classification = classify_text(message)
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
