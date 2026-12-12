"""Lightweight resolution time estimation using robust cohort statistics, workload, and SLA targets."""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Complaint, SLAPolicy, StaffUser
from app.services.analytics import query_resolved_timestamps_by_complaint, query_staff_workload_rows
from app.services.sla import as_utc, default_sla_minutes, get_sla_policy

COMPLETED_STATUSES = ("Resolved", "Closed")
VALID_SEVERITIES = {"Critical", "High", "Medium", "Low"}
ESTIMATE_DISCLAIMER = (
    "Advisory estimate from prototype historical records and active workload — "
    "not a guaranteed resolution time."
)
CRITICAL_IMMEDIATE_GUIDANCE = (
    "Immediate emergency assistance advised: Contact on-board railway staff (TTE/RPF) or call "
    "Railway Helpline 139 / Emergency 112 right away rather than waiting for an estimated timeline."
)
STATUS_REMAINING_FACTORS = {
    "Submitted": 1.05,
    "Assigned": 1.0,
    "Under Review": 0.90,
    "Escalated": 0.80,
    "In Progress": 0.65,
}


@dataclass
class EstimationContext:
    as_of: datetime
    sla_policy: dict[str, int]
    min_samples: int
    cohorts: dict[tuple[str, str, str], list[tuple[int, float]]]
    staff_info: dict[str, dict[str, Any]]
    dept_workload: dict[str, dict[str, int]]


_CACHE_GENERATION = 0
_CONTEXT_CACHE: dict[Any, EstimationContext] = {}


def invalidate_estimation_cache() -> None:
    """Clear memoized estimation snapshots after complaint, staff workload, or SLA updates."""
    global _CACHE_GENERATION
    _CACHE_GENERATION += 1
    _CONTEXT_CACHE.clear()


def format_minutes_compact(minutes: int) -> str:
    """Format an integer duration in minutes into a concise passenger/staff label."""
    mins = max(1, int(round(minutes)))
    if mins < 60:
        return f"{mins}m"
    hours, rem_mins = divmod(mins, 60)
    if hours < 24:
        return f"{hours}h {rem_mins}m" if rem_mins else f"{hours}h"
    days, rem_hours = divmod(hours, 24)
    return f"{days}d {rem_hours}h" if rem_hours else f"{days}d"


def format_duration_range(min_minutes: int, max_minutes: int) -> str:
    """Render a compact range label such as '25m - 45m'."""
    low = format_minutes_compact(min_minutes)
    high = format_minutes_compact(max(min_minutes + 1, max_minutes))
    return f"{low} – {high}"


def percentile(sorted_values: list[float], q: float) -> float:
    """Compute linear-interpolated percentile on an already-sorted non-empty list."""
    if not sorted_values:
        raise ValueError("percentile requires at least one value")
    if len(sorted_values) == 1:
        return float(sorted_values[0])
    pos = max(0.0, min(1.0, float(q))) * (len(sorted_values) - 1)
    low_idx = int(pos)
    high_idx = min(low_idx + 1, len(sorted_values) - 1)
    frac = pos - low_idx
    return float(sorted_values[low_idx] * (1.0 - frac) + sorted_values[high_idx] * frac)


def extract_valid_resolution_minutes(
    complaint: Complaint,
    resolved_at_by_id: dict[int, datetime],
    *,
    now: datetime,
    min_duration_minutes: float,
    max_duration_days: int,
) -> float | None:
    """Return validated completion duration in minutes, or None for incomplete/invalid/misleading records."""
    if complaint.status not in COMPLETED_STATUSES:
        return None
    if not (complaint.category or "").strip() or not (complaint.department or "").strip():
        return None
    if complaint.severity not in VALID_SEVERITIES:
        return None
    if getattr(complaint, "passenger_confirmation_status", None) == "rejected":
        return None

    start = as_utc(complaint.created_at)
    end = (
        as_utc(getattr(complaint, "resolved_at", None))
        or as_utc(resolved_at_by_id.get(complaint.id))
        or as_utc(complaint.updated_at)
    )
    if start is None or end is None:
        return None

    future_grace = now + timedelta(minutes=1)
    if start > future_grace or end > future_grace:
        return None

    duration_minutes = (end - start).total_seconds() / 60.0
    min_allowed = max(0.01, float(min_duration_minutes))
    max_allowed = max(1, int(max_duration_days)) * 1440.0
    if duration_minutes < min_allowed or duration_minutes > max_allowed:
        return None
    return duration_minutes


