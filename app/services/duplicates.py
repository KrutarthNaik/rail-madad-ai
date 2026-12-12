"""Lightweight duplicate complaint detection and non-destructive incident grouping."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import math
import re
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    AuditLog,
    Complaint,
    ComplaintAttachment,
    ComplaintDuplicateSuggestion,
    ComplaintResolutionRecord,
    ComplaintStatusHistory,
    IncidentGroup,
)
from app.services.notifications import add_notification
from app.services.sla import as_utc

_STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "there", "here", "have", "has",
    "was", "were", "are", "been", "being", "very", "near", "inside", "train", "coach",
    "please", "help", "issue", "complaint", "problem", "rail", "madad", "sir", "mam",
}

_SYNONYMS = {
    "washroom": "toilet",
    "bathroom": "toilet",
    "lavatory": "toilet",
    "loo": "toilet",
    "faucet": "tap",
    "garbage": "trash",
    "rubbish": "trash",
    "waste": "trash",
    "unclean": "dirty",
    "filthy": "dirty",
    "stinking": "smell",
    "stink": "smell",
    "odour": "smell",
    "odor": "smell",
    "conditioner": "ac",
    "aircon": "ac",
    "cool": "cooling",
    "unavailable": "none",
    "missing": "none",
}


def normalize_train_number(value: str | None) -> str:
    raw = (value or "").strip().upper()
    if not raw:
        return ""
    raw = re.sub(r"\b(?:TRAIN|TRN|NO)\b\.?", "", raw)
    cleaned = re.sub(r"[^A-Z0-9]", "", raw)
    return cleaned


def normalize_coach_number(value: str | None) -> str:
    raw = (value or "").strip().upper()
    if not raw:
        return ""
    raw = re.sub(r"\bCOACH\b", "", raw)
    cleaned = re.sub(r"[^A-Z0-9]", "", raw)
    match = re.fullmatch(r"([A-Z]+)0*(\d+)", cleaned)
    if match:
        return f"{match.group(1)}{match.group(2)}"
    return cleaned


def _stem_token(token: str) -> str:
    mapped = _SYNONYMS.get(token, token)
    for suffix in ("ing", "ed", "es", "s"):
        if len(mapped) > len(suffix) + 3 and mapped.endswith(suffix):
            mapped = mapped[: -len(suffix)]
            break
    return _SYNONYMS.get(mapped, mapped)


def tokenize_complaint_text(complaint: Complaint) -> list[str]:
    combined = " ".join(
        part for part in (complaint.description, complaint.transcript, complaint.ocr_text) if part
    ).lower()
    combined = combined.replace("air conditioner", "ac")
    tokens = re.findall(r"[a-z0-9]+", combined)
    normalized: list[str] = []
    for tok in tokens:
        if len(tok) < 2 or tok in _STOPWORDS:
            continue
        stem = _stem_token(tok)
        if len(stem) >= 2 and stem not in _STOPWORDS:
            normalized.append(stem)
    return normalized


def compute_text_similarities(
    target_tokens: list[str],
    candidate_tokens_list: list[list[str]],
) -> list[tuple[float, list[str]]]:
    """Compute smoothed TF-IDF cosine + token Jaccard similarity without external ML deps."""
    if not target_tokens or not candidate_tokens_list:
        return [(0.0, []) for _ in candidate_tokens_list]

    docs = [target_tokens, *candidate_tokens_list]
    n_docs = len(docs)
    df: Counter[str] = Counter()
    for doc in docs:
        df.update(set(doc))
    idf = {term: math.log((1.0 + n_docs) / (1.0 + freq)) + 1.0 for term, freq in df.items()}

    def _tfidf(tokens: list[str]) -> tuple[dict[str, float], float]:
        counts = Counter(tokens)
        vec = {term: (1.0 + math.log(freq)) * idf[term] for term, freq in counts.items()}
        norm = math.sqrt(sum(val * val for val in vec.values()))
        return vec, norm

    target_vec, target_norm = _tfidf(target_tokens)
    target_set = set(target_tokens)

    results: list[tuple[float, list[str]]] = []
    for cand_tokens in candidate_tokens_list:
        if not cand_tokens or target_norm == 0.0:
            results.append((0.0, []))
            continue
        cand_vec, cand_norm = _tfidf(cand_tokens)
        if cand_norm == 0.0:
            results.append((0.0, []))
            continue
        shared = sorted(target_set & set(cand_tokens))
        dot = sum(target_vec[term] * cand_vec[term] for term in shared)
        cos_sim = dot / (target_norm * cand_norm)
        union = len(target_set | set(cand_tokens))
        jaccard = len(shared) / union if union else 0.0
        blended = round(min(1.0, 0.7 * cos_sim + 0.3 * jaccard), 4)
        results.append((blended, shared[:5]))
    return results


def _is_generic_subcategory(value: str | None) -> bool:
    return (value or "").strip().lower() in {"", "general", "general complaint"}


def detect_and_store_duplicate_suggestions(
    db: Session,
    complaint: Complaint,
    *,
    now: datetime | None = None,
) -> list[ComplaintDuplicateSuggestion]:
    """Compare an incoming complaint against bounded recent unresolved complaints."""
    if complaint.severity == "Critical" or complaint.category == "Medical Assistance":
        return []

    target_train = normalize_train_number(complaint.train_number)
    if not target_train:
        return []

    settings = get_settings()
    window_hours = max(1, int(settings.duplicate_window_hours))
    threshold = min(max(float(settings.duplicate_similarity_threshold), 0.1), 1.0)
    max_candidates = max(1, int(settings.duplicate_max_candidates))

    ref_time = as_utc(now or complaint.created_at) or datetime.now(timezone.utc)
    cutoff = ref_time - timedelta(hours=window_hours)
    dialect_name = db.bind.dialect.name if db.bind is not None else "sqlite"
    cutoff_db = cutoff.replace(tzinfo=None) if dialect_name == "sqlite" else cutoff

    query = db.query(Complaint).filter(
        Complaint.id != complaint.id,
        Complaint.status.notin_(("Resolved", "Closed")),
        Complaint.severity != "Critical",
        Complaint.category != "Medical Assistance",
        Complaint.category == complaint.category,
        Complaint.created_at >= cutoff_db,
        Complaint.train_number.isnot(None),
    )
    if complaint.journey_date is not None:
        query = query.filter(or_(Complaint.journey_date.is_(None), Complaint.journey_date == complaint.journey_date))

    candidates = query.order_by(Complaint.created_at.desc()).limit(max_candidates).all()
    if not candidates:
        return []

    target_coach = normalize_coach_number(complaint.coach_number)
    filtered: list[Complaint] = []
    for cand in candidates:
        cand_created = as_utc(cand.created_at)
        if cand_created is not None and abs((ref_time - cand_created).total_seconds()) > window_hours * 3600:
            continue
        if normalize_train_number(cand.train_number) != target_train:
            continue
        if complaint.journey_date is not None and cand.journey_date is not None and complaint.journey_date != cand.journey_date:
            continue
        cand_coach = normalize_coach_number(cand.coach_number)
        if target_coach and cand_coach and target_coach != cand_coach:
            continue
        filtered.append(cand)

    if not filtered:
        return []

    target_tokens = tokenize_complaint_text(complaint)
    cand_tokens_list = [tokenize_complaint_text(cand) for cand in filtered]
    text_sims = compute_text_similarities(target_tokens, cand_tokens_list)

    scored: list[tuple[float, float, Complaint, list[str]]] = []
    for cand, (text_sim, shared_terms) in zip(filtered, text_sims):
        both_specific_sub = (not _is_generic_subcategory(complaint.subcategory)) and (not _is_generic_subcategory(cand.subcategory))
        same_specific_sub = both_specific_sub and complaint.subcategory == cand.subcategory
        if both_specific_sub and not same_specific_sub and text_sim < 0.45:
            continue
        min_text = 0.12 if same_specific_sub else 0.22
        if text_sim < min_text:
            continue

        score = 0.25 + 0.10  # normalized train + category match
        reasons = [f"Same train ({target_train})", f"Same category ({complaint.category})"]
        cand_coach = normalize_coach_number(cand.coach_number)
        if target_coach and cand_coach and target_coach == cand_coach:
            score += 0.20
            reasons.append(f"Same coach ({target_coach})")
        if complaint.journey_date is not None and cand.journey_date == complaint.journey_date:
            score += 0.10
            reasons.append(f"Same journey date ({complaint.journey_date.isoformat()})")
        if same_specific_sub:
            score += 0.10
            reasons.append(f"Same subcategory ({complaint.subcategory})")
        score += 0.35 * text_sim
        score = min(1.0, round(score, 4))
        if shared_terms:
            reasons.append(f"Text similarity {int(round(text_sim * 100))}% ({', '.join(shared_terms)})")

        if score >= threshold:
            scored.append((score, text_sim, cand, reasons))

    scored.sort(key=lambda row: (row[0], row[1]), reverse=True)
    created_suggestions: list[ComplaintDuplicateSuggestion] = []
    for score, text_sim, cand, reasons in scored[:5]:
        suggestion = ComplaintDuplicateSuggestion(
            complaint_pk=complaint.id,
            candidate_complaint_pk=cand.id,
            similarity_score=score,
            text_similarity=text_sim,
            match_reasons=json.dumps(reasons, ensure_ascii=False),
            status="pending",
            created_at=ref_time,
        )
        db.add(suggestion)
        created_suggestions.append(suggestion)
    return created_suggestions


def build_incident_group_summary(
    db: Session,
    group_id: int | None,
    *,
    include_complaint_ids: bool = False,
) -> dict[str, Any] | None:
    if group_id is None:
        return None
    group = db.query(IncidentGroup).filter(IncidentGroup.id == group_id).first()
    if group is None:
        return None
    members = db.query(Complaint).filter(Complaint.incident_group_id == group.id).order_by(Complaint.created_at.asc()).all()
    registered_passengers = {m.passenger_user_id for m in members if m.passenger_user_id is not None}
    anonymous_count = sum(1 for m in members if m.passenger_user_id is None)
    affected_passengers = max(1 if members else 0, len(registered_passengers) + anonymous_count)
    return {
        "incident_id": group.incident_id,
        "title": group.title,
        "status": group.status,
        "category": group.category,
        "department": group.department,
        "affected_passengers_count": affected_passengers,
        "related_complaints_count": len(members),
        "related_complaint_ids": [m.complaint_id for m in members] if include_complaint_ids else [],
    }


def list_suggestions_for_complaint(db: Session, complaint: Complaint) -> list[dict[str, Any]]:
    rows = db.query(ComplaintDuplicateSuggestion).filter(
        or_(
            ComplaintDuplicateSuggestion.complaint_pk == complaint.id,
            ComplaintDuplicateSuggestion.candidate_complaint_pk == complaint.id,
        )
    ).order_by(ComplaintDuplicateSuggestion.similarity_score.desc(), ComplaintDuplicateSuggestion.id.desc()).all()
    if not rows:
        return []
    other_ids = {
        row.candidate_complaint_pk if row.complaint_pk == complaint.id else row.complaint_pk
        for row in rows
    }
    others = {
        item.id: item
        for item in db.query(Complaint).filter(Complaint.id.in_(other_ids)).all()
    }
    primary_map = {complaint.id: complaint, **others}
    results: list[dict[str, Any]] = []
    for row in rows:
        other_pk = row.candidate_complaint_pk if row.complaint_pk == complaint.id else row.complaint_pk
        other = others.get(other_pk)
        src = primary_map.get(row.complaint_pk)
        cand = primary_map.get(row.candidate_complaint_pk)
        if other is None or src is None or cand is None:
            continue
        try:
            reasons = json.loads(row.match_reasons or "[]")
        except json.JSONDecodeError:
            reasons = []
        results.append({
            "id": row.id,
            "complaint_id": src.complaint_id,
            "candidate_complaint_id": cand.complaint_id,
            "other_complaint_id": other.complaint_id,
            "other_status": other.status,
            "other_train_number": other.train_number,
            "other_coach_number": other.coach_number,
            "other_category": other.category,
            "other_subcategory": other.subcategory,
            "similarity_score": row.similarity_score,
            "text_similarity": row.text_similarity,
            "match_reasons": reasons,
            "status": row.status,
            "reviewed_by": row.reviewed_by,
            "reviewed_at": row.reviewed_at,
        })
    return results


def _get_suggestion_pair(db: Session, complaint: Complaint, suggestion_id: int) -> tuple[ComplaintDuplicateSuggestion, Complaint]:
    suggestion = db.query(ComplaintDuplicateSuggestion).filter(
        ComplaintDuplicateSuggestion.id == suggestion_id,
        or_(
            ComplaintDuplicateSuggestion.complaint_pk == complaint.id,
            ComplaintDuplicateSuggestion.candidate_complaint_pk == complaint.id,
        ),
    ).first()
    if suggestion is None:
        raise HTTPException(404, "Duplicate suggestion not found.")
    other_pk = suggestion.candidate_complaint_pk if suggestion.complaint_pk == complaint.id else suggestion.complaint_pk
    other = db.query(Complaint).filter(Complaint.id == other_pk).first()
    if other is None:
        raise HTTPException(404, "Related complaint not found.")
    return suggestion, other


def confirm_duplicate_suggestion(
    db: Session,
    complaint: Complaint,
    suggestion_id: int,
    actor_username: str,
    *,
    now: datetime | None = None,
) -> IncidentGroup:
    suggestion, other = _get_suggestion_pair(db, complaint, suggestion_id)
    if suggestion.status == "rejected":
        raise HTTPException(409, "Rejected duplicate suggestions cannot be confirmed.")
    if complaint.status == "Closed" or other.status == "Closed":
        raise HTTPException(409, "Closed complaints cannot be grouped.")
    if complaint.severity == "Critical" or other.severity == "Critical" or complaint.category == "Medical Assistance" or other.category == "Medical Assistance":
        raise HTTPException(409, "Critical and medical complaints must remain independent.")

    as_of = as_utc(now) or datetime.now(timezone.utc)
    group: IncidentGroup | None = None
    if complaint.incident_group_id is not None:
        group = db.query(IncidentGroup).filter(IncidentGroup.id == complaint.incident_group_id).first()
    if group is None and other.incident_group_id is not None:
        group = db.query(IncidentGroup).filter(IncidentGroup.id == other.incident_group_id).first()

    if group is None:
        anchor = other if (as_utc(other.created_at) or as_of) <= (as_utc(complaint.created_at) or as_of) else complaint
        train_norm = normalize_train_number(anchor.train_number) or None
        coach_norm = normalize_coach_number(anchor.coach_number) or None
        title = f"{anchor.category} ({anchor.subcategory}) — Train {train_norm or 'N/A'}"
        if coach_norm:
            title += f" / Coach {coach_norm}"
        group = IncidentGroup(
            incident_id="INC-" + as_of.strftime("%Y%m%d") + "-" + uuid4().hex[:8].upper(),
            primary_complaint_id=anchor.complaint_id,
            train_number_norm=train_norm,
            coach_number_norm=coach_norm,
            journey_date=anchor.journey_date,
            category=anchor.category,
            subcategory=anchor.subcategory,
            department=anchor.department,
            title=title[:200],
            status="Open",
            created_by=actor_username,
            created_at=as_of,
            updated_at=as_of,
        )
        db.add(group)
        db.flush()

    old_other_group_id = other.incident_group_id
    complaint.incident_group_id = group.id
    other.incident_group_id = group.id
    if old_other_group_id is not None and old_other_group_id != group.id:
        db.query(Complaint).filter(Complaint.incident_group_id == old_other_group_id).update(
            {"incident_group_id": group.id}, synchronize_session=False
        )

    members = db.query(Complaint).filter(Complaint.incident_group_id == group.id).all()
    group.status = "Resolved" if members and all(m.status in ("Resolved", "Closed") for m in members) else "Open"
    group.updated_at = as_of

    suggestion.status = "confirmed"
    suggestion.reviewed_by = actor_username
    suggestion.reviewed_at = as_of

    db.add(AuditLog(
        actor=actor_username,
        action="incident_group_confirmed",
        complaint_id=complaint.complaint_id,
        details=json.dumps({
            "incident_id": group.incident_id,
            "linked_complaint_id": other.complaint_id,
            "suggestion_id": suggestion.id,
        }),
        created_at=as_of,
    ))
    db.commit()
    db.refresh(group)
    return group


def reject_duplicate_suggestion(
    db: Session,
    complaint: Complaint,
    suggestion_id: int,
    actor_username: str,
    *,
    now: datetime | None = None,
) -> ComplaintDuplicateSuggestion:
    suggestion, other = _get_suggestion_pair(db, complaint, suggestion_id)
    if suggestion.status == "confirmed":
        raise HTTPException(409, "Confirmed incident groupings cannot be rejected.")
    as_of = as_utc(now) or datetime.now(timezone.utc)
    suggestion.status = "rejected"
    suggestion.reviewed_by = actor_username
    suggestion.reviewed_at = as_of
    db.add(AuditLog(
        actor=actor_username,
        action="duplicate_suggestion_rejected",
        complaint_id=complaint.complaint_id,
        details=json.dumps({"linked_complaint_id": other.complaint_id, "suggestion_id": suggestion.id}),
        created_at=as_of,
    ))
    db.commit()
    db.refresh(suggestion)
    return suggestion


def sync_incident_group_on_status_change(
    db: Session,
    complaint: Complaint,
    previous_status: str,
    new_status: str,
    actor_username: str,
    *,
    propagate: bool = True,
    now: datetime | None = None,
    resolution_note: str | None = None,
    shared_resolution_attachments: list[dict[str, Any]] | None = None,
) -> list[str]:
    """Propagate shared forward progress/resolution to linked complaints; keep reopen/close independent."""
    if complaint.incident_group_id is None:
        return []
    group = db.query(IncidentGroup).filter(IncidentGroup.id == complaint.incident_group_id).first()
    if group is None:
        return []

    as_of = as_utc(now) or datetime.now(timezone.utc)
    members = db.query(Complaint).filter(Complaint.incident_group_id == group.id).all()
    propagated_ids: list[str] = []

    is_reopen = previous_status == "Resolved" and new_status == "In Progress"
    if propagate and not is_reopen and new_status in ("Resolved", "In Progress"):
        for sibling in members:
            if sibling.id == complaint.id:
                continue
            if new_status == "Resolved" and sibling.status not in ("Resolved", "Closed"):
                prev = sibling.status
                sibling.status = "Resolved"
                sibling.human_reviewed = True
                sibling.updated_at = as_of
                sibling.resolution_cycle = (sibling.resolution_cycle or 0) + 1
                sibling_note = (
                    (resolution_note or "").strip()
                    or f"Resolved via linked incident {group.incident_id} ({complaint.complaint_id})."
                )
                sibling.resolution_note = sibling_note
                sibling.resolved_by = actor_username
                sibling.resolved_at = as_of
                sibling.passenger_confirmation_status = "pending"
                sibling.passenger_confirmed_at = None
                sibling.passenger_rejection_reason = None
                db.add(ComplaintResolutionRecord(
                    complaint_pk=sibling.id,
                    cycle=sibling.resolution_cycle,
                    resolved_by=actor_username,
                    resolution_note=sibling_note,
                    resolved_at=as_of,
                    confirmation_status="pending",
                    via_incident_id=group.incident_id,
                ))
                for item in shared_resolution_attachments or ():
                    if str(item["storage_path"]).startswith("vercel-blob:"):
                        continue
                    db.add(ComplaintAttachment(
                        complaint_pk=sibling.id,
                        filename=item["filename"],
                        media_type=item["media_type"],
                        content_type=item["content_type"],
                        size_bytes=item["size_bytes"],
                        storage_path=item["storage_path"],
                        attachment_kind="resolution",
                        uploaded_by=actor_username,
                        resolution_cycle=sibling.resolution_cycle,
                    ))
                db.add(ComplaintStatusHistory(
                    complaint_pk=sibling.id,
                    from_status=prev,
                    to_status="Resolved",
                    actor_username=actor_username,
                    note=f"Resolved via linked incident {group.incident_id} ({complaint.complaint_id}): {sibling_note}"[:240],
                    created_at=as_of,
                ))
                add_notification(
                    db,
                    sibling,
                    "resolved",
                    "Complaint resolved",
                    f"Complaint {sibling.complaint_id} was marked Resolved (shared incident {group.incident_id}). Please confirm or reject the resolution.",
                    passenger=True,
                )
                db.add(AuditLog(
                    actor=actor_username,
                    action="complaint_incident_resolution_propagated",
                    complaint_id=sibling.complaint_id,
                    details=json.dumps({"incident_id": group.incident_id, "source_complaint_id": complaint.complaint_id}),
                    created_at=as_of,
                ))
                propagated_ids.append(sibling.complaint_id)
            elif new_status == "In Progress" and sibling.status in ("Assigned", "Under Review", "Escalated"):
                prev = sibling.status
                sibling.status = "In Progress"
                sibling.human_reviewed = True
                sibling.updated_at = as_of
                db.add(ComplaintStatusHistory(
                    complaint_pk=sibling.id,
                    from_status=prev,
                    to_status="In Progress",
                    actor_username=actor_username,
                    note=f"Updated via linked incident {group.incident_id}.",
                    created_at=as_of,
                ))
                add_notification(
                    db,
                    sibling,
                    "updated",
                    "Complaint status updated",
                    f"Complaint {sibling.complaint_id} status: In Progress.",
                    passenger=True,
                )
                propagated_ids.append(sibling.complaint_id)

    group.status = "Resolved" if members and all(m.status in ("Resolved", "Closed") for m in members) else "Open"
    group.updated_at = as_of
    return propagated_ids
