"""Rule-based proactive maintenance intelligence built on recurring complaint analytics."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
from typing import Any

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import AuditLog, Complaint, IncidentGroup, MaintenanceRecommendationAction
from app.services.duplicates import normalize_coach_number, normalize_train_number
from app.services.sla import as_utc

MAINTENANCE_METHODOLOGY = "rule_based_maintenance_intelligence"
MAINTENANCE_METHODOLOGY_LABEL = (
    "Rule-based maintenance intelligence (heuristic aggregation — not trained predictive maintenance)"
)
MAINTENANCE_DISCLAIMER = (
    "Rule-based maintenance intelligence derived from prototype complaint history and incident grouping — "
    "not trained predictive maintenance, sensor telemetry, or official railway maintenance schedules."
)
MAINTENANCE_CATEGORIES = {
    "Cleanliness": "Cleanliness & Sanitation",
    "Electrical": "Electrical & HVAC",
    "Water Supply": "Water Supply & Plumbing",
    "Coach Maintenance": "Mechanical & Structural",
}
SEVERITY_WEIGHTS = {"Critical": 35, "High": 26, "Medium": 16, "Low": 8}
SEVERITY_RANK = {"Critical": 4, "High": 3, "Medium": 2, "Low": 1}


def build_inspection_recommendation(category: str, top_subcategory: str | None, coach_key: str) -> str:
    """Return a concise, category-specific depot inspection action."""
    sub = (top_subcategory or "").lower()
    target = f"coach {coach_key}" if coach_key and coach_key != "UNSPECIFIED" else "the affected coach"

    if category == "Cleanliness":
        if any(term in sub for term in ("toilet", "washroom", "bathroom", "sanit")):
            return f"Schedule deep toilet sanitization, drain trap clearing, and odour-control servicing in {target}."
        if any(term in sub for term in ("garbage", "waste", "bin")):
            return f"Inspect waste-bin capacity, doorway disposal clearance, and en-route housekeeping turnaround in {target}."
        return f"Audit coach housekeeping checklist compliance and schedule intensive floor/pest cleaning for {target}."

    if category == "Electrical":
        if any(term in sub for term in ("smoke", "wire", "hazard", "spark", "short")):
            return f"Prioritize urgent electrical insulation, junction-box, and circuit-breaker safety inspection in {target}."
        if any(term in sub for term in ("ac", "air", "cool")):
            return f"Inspect HVAC blower, refrigerant pressure, thermostat relay, and coach roof-mounted AC unit in {target}."
        return f"Test light fixtures, carriage fans, 110V/USB charging sockets, and distribution fuse panel in {target}."

    if category == "Water Supply":
        if "drink" in sub:
            return f"Check potable drinking-water tank filling, filtration cartridge, and dispenser valves in {target}."
        if "tap" in sub:
            return f"Inspect washroom push-taps, overhead tank isolation valves, and pressure regulators in {target}."
        return f"Verify carriage overhead water tank level, feed pipe joints, and pump valve operation in {target}."

    if category == "Coach Maintenance":
        if any(term in sub for term in ("door", "window")):
            return f"Perform mechanical hinge, sliding-door latch, lock catch, and window shutter alignment check in {target}."
        if "leak" in sub:
            return f"Inspect roof sealing strips, window gaskets, and plumbing joints for water ingress in {target}."
        return f"Inspect berth brackets, seat frames, chains, and interior structural fittings in {target}."

    return f"Inspect recurring {category.lower()} subsystem faults in {target}."


def _distinct_passenger_count(complaints: list[Complaint]) -> int:
    registered_ids = {c.passenger_user_id for c in complaints if c.passenger_user_id is not None}
    anonymous_count = sum(1 for c in complaints if c.passenger_user_id is None)
    return max(1, len(registered_ids) + anonymous_count) if complaints else 0


def _score_bucket(
    bucket_complaints: list[Complaint],
    incident_id_map: dict[int, str],
    *,
    now: datetime,
) -> dict[str, Any]:
    units: dict[str, list[Complaint]] = {}
    for item in bucket_complaints:
        unit_key = f"INC:{item.incident_group_id}" if item.incident_group_id is not None else f"CMP:{item.id}"
        units.setdefault(unit_key, []).append(item)

    incident_units: list[dict[str, Any]] = []
    for unit_key, members in units.items():
        peak_sev = max((m.severity for m in members), key=lambda s: SEVERITY_RANK.get(s, 0))
        occ_dates = [m.journey_date or as_utc(m.created_at).date() for m in members if m.created_at is not None]
        incident_units.append({
            "unit_key": unit_key,
            "members": members,
            "peak_severity": peak_sev,
            "date": min(occ_dates) if occ_dates else now.date(),
            "unresolved": any(m.status not in ("Resolved", "Closed") for m in members),
        })

    incident_count = len(incident_units)
    complaint_count = len(bucket_complaints)
    affected_passengers = _distinct_passenger_count(bucket_complaints)
    grouped_duplicates = sum(1 for c in bucket_complaints if c.incident_group_id is not None)

    # Frequency (0..40): distinct incidents dominate; extra affected passengers add secondary weight.
    inc_pts = min(35.0, incident_count * 10.0)
    pax_pts = min(5.0, max(0, affected_passengers - incident_count) * 2.0)
    frequency_score = round(inc_pts + pax_pts, 1)

    # Severity (0..35): weighted mix of peak and mean incident severity.
    sev_weights = [float(SEVERITY_WEIGHTS.get(u["peak_severity"], 16)) for u in incident_units]
    severity_score = round(min(35.0, 0.65 * max(sev_weights) + 0.35 * (sum(sev_weights) / len(sev_weights))), 1)

    # Recurrence (0..25): multi-date spread + recency + unresolved/reopened/escalated persistence.
    distinct_dates = len({u["date"] for u in incident_units})
    spread_pts = 12 if distinct_dates >= 3 else (8 if distinct_dates == 2 else 4)
    latest_dt = max(as_utc(c.created_at) for c in bucket_complaints if c.created_at is not None)
    earliest_dt = min(as_utc(c.created_at) for c in bucket_complaints if c.created_at is not None)
    age_days = max(0.0, (now - latest_dt).total_seconds() / 86400.0)
    recency_pts = 8 if age_days <= 3 else (5 if age_days <= 7 else 2)
    unresolved_incidents = sum(1 for u in incident_units if u["unresolved"])
    reopened_count = sum(1 for c in bucket_complaints if (c.reopen_count or 0) > 0)
    escalated_count = sum(1 for c in bucket_complaints if c.sla_escalated_at is not None or c.status == "Escalated")
    persistence_pts = min(5, (3 if unresolved_incidents > 0 else 0) + (2 if (reopened_count > 0 or escalated_count > 0) else 0))
    recurrence_score = float(min(25, spread_pts + recency_pts + persistence_pts))

    risk_score = min(100, round(frequency_score + severity_score + recurrence_score))
    risk_level = (
        "Critical" if risk_score >= 75 else
        "High" if risk_score >= 55 else
        "Medium" if risk_score >= 35 else
        "Low"
    )

    peak_severity = max((u["peak_severity"] for u in incident_units), key=lambda s: SEVERITY_RANK.get(s, 0))
    sub_counts = Counter((c.subcategory or "General") for c in bucket_complaints)
    top_subcategories = [{"subcategory": sub, "count": cnt} for sub, cnt in sub_counts.most_common(3)]
    top_subcategory = top_subcategories[0]["subcategory"] if top_subcategories else None

    sorted_recent = sorted(
        bucket_complaints,
        key=lambda c: (as_utc(c.created_at) or now, c.id),
        reverse=True,
    )
    incident_group_ids = sorted({
        incident_id_map[c.incident_group_id]
        for c in bucket_complaints
        if c.incident_group_id is not None and c.incident_group_id in incident_id_map
    })
    evidence_samples = [
        {
            "complaint_id": item.complaint_id,
            "subcategory": item.subcategory,
            "severity": item.severity,
            "status": item.status,
            "incident_id": incident_id_map.get(item.incident_group_id) if item.incident_group_id else None,
            "reported_at": (as_utc(item.created_at) or now).isoformat(),
        }
        for item in sorted_recent[:3]
    ]

    risk_factors = [
        f"{incident_count} distinct incident{'s' if incident_count != 1 else ''} "
        f"across {affected_passengers} affected passenger{'s' if affected_passengers != 1 else ''}"
        + (f" ({complaint_count} total reports incl. grouped duplicates)" if complaint_count > incident_count else ""),
        f"Peak incident severity: {peak_severity}",
        f"Observed across {distinct_dates} distinct occurrence date{'s' if distinct_dates != 1 else ''}",
    ]
    if unresolved_incidents:
        risk_factors.append(f"{unresolved_incidents} incident{'s' if unresolved_incidents != 1 else ''} still active")
    if reopened_count or escalated_count:
        risk_factors.append(f"Escalated ({escalated_count}) / reopened ({reopened_count}) recurrence")

    return {
        "incident_units": incident_units,
        "incident_count": incident_count,
        "complaint_count": complaint_count,
        "affected_passengers": affected_passengers,
        "grouped_duplicate_complaints": grouped_duplicates,
        "unresolved_incidents": unresolved_incidents,
        "distinct_occurrence_dates": distinct_dates,
        "peak_severity": peak_severity,
        "risk_score": risk_score,
        "risk_level": risk_level,
        "score_breakdown": {
            "frequency_score": frequency_score,
            "severity_score": severity_score,
            "recurrence_score": recurrence_score,
        },
        "risk_factors": risk_factors,
        "top_subcategories": top_subcategories,
        "top_subcategory": top_subcategory,
        "recent_complaint_ids": [item.complaint_id for item in sorted_recent[:5]],
        "incident_group_ids": incident_group_ids,
        "first_reported_at": earliest_dt.isoformat(),
        "last_reported_at": latest_dt.isoformat(),
        "evidence_samples": evidence_samples,
    }


def _collect_filtered_complaints(
    db: Session,
    *,
    cutoff: datetime,
    now: datetime,
    staff_username: str | None = None,
) -> list[tuple[Complaint, str, str]]:
    query = db.query(Complaint).filter(Complaint.category.in_(tuple(MAINTENANCE_CATEGORIES.keys())))
    if staff_username:
        query = query.filter(Complaint.assigned_to == staff_username)
    future_limit = now + timedelta(minutes=1)
    collected: list[tuple[Complaint, str, str]] = []
    for item in query.all():
        created = as_utc(item.created_at)
        if created is None or created < cutoff or created > future_limit:
            continue
        if item.severity not in SEVERITY_WEIGHTS:
            continue
        train_norm = normalize_train_number(item.train_number)
        coach_norm = normalize_coach_number(item.coach_number)
        if not train_norm and not coach_norm:
            continue
        collected.append((item, train_norm or "UNSPECIFIED", coach_norm or "UNSPECIFIED"))
    return collected


def build_maintenance_intelligence(
    db: Session,
    *,
    staff_username: str | None = None,
    as_of: datetime | None = None,
    window_days: int | None = None,
    min_incidents: int | None = None,
    coach_flag_incidents: int | None = None,
    include_dismissed: bool = True,
) -> dict[str, Any]:
    """Aggregate de-duplicated recurring issues and compute rule-based inspection risk scores."""
    now = as_utc(as_of) or datetime.now(timezone.utc)
    settings = get_settings()
    days = max(1, min(365, int(window_days if window_days is not None else settings.maintenance_window_days)))
    min_inc = max(2, int(min_incidents if min_incidents is not None else settings.maintenance_min_incidents))
    coach_flag_inc = max(
        2,
        int(coach_flag_incidents if coach_flag_incidents is not None else settings.maintenance_coach_flag_incidents),
    )
    cutoff = now - timedelta(days=days)

    filtered = _collect_filtered_complaints(db, cutoff=cutoff, now=now, staff_username=staff_username)
    group_ids = {c.incident_group_id for c, _, _ in filtered if c.incident_group_id is not None}
    incident_id_map: dict[int, str] = {}
    if group_ids:
        incident_id_map = {
            row.id: row.incident_id
            for row in db.query(IncidentGroup).filter(IncidentGroup.id.in_(group_ids)).all()
        }

    buckets: dict[tuple[str, str, str], list[Complaint]] = {}
    coach_buckets: dict[tuple[str, str], list[Complaint]] = {}
    for complaint, train_key, coach_key in filtered:
        buckets.setdefault((train_key, coach_key, complaint.category), []).append(complaint)
        if coach_key != "UNSPECIFIED":
            coach_buckets.setdefault((train_key, coach_key), []).append(complaint)

    actions_by_key = {
        row.recommendation_key: row
        for row in db.query(MaintenanceRecommendationAction).all()
    }

    recommendations: list[dict[str, Any]] = []
    coach_category_scores: dict[tuple[str, str], list[dict[str, Any]]] = {}

    for (train_key, coach_key, category), bucket_complaints in buckets.items():
        scored = _score_bucket(bucket_complaints, incident_id_map, now=now)
        if scored["incident_count"] < min_inc:
            continue

        rec_key = f"{train_key}:{coach_key}:{category}"
        action = actions_by_key.get(rec_key)
        review_status = action.status if action else "open"
        retriggered = bool(
            action is not None
            and action.status == "dismissed"
            and scored["incident_count"] > int(action.incident_count_at_action or 0)
        )
        if coach_key != "UNSPECIFIED":
            coach_category_scores.setdefault((train_key, coach_key), []).append({
                "category": category,
                "risk_score": scored["risk_score"],
                "incident_count": scored["incident_count"],
                "review_status": review_status,
            })

        if not include_dismissed and review_status == "dismissed" and not retriggered:
            continue

        recommendations.append({
            "recommendation_key": rec_key,
            "train_number": train_key,
            "coach_number": coach_key,
            "category": category,
            "problem_type": MAINTENANCE_CATEGORIES[category],
            "incident_count": scored["incident_count"],
            "complaint_count": scored["complaint_count"],
            "affected_passengers": scored["affected_passengers"],
            "grouped_duplicate_complaints": scored["grouped_duplicate_complaints"],
            "unresolved_incidents": scored["unresolved_incidents"],
            "distinct_occurrence_dates": scored["distinct_occurrence_dates"],
            "peak_severity": scored["peak_severity"],
            "risk_score": scored["risk_score"],
            "risk_level": scored["risk_level"],
            "score_breakdown": scored["score_breakdown"],
            "risk_factors": scored["risk_factors"],
            "recommendation": build_inspection_recommendation(category, scored["top_subcategory"], coach_key),
            "top_subcategories": scored["top_subcategories"],
            "recent_complaint_ids": scored["recent_complaint_ids"],
            "incident_group_ids": scored["incident_group_ids"],
            "first_reported_at": scored["first_reported_at"],
            "last_reported_at": scored["last_reported_at"],
            "evidence_samples": scored["evidence_samples"],
            "review_status": review_status,
            "retriggered_after_dismissal": retriggered,
            "review_reason": action.reason if action else None,
            "reviewed_by": action.acted_by if action else None,
            "reviewed_at": (as_utc(action.acted_at).isoformat() if action and action.acted_at else None),
            "methodology": MAINTENANCE_METHODOLOGY_LABEL,
        })

    recommendations.sort(
        key=lambda r: (
            r["review_status"] == "dismissed" and not r["retriggered_after_dismissal"],
            -r["risk_score"],
            -r["incident_count"],
            -r["affected_passengers"],
            r["recommendation_key"],
        )
    )

    flagged_coaches: list[dict[str, Any]] = []
    for (train_key, coach_key), coach_complaints in coach_buckets.items():
        unit_keys = {
            f"INC:{c.incident_group_id}" if c.incident_group_id is not None else f"CMP:{c.id}"
            for c in coach_complaints
        }
        coach_incidents = len(unit_keys)
        coach_pax = _distinct_passenger_count(coach_complaints)
        cat_counts = Counter(c.category for c in coach_complaints)
        categories_affected = sorted(cat_counts.keys())
        unresolved = len({
            f"INC:{c.incident_group_id}" if c.incident_group_id is not None else f"CMP:{c.id}"
            for c in coach_complaints
            if c.status not in ("Resolved", "Closed")
        })
        cat_scores = coach_category_scores.get((train_key, coach_key), [])
        max_cat_score = max((item["risk_score"] for item in cat_scores), default=0)
        flagged = (
            coach_incidents >= coach_flag_inc
            or (len(categories_affected) >= 2 and coach_incidents >= 2)
            or max_cat_score >= 60
        )
        if not flagged:
            continue

        coach_score = min(100, max(max_cat_score, coach_incidents * 15) + min(15, max(0, len(categories_affected) - 1) * 8))
        reasons: list[str] = []
        if coach_incidents >= coach_flag_inc:
            reasons.append(f"{coach_incidents} distinct maintenance incidents in {days} days")
        if len(categories_affected) >= 2:
            reasons.append(f"Multiple affected subsystems ({', '.join(categories_affected)})")
        if max_cat_score >= 60:
            reasons.append(f"High category risk score ({max_cat_score}/100)")

        flagged_coaches.append({
            "train_number": train_key,
            "coach_number": coach_key,
            "flagged_for_inspection": True,
            "coach_risk_score": coach_score,
            "incident_count": coach_incidents,
            "complaint_count": len(coach_complaints),
            "affected_passengers": coach_pax,
            "unresolved_incidents": unresolved,
            "categories_affected": categories_affected,
            "flag_reasons": reasons,
            "recommended_action": (
                f"Flag train {train_key} coach {coach_key} for depot inspection across "
                f"{', '.join(categories_affected)}."
            ),
        })

    flagged_coaches.sort(key=lambda item: (-item["coach_risk_score"], -item["incident_count"], item["train_number"], item["coach_number"]))

    dismissed_hidden = 0
    if not include_dismissed:
        for (train_key, coach_key, category), bucket_complaints in buckets.items():
            rec_key = f"{train_key}:{coach_key}:{category}"
            action = actions_by_key.get(rec_key)
            if action and action.status == "dismissed":
                scored = _score_bucket(bucket_complaints, incident_id_map, now=now)
                if scored["incident_count"] >= min_inc and scored["incident_count"] <= int(action.incident_count_at_action or 0):
                    dismissed_hidden += 1

    return {
        "methodology": MAINTENANCE_METHODOLOGY,
        "methodology_label": MAINTENANCE_METHODOLOGY_LABEL,
        "is_predictive_model": False,
        "disclaimer": MAINTENANCE_DISCLAIMER,
        "window_days": days,
        "min_incidents_threshold": min_inc,
        "coach_flag_incidents_threshold": coach_flag_inc,
        "generated_at": now.isoformat(),
        "summary": {
            "total_recommendations": len(recommendations),
            "open_recommendations": sum(1 for r in recommendations if r["review_status"] == "open" or r["retriggered_after_dismissal"]),
            "acknowledged_recommendations": sum(1 for r in recommendations if r["review_status"] == "acknowledged"),
            "dismissed_recommendations": sum(1 for r in recommendations if r["review_status"] == "dismissed" and not r["retriggered_after_dismissal"]),
            "dismissed_hidden": dismissed_hidden,
            "flagged_coaches_count": len(flagged_coaches),
            "evaluated_complaints": len(filtered),
            "distinct_incidents": len({
                f"INC:{c.incident_group_id}" if c.incident_group_id is not None else f"CMP:{c.id}"
                for c, _, _ in filtered
            }),
            "affected_passengers": _distinct_passenger_count([c for c, _, _ in filtered]),
        },
        "flagged_coaches": flagged_coaches[:10],
        "recommendations": recommendations[:20],
    }


def record_maintenance_recommendation_action(
    db: Session,
    *,
    recommendation_key: str,
    status: str,
    reason: str,
    actor_username: str,
    window_days: int | None = None,
    as_of: datetime | None = None,
) -> MaintenanceRecommendationAction:
    """Persist admin acknowledge/dismiss decision with reason and audit trail."""
    parts = (recommendation_key or "").strip().split(":", 2)
    if len(parts) != 3 or not parts[0] or not parts[1] or parts[2] not in MAINTENANCE_CATEGORIES:
        raise HTTPException(422, "Invalid recommendation_key format.")
    train_key, coach_key, category = parts
    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(422, "Provide a short inspection/dismissal reason (at least 5 characters).")
    if status not in {"acknowledged", "dismissed"}:
        raise HTTPException(422, "Status must be 'acknowledged' or 'dismissed'.")

    now = as_utc(as_of) or datetime.now(timezone.utc)
    intel = build_maintenance_intelligence(
        db,
        as_of=now,
        window_days=window_days,
        include_dismissed=True,
    )
    matching = next((r for r in intel["recommendations"] if r["recommendation_key"] == recommendation_key), None)
    incident_count_now = int(matching["incident_count"]) if matching is not None else 0

    existing = db.query(MaintenanceRecommendationAction).filter(
        MaintenanceRecommendationAction.recommendation_key == recommendation_key,
    ).first()
    if existing is None:
        existing = MaintenanceRecommendationAction(
            recommendation_key=recommendation_key,
            train_number=train_key,
            coach_number=coach_key,
            category=category,
            status=status,
            reason=clean_reason,
            acted_by=actor_username,
            acted_at=now,
            incident_count_at_action=incident_count_now,
        )
        db.add(existing)
    else:
        existing.status = status
        existing.reason = clean_reason
        existing.acted_by = actor_username
        existing.acted_at = now
        existing.incident_count_at_action = incident_count_now

    db.add(AuditLog(
        actor=actor_username,
        action=f"maintenance_recommendation_{status}",
        complaint_id=None,
        details=json.dumps({
            "recommendation_key": recommendation_key,
            "train_number": train_key,
            "coach_number": coach_key,
            "category": category,
            "status": status,
            "reason": clean_reason,
            "incident_count": incident_count_now,
        }),
        created_at=now,
    ))
    db.commit()
    db.refresh(existing)
    return existing