def filter_misleading_outliers(sorted_minutes: list[float], min_samples: int) -> list[float]:
    """Suppress extreme upper tail spikes using median/MAD while preserving minimum sample guarantees."""
    if len(sorted_minutes) < max(4, min_samples + 1):
        return sorted_minutes
    med = percentile(sorted_minutes, 0.5)
    abs_devs = sorted(abs(val - med) for val in sorted_minutes)
    mad = percentile(abs_devs, 0.5)
    upper_cap = med + max(6.0 * max(mad, med * 0.15), med * 4.0)
    trimmed = [val for val in sorted_minutes if val <= upper_cap]
    return trimmed if len(trimmed) >= min_samples else sorted_minutes


def summarize_valid_samples(
    completed_complaints: list[Complaint],
    resolved_at_by_id: dict[int, datetime],
    *,
    now: datetime,
    min_samples: int,
    min_duration_minutes: float,
    max_duration_days: int,
) -> dict[str, Any]:
    """Summarize valid vs excluded historical samples for dashboard analytics."""
    as_of = as_utc(now) or datetime.now(timezone.utc)
    valid_minutes: list[float] = []
    excluded = 0
    for complaint in completed_complaints:
        mins = extract_valid_resolution_minutes(
            complaint,
            resolved_at_by_id,
            now=as_of,
            min_duration_minutes=min_duration_minutes,
            max_duration_days=max_duration_days,
        )
        if mins is None:
            excluded += 1
        else:
            valid_minutes.append(mins)
    valid_minutes.sort()
    return {
        "min_samples_required": max(1, int(min_samples)),
        "valid_historical_samples": len(valid_minutes),
        "excluded_historical_records": excluded,
        "median_resolution_hours": round(percentile(valid_minutes, 0.5) / 60.0, 1) if valid_minutes else None,
        "p25_resolution_hours": round(percentile(valid_minutes, 0.25) / 60.0, 1) if valid_minutes else None,
        "p75_resolution_hours": round(percentile(valid_minutes, 0.75) / 60.0, 1) if valid_minutes else None,
    }


def _db_fingerprint(db: Session) -> tuple[Any, ...]:
    settings = get_settings()
    total_c, active_c, max_c_upd = db.query(
        func.count(Complaint.id),
        func.count(Complaint.id).filter(Complaint.status.notin_(COMPLETED_STATUSES)),
        func.max(Complaint.updated_at),
    ).one()
    total_staff, avail_staff, enabled_staff, max_s_upd = db.query(
        func.count(StaffUser.id),
        func.count(StaffUser.id).filter(StaffUser.available.is_(True)),
        func.count(StaffUser.id).filter(StaffUser.enabled.is_(True)),
        func.max(StaffUser.updated_at),
    ).one()
    sla_count, sla_sum, max_sla_upd = db.query(
        func.count(SLAPolicy.severity),
        func.coalesce(func.sum(SLAPolicy.deadline_minutes), 0),
        func.max(SLAPolicy.updated_at),
    ).one()
    return (
        id(db.get_bind()),
        _CACHE_GENERATION,
        max(1, int(settings.eta_min_samples)),
        float(settings.eta_min_duration_minutes),
        int(settings.eta_max_duration_days),
        int(total_c or 0),
        int(active_c or 0),
        max_c_upd.isoformat() if max_c_upd else "",
        int(total_staff or 0),
        int(avail_staff or 0),
        int(enabled_staff or 0),
        max_s_upd.isoformat() if max_s_upd else "",
        int(sla_count or 0),
        int(sla_sum or 0),
        max_sla_upd.isoformat() if max_sla_upd else "",
    )


