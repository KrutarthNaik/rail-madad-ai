from datetime import datetime, timedelta, timezone

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Complaint, ComplaintDuplicateSuggestion, ComplaintStatusHistory, IncidentGroup, StaffUser
from app.services.sla import as_utc


def query_resolved_timestamps_by_complaint(db: Session) -> dict[int, datetime]:
    """Fetch latest resolved status timestamp per complaint for reuse across analytics and estimation."""
    return dict(
        db.query(ComplaintStatusHistory.complaint_pk, func.max(ComplaintStatusHistory.created_at))
        .filter(ComplaintStatusHistory.to_status == "Resolved")
        .group_by(ComplaintStatusHistory.complaint_pk)
        .all()
    )


def query_staff_workload_rows(db: Session, staff_username: str | None = None):
    """Fetch active unresolved complaint counts per configured staff account."""
    completed_statuses = ("Resolved", "Closed")
    workload_query = db.query(
        StaffUser.username, StaffUser.department, StaffUser.enabled, StaffUser.available,
        func.sum(case((Complaint.status.notin_(completed_statuses), 1), else_=0)).label("active_count"),
    ).outerjoin(Complaint, Complaint.assigned_to == StaffUser.username).filter(StaffUser.role == "staff")
    if staff_username:
        workload_query = workload_query.filter(StaffUser.username == staff_username)
    return workload_query.group_by(StaffUser.id).order_by(StaffUser.username).all()


