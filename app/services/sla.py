"""Severity-based SLA target calculation and idempotent automatic escalation."""

from datetime import datetime, timedelta, timezone
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditLog, Complaint, ComplaintStatusHistory, SLAPolicy
from app.services.notifications import notify_sla_escalation

SLA_SEVERITIES = ("Critical", "High", "Medium", "Low")
SLA_DISCLAIMER = "Prototype demonstration targets only — not official Indian Railways response guarantees."
COMPLETED_STATUSES = ("Resolved", "Closed")


def as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def default_sla_minutes() -> dict[str, int]:
    settings = get_settings()
    return {
        "Critical": max(1, int(settings.sla_critical_minutes)),
        "High": max(1, int(settings.sla_high_minutes)),
        "Medium": max(1, int(settings.sla_medium_minutes)),
        "Low": max(1, int(settings.sla_low_minutes)),
    }


def get_sla_policy(db: Session) -> dict[str, int]:
    policy = default_sla_minutes()
    for row in db.query(SLAPolicy).all():
        if row.severity in policy and row.deadline_minutes >= 1:
            policy[row.severity] = int(row.deadline_minutes)
    return policy


def update_sla_policy(
    db: Session,
    policy_minutes: dict[str, int],
    actor_username: str,
    *,
    now: datetime | None = None,
) -> dict[str, int]:
    as_of = as_utc(now) or datetime.now(timezone.utc)
    cleaned: dict[str, int] = {}
    for severity in SLA_SEVERITIES:
        raw = policy_minutes.get(severity)
        if raw is None or int(raw) < 1 or int(raw) > 43200:
            raise HTTPException(422, f"{severity} SLA deadline must be between 1 and 43200 minutes.")
        cleaned[severity] = int(raw)

    existing = {row.severity: row for row in db.query(SLAPolicy).all()}
    for severity, minutes in cleaned.items():
        row = existing.get(severity)
        if row is None:
            db.add(SLAPolicy(
                severity=severity,
                deadline_minutes=minutes,
                updated_by=actor_username,
                updated_at=as_of,
            ))
        else:
            row.deadline_minutes = minutes
            row.updated_by = actor_username
            row.updated_at = as_of

    db.add(AuditLog(
        actor=actor_username,
        action="sla_policy_updated",
        details=json.dumps(cleaned),
        created_at=as_of,
    ))
    db.commit()
    return get_sla_policy(db)


def calculate_sla_deadline(base_time: datetime, severity: str, policy: dict[str, int]) -> datetime:
    start = as_utc(base_time) or datetime.now(timezone.utc)
    minutes = int(policy.get(severity, policy.get("Medium", 240)))
    return start + timedelta(minutes=minutes)


def compute_sla_fields(complaint: Complaint, *, now: datetime | None = None) -> dict[str, Any]:
    as_of = as_utc(now) or datetime.now(timezone.utc)
    deadline = as_utc(complaint.sla_deadline)
    escalated_at = as_utc(complaint.sla_escalated_at)

    if complaint.status in COMPLETED_STATUSES:
        return {
            "sla_deadline": deadline,
            "sla_remaining_seconds": None,
            "sla_overdue": False,
            "sla_status": "completed",
            "sla_escalated_at": escalated_at,
            "sla_escalation_reason": complaint.sla_escalation_reason,
        }

    if deadline is None:
        return {
            "sla_deadline": None,
            "sla_remaining_seconds": None,
            "sla_overdue": False,
            "sla_status": "not_set",
            "sla_escalated_at": escalated_at,
            "sla_escalation_reason": complaint.sla_escalation_reason,
        }

    remaining = int((deadline - as_of).total_seconds())
    overdue = remaining <= 0
    created_at = as_utc(complaint.created_at)
    if created_at is not None:
        total_window = max(60, int((deadline - created_at).total_seconds()))
        soon_cutoff = min(900, max(180, total_window // 4))
    else:
        soon_cutoff = 300

    sla_status = "overdue" if overdue else ("due_soon" if remaining <= soon_cutoff else "on_track")
    return {
        "sla_deadline": deadline,
        "sla_remaining_seconds": remaining,
        "sla_overdue": overdue,
        "sla_status": sla_status,
        "sla_escalated_at": escalated_at,
        "sla_escalation_reason": complaint.sla_escalation_reason,
    }


def run_sla_escalations(
    db: Session,
    *,
    now: datetime | None = None,
    actor: str = "sla_monitor",
) -> dict[str, Any]:
    """Escalate active complaints whose SLA deadline expired without creating duplicates."""
    as_of = as_utc(now) or datetime.now(timezone.utc)
    candidates = db.query(Complaint).filter(
        Complaint.status.notin_(("Resolved", "Closed", "Escalated")),
        Complaint.sla_deadline.isnot(None),
        Complaint.sla_escalated_at.is_(None),
    ).order_by(Complaint.priority_score.desc(), Complaint.sla_deadline.asc()).all()

    escalated_ids: list[str] = []
    notifications_created = 0

    for complaint in candidates:
        deadline = as_utc(complaint.sla_deadline)
        if deadline is None or deadline > as_of:
            continue
        previous_status = complaint.status
        reason = (
            f"Automatic SLA escalation: {complaint.severity} target expired at "
            f"{deadline.strftime('%Y-%m-%d %H:%M UTC')} (was {previous_status})."
        )[:240]

        complaint.status = "Escalated"
        complaint.sla_escalated_at = as_of
        complaint.sla_escalation_reason = reason
        complaint.updated_at = as_of

        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id,
            from_status=previous_status,
            to_status="Escalated",
            actor_username=actor,
            note=reason,
            created_at=as_of,
        ))
        notified = notify_sla_escalation(db, complaint, reason, created_at=as_of)
        notifications_created += len(notified)
        db.add(AuditLog(
            actor=actor,
            action="complaint_sla_escalated",
            complaint_id=complaint.complaint_id,
            details=json.dumps({
                "from_status": previous_status,
                "to_status": "Escalated",
                "severity": complaint.severity,
                "sla_deadline": deadline.isoformat(),
                "reason": reason,
                "notified": notified,
            }),
            created_at=as_of,
        ))
        escalated_ids.append(complaint.complaint_id)

    if escalated_ids:
        db.commit()

    return {
        "checked_at": as_of.isoformat(),
        "checked_count": len(candidates),
        "escalated_count": len(escalated_ids),
        "escalated_complaint_ids": escalated_ids,
        "notifications_created": notifications_created,
    }