def build_estimation_context(db: Session, *, now: datetime | None = None) -> EstimationContext:
    """Build a reusable snapshot of validated cohorts, staff workload, and SLA targets."""
    as_of = as_utc(now) or datetime.now(timezone.utc)
    settings = get_settings()
    min_samples = max(1, int(settings.eta_min_samples))
    min_duration = float(settings.eta_min_duration_minutes)
    max_days = max(1, int(settings.eta_max_duration_days))

    resolved_at_by_id = query_resolved_timestamps_by_complaint(db)
    completed_rows = db.query(Complaint).filter(Complaint.status.in_(COMPLETED_STATUSES)).all()
    cohorts: dict[tuple[str, str, str], list[tuple[int, float]]] = {}
    for row in completed_rows:
        mins = extract_valid_resolution_minutes(
            row,
            resolved_at_by_id,
            now=as_of,
            min_duration_minutes=min_duration,
            max_duration_days=max_days,
        )
        if mins is not None:
            key = (row.category, row.department, row.severity)
            cohorts.setdefault(key, []).append((row.id, mins))

    workload_rows = query_staff_workload_rows(db)
    staff_info: dict[str, dict[str, Any]] = {}
    dept_workload: dict[str, dict[str, int]] = {}
    for row in workload_rows:
        active_n = int(row.active_count or 0)
        staff_info[row.username] = {
            "department": row.department,
            "enabled": bool(row.enabled),
            "available": bool(row.available),
            "active_count": active_n,
        }
        if row.department:
            bucket = dept_workload.setdefault(
                row.department,
                {"eligible_staff_count": 0, "total_active_count": 0},
            )
            if row.enabled and row.available:
                bucket["eligible_staff_count"] += 1
            bucket["total_active_count"] += active_n

    unassigned_by_dept = dict(
        db.query(Complaint.department, func.count(Complaint.id))
        .filter(Complaint.status.notin_(COMPLETED_STATUSES), Complaint.assigned_to.is_(None))
        .group_by(Complaint.department)
        .all()
    )
    for dept, count in unassigned_by_dept.items():
        if dept:
            bucket = dept_workload.setdefault(dept, {"eligible_staff_count": 0, "total_active_count": 0})
            bucket["total_active_count"] += int(count or 0)

    return EstimationContext(
        as_of=as_of,
        sla_policy=get_sla_policy(db),
        min_samples=min_samples,
        cohorts=cohorts,
        staff_info=staff_info,
        dept_workload=dept_workload,
    )


def get_estimation_context(db: Session, *, now: datetime | None = None) -> EstimationContext:
    """Return a memoized EstimationContext when database state matches fingerprint."""
    key = _db_fingerprint(db)
    cached = _CONTEXT_CACHE.get(key)
    if cached is not None:
        return cached
    ctx = build_estimation_context(db, now=now)
    if len(_CONTEXT_CACHE) >= 8:
        _CONTEXT_CACHE.clear()
    _CONTEXT_CACHE[key] = ctx
    return ctx