def dashboard_metrics(
    db: Session,
    staff_username: str | None = None,
    as_of: datetime | None = None,
    overdue_days: int = 7,
) -> dict:
    """Calculate dashboard statistics from complaints, status history and feedback.

    Staff dashboards are scoped to the signed-in staff member's assignments. A
    complaint is overdue after seven days while it remains unresolved.
    """
    as_of = as_of or datetime.now(timezone.utc)
    base = db.query(Complaint)
    if staff_username:
        base = base.filter(Complaint.assigned_to == staff_username)
    completed_statuses = ("Resolved", "Closed")
    active_query = base.filter(Complaint.status.notin_(completed_statuses))
    total = base.count()
    pending = base.filter(Complaint.status.in_(("Submitted", "Under Review"))).count()
    assigned = base.filter(Complaint.status == "Assigned").count()
    in_progress = base.filter(Complaint.status == "In Progress").count()
    resolved = base.filter(Complaint.status.in_(completed_statuses)).count()
    critical = active_query.filter(Complaint.severity == "Critical").count()
    overdue = active_query.filter(Complaint.created_at < as_of - timedelta(days=overdue_days)).count()
    categories = base.with_entities(Complaint.category, func.count(Complaint.id)).group_by(Complaint.category).all()
    departments = base.with_entities(Complaint.department, func.count(Complaint.id)).group_by(Complaint.department).all()
    severities = base.with_entities(Complaint.severity, func.count(Complaint.id)).group_by(Complaint.severity).all()
    feedback = base.with_entities(Complaint.feedback_sentiment, func.count(Complaint.id)).filter(Complaint.feedback_sentiment.isnot(None)).group_by(Complaint.feedback_sentiment).all()
    feedback_counts = dict(feedback)
    feedback_count = sum(feedback_counts.values())
    resolved_at_by_id = query_resolved_timestamps_by_complaint(db)
    completed_rows = base.filter(Complaint.status.in_(completed_statuses)).all()
    durations = []
    for complaint in completed_rows:
        resolved_at = resolved_at_by_id.get(complaint.id) or complaint.updated_at
        if resolved_at and complaint.created_at:
            start = complaint.created_at
            if start.tzinfo and not resolved_at.tzinfo:
                start = start.replace(tzinfo=None)
            elif resolved_at.tzinfo and not start.tzinfo:
                resolved_at = resolved_at.replace(tzinfo=None)
            durations.append(max(0.0, (resolved_at - start).total_seconds() / 3600))
    average_resolution_hours = round(sum(durations) / len(durations), 1) if durations else None
    recurring_query = base.with_entities(
        Complaint.train_number, Complaint.coach_number, Complaint.category,
        func.count(Complaint.id).label("count"),
    ).filter((Complaint.train_number.isnot(None)) | (Complaint.coach_number.isnot(None)))
    recurring = recurring_query.group_by(Complaint.train_number, Complaint.coach_number, Complaint.category).having(func.count(Complaint.id) >= 2).order_by(func.count(Complaint.id).desc()).limit(10).all()
    staff_workload = query_staff_workload_rows(db, staff_username=staff_username)
    settings = get_settings()
    from app.services.estimation import summarize_valid_samples
    from app.services.maintenance import build_maintenance_intelligence
    resolution_estimate_metrics = summarize_valid_samples(
        completed_rows,
        resolved_at_by_id,
        now=as_of,
        min_samples=settings.eta_min_samples,
        min_duration_minutes=settings.eta_min_duration_minutes,
        max_duration_days=settings.eta_max_duration_days,
    )
    maintenance_intelligence = build_maintenance_intelligence(
        db,
        staff_username=staff_username,
        as_of=as_of,
    )
    review_threshold = settings.ai_review_threshold
    low_conf_filter = Complaint.human_reviewed.is_(False) & (
        Complaint.manual_review_required.is_(True) | (Complaint.ai_confidence < review_threshold)
    )
    human_reviewed_count = base.filter(Complaint.human_reviewed.is_(True)).count()
    corrected_rows = base.filter(Complaint.ai_corrected.is_(True)).all()
    corrected_count = len(corrected_rows)
    low_conf_unreviewed = base.filter(low_conf_filter).count()
    review_queue_total = base.filter(or_(low_conf_filter, Complaint.ai_corrected.is_(True))).count()
    field_changes = {"Category": 0, "Subcategory": 0, "Severity": 0, "Department": 0}
    orig_cat_counts: dict[str, int] = {}
    for item in corrected_rows:
        orig_cat = item.ai_predicted_category or item.category
        orig_sub = item.ai_predicted_subcategory or item.subcategory
        orig_sev = item.ai_predicted_severity or item.severity
        orig_dept = item.ai_predicted_department or item.department
        if orig_cat != item.category:
            field_changes["Category"] += 1
        if orig_sub != item.subcategory:
            field_changes["Subcategory"] += 1
        if orig_sev != item.severity:
            field_changes["Severity"] += 1
        if orig_dept != item.department:
            field_changes["Department"] += 1
        orig_cat_counts[orig_cat] = orig_cat_counts.get(orig_cat, 0) + 1
    as_of_utc = as_utc(as_of)
    sla_overdue_count = sum(
        1
        for item in active_query.filter(Complaint.sla_deadline.isnot(None)).all()
        if (dl := as_utc(item.sla_deadline)) is not None and dl <= as_of_utc
    )
    sla_auto_escalated_count = base.filter(Complaint.sla_escalated_at.isnot(None)).count()
    if staff_username:
        staff_complaint_rows = base.with_entities(Complaint.id, Complaint.incident_group_id).all()
        staff_pks = {row[0] for row in staff_complaint_rows}
        staff_group_ids = {row[1] for row in staff_complaint_rows if row[1] is not None}
        incident_groups = (
            db.query(IncidentGroup)
            .filter(IncidentGroup.id.in_(staff_group_ids))
            .order_by(IncidentGroup.updated_at.desc())
            .all()
            if staff_group_ids
            else []
        )
        if staff_pks:
            dup_scope = or_(
                ComplaintDuplicateSuggestion.complaint_pk.in_(staff_pks),
                ComplaintDuplicateSuggestion.candidate_complaint_pk.in_(staff_pks),
            )
            pending_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "pending", dup_scope).count()
            confirmed_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "confirmed", dup_scope).count()
            rejected_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "rejected", dup_scope).count()
        else:
            pending_dup_count = confirmed_dup_count = rejected_dup_count = 0
        group_members_query = db.query(Complaint).filter(Complaint.id.in_(staff_pks), Complaint.incident_group_id.isnot(None)) if staff_pks else None
    else:
        incident_groups = db.query(IncidentGroup).order_by(IncidentGroup.updated_at.desc()).all()
        pending_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "pending").count()
        confirmed_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "confirmed").count()
        rejected_dup_count = db.query(ComplaintDuplicateSuggestion).filter(ComplaintDuplicateSuggestion.status == "rejected").count()
        group_members_query = db.query(Complaint).filter(Complaint.incident_group_id.isnot(None))

    grouped_complaints_count = base.filter(Complaint.incident_group_id.isnot(None)).count()
    top_incidents = []
    if incident_groups and group_members_query is not None:
        group_members = group_members_query.all()
        by_group: dict[int, list[Complaint]] = {}
        for m in group_members:
            if m.incident_group_id is not None:
                by_group.setdefault(m.incident_group_id, []).append(m)
        for grp in incident_groups:
            members = by_group.get(grp.id, [])
            if not members:
                continue
            reg_pax = {m.passenger_user_id for m in members if m.passenger_user_id is not None}
            anon_pax = sum(1 for m in members if m.passenger_user_id is None)
            top_incidents.append({
                "incident_id": grp.incident_id,
                "title": grp.title,
                "category": grp.category,
                "department": grp.department,
                "train_number": grp.train_number_norm or "—",
                "coach_number": grp.coach_number_norm or "—",
                "status": grp.status,
                "complaint_count": len(members),
                "affected_passengers": max(1, len(reg_pax) + anon_pax),
            })
        top_incidents.sort(key=lambda item: (item["status"] != "Open", -item["complaint_count"]))
    unassigned_complaints = active_query.filter(Complaint.assigned_to.is_(None)).count()
    reopened_complaints = base.filter(Complaint.reopen_count > 0).count()
    trend_end = as_utc(as_of).date()
    trend_start = trend_end - timedelta(days=13)
    trend_counts: dict[str, int] = {}
    recent_rows = base.with_entities(Complaint.created_at).filter(
        Complaint.created_at >= datetime.combine(trend_start, datetime.min.time())
    ).all()
    for (created_dt,) in recent_rows:
        if created_dt is None:
            continue
        day_key = as_utc(created_dt).date().isoformat()
        trend_counts[day_key] = trend_counts.get(day_key, 0) + 1
    daily_trend = []
    for offset in range(14):
        day = trend_start + timedelta(days=offset)
        day_key = day.isoformat()
        daily_trend.append({
            "date": day_key,
            "label": day.strftime("%d %b"),
            "count": trend_counts.get(day_key, 0),
        })
    return {
        "total_complaints": total,
        "open_complaints": active_query.count(),
        "pending_complaints": pending,
        "assigned_complaints": assigned,
        "in_progress_complaints": in_progress,
        "resolved_complaints": resolved,
        "critical_complaints": critical,
        "unassigned_complaints": unassigned_complaints,
        "reopened_complaints": reopened_complaints,
        "overdue_complaints": overdue,
        "sla_overdue_complaints": sla_overdue_count,
        "overdue_days": overdue_days,
        "average_resolution_hours": average_resolution_hours,
        "resolution_rate_percent": round((resolved / total) * 100, 1) if total else 0,
        "daily_trend": daily_trend,
        "category_breakdown": [{"label": k, "count": v} for k, v in categories],
        "department_breakdown": [{"label": k, "count": v} for k, v in departments],
        "severity_breakdown": [{"label": k, "count": v} for k, v in severities],
        "feedback_sentiment": [{"label": k, "count": v} for k, v in feedback],
        "feedback_count": feedback_count,
        "satisfaction_percent": round(feedback_counts.get("Positive", 0) / feedback_count * 100, 1) if feedback_count else None,
        "staff_workload": [{"username": row.username, "department": row.department, "enabled": row.enabled, "available": row.available, "active_complaints": int(row.active_count or 0)} for row in staff_workload],
        "recurring_patterns": [
            {"train_number": t or "Not provided", "coach_number": c or "Not provided", "category": cat, "complaint_count": n,
             "recommendation": f"Review recurring {cat.lower()} complaints and consider a preventive inspection."}
            for t, c, cat, n in recurring
        ],
        "ai_review_metrics": {
            "human_reviewed_complaints": human_reviewed_count,
            "corrected_complaints": corrected_count,
            "low_confidence_unreviewed": low_conf_unreviewed,
            "review_queue_total": review_queue_total,
            "correction_rate_percent": round((corrected_count / human_reviewed_count) * 100, 1) if human_reviewed_count else 0.0,
            "agreement_rate_percent": round(((human_reviewed_count - corrected_count) / human_reviewed_count) * 100, 1) if human_reviewed_count else None,
            "field_change_breakdown": [{"label": k, "count": v} for k, v in field_changes.items() if v > 0],
            "corrections_by_original_category": [{"label": k, "count": v} for k, v in sorted(orig_cat_counts.items())],
        },
        "sla_metrics": {
            "overdue_complaints": sla_overdue_count,
            "auto_escalated_complaints": sla_auto_escalated_count,
        },
        "resolution_estimate_metrics": resolution_estimate_metrics,
        "maintenance_intelligence": maintenance_intelligence,
        "incident_metrics": {
            "total_incident_groups": len(incident_groups),
            "active_incident_groups": sum(1 for g in incident_groups if g.status == "Open"),
            "grouped_complaints": grouped_complaints_count,
            "pending_duplicate_suggestions": pending_dup_count,
            "confirmed_duplicate_suggestions": confirmed_dup_count,
            "rejected_duplicate_suggestions": rejected_dup_count,
            "top_incidents": top_incidents[:10],
        },
        "note": "Metrics are calculated from this prototype database, not official Rail Madad data.",
    }


def sentiment_of(text: str) -> str:
    positive = ["good", "great", "thank", "satisfied", "quick", "excellent", "helpful", "resolved", "happy"]
    negative = ["bad", "poor", "angry", "delay", "late", "not resolved", "unhappy", "rude", "worst", "ignored"]
    value = (text or "").lower()
    p = sum(word in value for word in positive)
    n = sum(word in value for word in negative)
    if p > n:
        return "Positive"
    if n > p:
        return "Negative"
    return "Neutral"
