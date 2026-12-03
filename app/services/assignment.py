"""Deterministic workload-aware assignment using configured staff records."""

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Complaint, StaffUser

FINAL_STATUSES = ("Resolved", "Closed")


def choose_staff(db: Session, department: str) -> StaffUser | None:
    eligible = db.query(StaffUser).filter(
        StaffUser.role == "staff",
        StaffUser.enabled.is_(True),
        StaffUser.available.is_(True),
        StaffUser.department == department,
    ).order_by(StaffUser.username.asc()).all()
    if not eligible:
        return None
    usernames = [user.username for user in eligible]
    workloads = dict(db.query(Complaint.assigned_to, func.count(Complaint.id))
                     .filter(Complaint.assigned_to.in_(usernames), Complaint.status.notin_(FINAL_STATUSES))
                     .group_by(Complaint.assigned_to).all())
    return min(eligible, key=lambda user: (workloads.get(user.username, 0), user.username))