def estimate_complaint_resolution(
    complaint: Complaint,
    *,
    db: Session | None = None,
    ctx: EstimationContext | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Estimate resolution window from valid cohort stats, staff workload, and SLA fallback."""
    as_of = as_utc(now) or (ctx.as_of if ctx else datetime.now(timezone.utc))
    if ctx is None:
        if db is not None:
            ctx = get_estimation_context(db, now=as_of)
        else:
            settings = get_settings()
            ctx = EstimationContext(
                as_of=as_of,
                sla_policy=default_sla_minutes(),
                min_samples=max(1, int(settings.eta_min_samples)),
                cohorts={},
                staff_info={},
                dept_workload={},
            )

    if complaint.status in COMPLETED_STATUSES:
        label = (
            "Resolved — awaiting passenger confirmation"
            if complaint.status == "Resolved"
            else "Closed — resolution confirmed"
        )
        display = "Awaiting confirmation" if complaint.status == "Resolved" else "Completed"
        return {
            "status_state": "completed",
            "source": "completed",
            "source_label": label,
            "estimated_min_minutes": None,
            "estimated_median_minutes": None,
            "estimated_max_minutes": None,
            "estimated_range_display": display,
            "sample_count": 0,
            "min_samples_required": ctx.min_samples,
            "historical_p25_minutes": None,
            "historical_median_minutes": None,
            "historical_p75_minutes": None,
            "sla_target_minutes": int(ctx.sla_policy.get(complaint.severity, ctx.sla_policy.get("Medium", 240))),
            "workload_active_count": 0,
            "workload_factor": 1.0,
            "workload_summary": None,
            "requires_immediate_assistance": False,
            "immediate_assistance_guidance": None,
            "is_guaranteed": False,
            "disclaimer": ESTIMATE_DISCLAIMER,
        }

    cohort_key = (complaint.category, complaint.department, complaint.severity)
    raw_pairs = ctx.cohorts.get(cohort_key, [])
    cohort_vals = sorted(mins for cid, mins in raw_pairs if cid != complaint.id)
    cohort_vals = filter_misleading_outliers(cohort_vals, ctx.min_samples)

    sample_count = len(cohort_vals)
    sla_target = int(ctx.sla_policy.get(complaint.severity, ctx.sla_policy.get("Medium", 240)))

    if sample_count >= ctx.min_samples:
        source = "historical"
        p25_raw = percentile(cohort_vals, 0.25)
        med_raw = percentile(cohort_vals, 0.50)
        p75_raw = percentile(cohort_vals, 0.75)
        hist_p25 = max(1, round(p25_raw))
        hist_med = max(hist_p25, round(med_raw))
        hist_p75 = max(hist_med, round(p75_raw))
        if hist_p75 == hist_p25:
            base_low = max(1.0, med_raw * 0.85)
            base_med = max(1.0, med_raw)
            base_high = max(base_med + 1.0, med_raw * 1.15)
        else:
            base_low, base_med, base_high = p25_raw, med_raw, p75_raw
        source_label = f"Historical estimate ({sample_count} completed {complaint.severity.lower()} {complaint.category} cases)"
    else:
        source = "sla_fallback"
        hist_p25 = hist_med = hist_p75 = None
        base_low = max(1.0, sla_target * 0.50)
        base_med = max(1.0, sla_target * 0.75)
        base_high = float(max(2, sla_target))
        source_label = (
            f"SLA-based fallback estimate (prototype target {format_minutes_compact(sla_target)}; "
            f"{sample_count}/{ctx.min_samples} historical samples)"
        )

    is_persisted_active = complaint.id is not None and complaint.status not in COMPLETED_STATUSES
    if complaint.assigned_to and complaint.assigned_to in ctx.staff_info:
        staff_rec = ctx.staff_info[complaint.assigned_to]
        other_active = max(0, int(staff_rec["active_count"]) - (1 if is_persisted_active else 0))
        availability_penalty = 0.0 if (staff_rec["enabled"] and staff_rec["available"]) else 0.15
        workload_factor = round(min(1.85, 1.0 + 0.12 * other_active + availability_penalty), 2)
        workload_active_count = other_active
        workload_summary = (
            f"Assigned to {complaint.assigned_to} ({other_active} other active "
            f"case{'s' if other_active != 1 else ''})"
        )
    else:
        dept_rec = ctx.dept_workload.get(complaint.department)
        if dept_rec and dept_rec["eligible_staff_count"] > 0:
            eligible_n = dept_rec["eligible_staff_count"]
            dept_other = max(0, dept_rec["total_active_count"] - (1 if is_persisted_active else 0))
            per_staff = dept_other / eligible_n
            workload_factor = round(min(1.75, 1.08 + 0.12 * per_staff), 2)
            workload_active_count = dept_other
            workload_summary = (
                f"Queue load in {complaint.department} ({dept_other} active case"
                f"{'s' if dept_other != 1 else ''} across {eligible_n} available staff)"
            )
        else:
            workload_factor = 1.0
            workload_active_count = 0
            workload_summary = "Workload adjustment unavailable (no active staff data for department)"

    stage_factor = STATUS_REMAINING_FACTORS.get(complaint.status, 1.0)
    combined_factor = workload_factor * stage_factor
    est_min = max(1, round(base_low * combined_factor))
    est_med = max(est_min, round(base_med * combined_factor))
    est_max = max(est_med + 1, round(base_high * combined_factor))

    if complaint.severity == "Critical":
        return {
            "status_state": "critical_emergency",
            "source": source,
            "source_label": source_label,
            "estimated_min_minutes": est_min,
            "estimated_median_minutes": est_med,
            "estimated_max_minutes": est_max,
            "estimated_range_display": "Immediate assistance advised (call 139 / 112 or alert on-board staff)",
            "sample_count": sample_count,
            "min_samples_required": ctx.min_samples,
            "historical_p25_minutes": hist_p25,
            "historical_median_minutes": hist_med,
            "historical_p75_minutes": hist_p75,
            "sla_target_minutes": sla_target,
            "workload_active_count": workload_active_count,
            "workload_factor": workload_factor,
            "workload_summary": workload_summary,
            "requires_immediate_assistance": True,
            "immediate_assistance_guidance": CRITICAL_IMMEDIATE_GUIDANCE,
            "is_guaranteed": False,
            "disclaimer": ESTIMATE_DISCLAIMER,
        }

    return {
        "status_state": "active",
        "source": source,
        "source_label": source_label,
        "estimated_min_minutes": est_min,
        "estimated_median_minutes": est_med,
        "estimated_max_minutes": est_max,
        "estimated_range_display": format_duration_range(est_min, est_max),
        "sample_count": sample_count,
        "min_samples_required": ctx.min_samples,
        "historical_p25_minutes": hist_p25,
        "historical_median_minutes": hist_med,
        "historical_p75_minutes": hist_p75,
        "sla_target_minutes": sla_target,
        "workload_active_count": workload_active_count,
        "workload_factor": workload_factor,
        "workload_summary": workload_summary,
        "requires_immediate_assistance": False,
        "immediate_assistance_guidance": None,
        "is_guaranteed": False,
        "disclaimer": ESTIMATE_DISCLAIMER,
    }
