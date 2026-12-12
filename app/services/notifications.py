"""Persistent in-app notifications and replaceable outbound provider interfaces.

No email or SMS provider is configured by default, so these interfaces never send
external messages unless an application explicitly supplies an implementation.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from sqlalchemy.orm import Session

from app.models import Complaint, InAppNotification, StaffUser


class EmailProvider(Protocol):
    def send(self, recipient: str, subject: str, body: str) -> None: ...


class SMSProvider(Protocol):
    def send(self, recipient: str, body: str) -> None: ...


@dataclass
class NotificationProviders:
    """Inject approved email/SMS adapters here after credentials are configured."""

    email: EmailProvider | None = None
    sms: SMSProvider | None = None


def add_notification(
    db: Session,
    complaint: Complaint,
    event: str,
    title: str,
    message: str,
    *,
    passenger: bool = False,
    staff_username: str | None = None,
) -> None:
    if passenger and complaint.passenger_user_id is not None:
        db.add(InAppNotification(
            recipient_type="passenger",
            passenger_user_id=complaint.passenger_user_id,
            complaint_pk=complaint.id,
            complaint_id=complaint.complaint_id,
            event=event,
            title=title,
            message=message,
        ))
    if staff_username:
        db.add(InAppNotification(
            recipient_type="staff",
            staff_username=staff_username,
            complaint_pk=complaint.id,
            complaint_id=complaint.complaint_id,
            event=event,
            title=title,
            message=message,
        ))


def notify_staff_of_escalation(db: Session, complaint: Complaint) -> None:
    users = db.query(StaffUser).filter(
        StaffUser.enabled.is_(True), StaffUser.role.in_(("admin", "staff")),
    ).all()
    for user in users:
        add_notification(
            db, complaint, "escalated", "Complaint escalated",
            f"Complaint {complaint.complaint_id} was escalated for review.",
            staff_username=user.username,
        )


def notify_sla_escalation(
    db: Session,
    complaint: Complaint,
    reason: str,
    *,
    created_at: datetime | None = None,
) -> list[str]:
    """Notify assigned staff and enabled admins once for an SLA breach."""
    admins = db.query(StaffUser.username).filter(
        StaffUser.enabled.is_(True),
        StaffUser.role == "admin",
    ).all()
    targets: set[str] = {row[0] for row in admins if row[0]}
    if complaint.assigned_to:
        assigned_active = db.query(StaffUser.username).filter(
            StaffUser.username == complaint.assigned_to,
            StaffUser.enabled.is_(True),
        ).first()
        if assigned_active:
            targets.add(assigned_active[0])

    if not targets:
        return []

    already_notified = {
        row[0]
        for row in db.query(InAppNotification.staff_username).filter(
            InAppNotification.complaint_pk == complaint.id,
            InAppNotification.event == "sla_escalated",
            InAppNotification.recipient_type == "staff",
            InAppNotification.staff_username.isnot(None),
        ).all()
    }

    newly_notified: list[str] = []
    message = (
        f"Complaint {complaint.complaint_id} ({complaint.severity}) exceeded its SLA target "
        f"and was automatically escalated."
    )
    for username in sorted(targets - already_notified):
        kwargs = {
            "recipient_type": "staff",
            "staff_username": username,
            "complaint_pk": complaint.id,
            "complaint_id": complaint.complaint_id,
            "event": "sla_escalated",
            "title": "SLA deadline exceeded",
            "message": message[:300],
        }
        if created_at is not None:
            kwargs["created_at"] = created_at
        db.add(InAppNotification(**kwargs))
        newly_notified.append(username)
    return newly_notified
