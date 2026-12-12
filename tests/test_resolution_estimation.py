from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import Complaint, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification
from app.services.estimation import invalidate_estimation_cache


@pytest.fixture
def eta_client(tmp_path, monkeypatch):
    _rate_limit_events.clear()
    invalidate_estimation_cache()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    testing_session = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = testing_session()
        try:
            yield db
        finally:
            db.close()

    @asynccontextmanager
    async def no_lifespan(_app):
        yield

    def fake_analyse_evidence(description, _attachments, **_limits):
        low = (description or "").lower()
        if "medical" in low or "injured" in low:
            cat, sub, sev, dept = "Medical Assistance", "Emergency", "Critical", "Medical Assistance"
        elif "fan" in low or "electrical" in low:
            cat, sub, sev, dept = "Electrical", "Fan / Light", "Medium", "Electrical"
        else:
            cat, sub, sev, dept = "Cleanliness", "Dirty Washroom", "High", "Housekeeping"
        return {
            "classification": Classification(cat, sub, sev, 85, dept, 0.90, "Summary", ["test"]),
            "summary": "Summary",
            "confidence_info": {"overall_confidence": 0.90, "is_heuristic": False},
            "evidence_sources": ["text"],
            "manual_review_required": False,
            "transcript": "",
            "ocr_text": "",
            "vision_labels": [],
            "processing_notes": [],
            "metadata": {},
            "evidence_statuses": {},
            "ai_method": "text-rules",
        }

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "eta_min_samples", 3)
    monkeypatch.setattr(main.settings, "eta_min_duration_minutes", 1.0)
    monkeypatch.setattr(main.settings, "eta_max_duration_days", 30)
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin", available=False),
        StaffUser(username="hk_free", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="hk_busy", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
    ])
    db.commit()
    db.close()

    try:
        yield main.app, testing_session, monkeypatch
    finally:
        invalidate_estimation_cache()
        main.app.dependency_overrides.clear()


def _register_passenger(app, email):
    client = TestClient(app)
    assert client.post("/api/passenger/register", json={"email": email, "password": "passenger-password-123"}).status_code == 201
    return client


def _login_staff(app, username, password):
    client = TestClient(app)
    assert client.post("/api/staff/login", json={"username": username, "password": password}).status_code == 200
    return client


def _seed_completed_complaint(
    db,
    complaint_id: str,
    *,
    created_at: datetime,
    resolved_at: datetime | None,
    category: str = "Cleanliness",
    department: str = "Housekeeping",
    severity: str = "High",
    status: str = "Closed",
    confirmation_status: str | None = "accepted",
):
    db.add(Complaint(
        complaint_id=complaint_id,
        category=category,
        subcategory="Washroom",
        department=department,
        severity=severity,
        priority_score=80,
        status=status,
        passenger_confirmation_status=confirmation_status,
        created_at=created_at,
        resolved_at=resolved_at,
        updated_at=resolved_at or created_at,
    ))


def test_sufficient_historical_data_computes_median_and_percentile_range(eta_client):
    app, session_factory, monkeypatch = eta_client
    now = datetime.now(timezone.utc)
    db = session_factory()
    # Matching cohort durations (minutes): 20, 30, 40, 50, 80 -> P25=30, Median=40, P75=50
    for idx, mins in enumerate([20, 30, 40, 50, 80]):
        start = now - timedelta(hours=3 + idx)
        _seed_completed_complaint(db, f"HIST-HK-{idx}", created_at=start, resolved_at=start + timedelta(minutes=mins))
    # Completed complaints from different severity / category / department must NOT pollute cohort
    for idx, mins in enumerate([300, 360, 420]):
        start = now - timedelta(hours=10 + idx)
        _seed_completed_complaint(
            db,
            f"OTHER-CAT-{idx}",
            created_at=start,
            resolved_at=start + timedelta(minutes=mins),
            category="Electrical",
            department="Electrical",
            severity="High",
        )
    db.commit()
    db.close()

    pax = _register_passenger(app, "hist@example.in")
    created = pax.post("/api/complaints", data={"description": "Dirty washroom in B2"})
    assert created.status_code == 200
    est = created.json()["resolution_estimate"]
    assert est["source"] == "historical"
    assert "Historical estimate" in est["source_label"]
    assert est["sample_count"] == 5
    assert est["historical_p25_minutes"] == 30
    assert est["historical_median_minutes"] == 40
    assert est["historical_p75_minutes"] == 50
    assert est["estimated_min_minutes"] == 30
    assert est["estimated_median_minutes"] == 40
    assert est["estimated_max_minutes"] == 50
    assert est["estimated_range_display"] == "30m – 50m"
    assert est["is_guaranteed"] is False

    # Configurable minimum sample threshold triggers SLA fallback when raised above available count
    monkeypatch.setattr(main.settings, "eta_min_samples", 6)
    invalidate_estimation_cache()
    tracked = pax.get(f"/api/complaints/{created.json()['complaint_id']}").json()["resolution_estimate"]
    assert tracked["source"] == "sla_fallback"
    assert "SLA-based fallback estimate" in tracked["source_label"]


def test_insufficient_history_uses_configured_sla_fallback(eta_client):
    app, session_factory, _ = eta_client
    now = datetime.now(timezone.utc)
    db = session_factory()
    # Only 2 valid records (< min_samples=3)
    for idx, mins in enumerate([25, 35]):
        start = now - timedelta(hours=2 + idx)
        _seed_completed_complaint(
            db,
            f"SHORT-{idx}",
            created_at=start,
            resolved_at=start + timedelta(minutes=mins),
            category="Electrical",
            department="Electrical",
            severity="Medium",
        )
    db.commit()
    db.close()

    pax = _register_passenger(app, "fallback@example.in")
    admin = _login_staff(app, "admin_user", "admin-password-123")

    created = pax.post("/api/complaints", data={"description": "Fan not working in B4"})
    assert created.status_code == 200
    cid = created.json()["complaint_id"]
    est = created.json()["resolution_estimate"]
    assert est["source"] == "sla_fallback"
    assert est["sample_count"] == 2
    assert est["min_samples_required"] == 3
    assert est["sla_target_minutes"] == 240
    assert "SLA-based fallback estimate" in est["source_label"]
    assert est["is_guaranteed"] is False

    # Updating SLA targets immediately recalculates fallback range
    assert admin.put("/api/admin/sla-policy", json={"Critical": 15, "High": 60, "Medium": 120, "Low": 720}).status_code == 200
    updated_est = pax.get(f"/api/complaints/{cid}").json()["resolution_estimate"]
    assert updated_est["source"] == "sla_fallback"
    assert updated_est["sla_target_minutes"] == 120
    assert updated_est["estimated_max_minutes"] < est["estimated_max_minutes"]


def test_excludes_incomplete_invalid_future_rejected_and_outlier_records(eta_client):
    app, session_factory, _ = eta_client
    now = datetime.now(timezone.utc)
    db = session_factory()

    # Valid core samples (3): 30, 40, 50 min
    for idx, mins in enumerate([30, 40, 50]):
        start = now - timedelta(hours=4 + idx)
        _seed_completed_complaint(db, f"VALID-{idx}", created_at=start, resolved_at=start + timedelta(minutes=mins))

    # Incomplete (still Open / In Progress)
    _seed_completed_complaint(db, "INV-OPEN", created_at=now - timedelta(hours=5), resolved_at=None, status="In Progress", confirmation_status=None)
    # Missing resolved timestamp fallback where created_at == updated_at (0 min)
    _seed_completed_complaint(db, "INV-ZERO", created_at=now - timedelta(hours=2), resolved_at=now - timedelta(hours=2))
    # Sub-minute instant close (15 seconds)
    _seed_completed_complaint(db, "INV-INSTANT", created_at=now - timedelta(hours=2), resolved_at=now - timedelta(hours=2) + timedelta(seconds=15))
    # Negative duration (resolved before created)
    _seed_completed_complaint(db, "INV-NEG", created_at=now - timedelta(hours=1), resolved_at=now - timedelta(hours=3))
    # Future timestamp
    _seed_completed_complaint(db, "INV-FUT", created_at=now - timedelta(hours=1), resolved_at=now + timedelta(hours=2))
    # Rejected by passenger (unverified resolution)
    _seed_completed_complaint(db, "INV-REJ", created_at=now - timedelta(hours=6), resolved_at=now - timedelta(hours=1), confirmation_status="rejected")
    # Missing severity / empty category
    _seed_completed_complaint(db, "INV-SEV", created_at=now - timedelta(hours=5), resolved_at=now - timedelta(hours=4), severity="Unknown")
    # Exceeds max_duration_days (> 30 days)
    _seed_completed_complaint(db, "INV-STALE", created_at=now - timedelta(days=45), resolved_at=now - timedelta(hours=1))
    # Extreme misleading tail spike within 30 days (10 days = 14400 min), trimmed by MAD filter
    _seed_completed_complaint(db, "INV-SPIKE", created_at=now - timedelta(days=10), resolved_at=now - timedelta(minutes=5))
    db.commit()
    db.close()

    pax = _register_passenger(app, "cleanfilter@example.in")
    admin = _login_staff(app, "admin_user", "admin-password-123")
    created = pax.post("/api/complaints", data={"description": "Washroom dirty in S1"})
    est = created.json()["resolution_estimate"]
    assert est["source"] == "historical"
    assert est["sample_count"] == 3
    assert est["historical_median_minutes"] == 40
    assert est["historical_p75_minutes"] == 45

    analytics = admin.get("/api/analytics").json()
    assert analytics["average_resolution_hours"] is not None
    assert analytics["resolution_estimate_metrics"]["valid_historical_samples"] >= 3
    assert analytics["resolution_estimate_metrics"]["excluded_historical_records"] >= 7


def test_workload_assignment_status_updates_and_critical_emergency_guidance(eta_client):
    app, session_factory, _ = eta_client
    now = datetime.now(timezone.utc)
    db = session_factory()
    # Seed historical cohort for Housekeeping High: 40m median (30, 40, 50)
    for idx, mins in enumerate([30, 40, 50]):
        start = now - timedelta(hours=5 + idx)
        _seed_completed_complaint(db, f"WK-HIST-{idx}", created_at=start, resolved_at=start + timedelta(minutes=mins))
    # Give hk_busy 4 active complaints so choose_staff auto-assigns new case to hk_free (0 active)
    for idx in range(4):
        db.add(Complaint(
            complaint_id=f"BUSY-{idx}",
            category="Cleanliness",
            subcategory="Washroom",
            department="Housekeeping",
            severity="Medium",
            priority_score=50,
            status="In Progress",
            assigned_to="hk_busy",
            created_at=now - timedelta(minutes=30),
            updated_at=now - timedelta(minutes=10),
        ))
    db.commit()
    db.close()

    pax = _register_passenger(app, "workload@example.in")
    admin = _login_staff(app, "admin_user", "admin-password-123")

    created = pax.post("/api/complaints", data={"description": "Toilet dirty in A1"}).json()
    cid = created["complaint_id"]
    assert created["assigned_to"] == "hk_free"
    free_est = created["resolution_estimate"]
    assert free_est["workload_active_count"] == 0
    assert free_est["workload_factor"] == 1.0

    # Reassign from hk_free (0 other active) -> hk_busy (4 other active): estimate increases immediately
    reassigned = admin.patch(f"/api/complaints/{cid}/assignment", json={"assigned_to": "hk_busy", "department": "Housekeeping"})
    assert reassigned.status_code == 200
    busy_est = reassigned.json()["resolution_estimate"]
    assert busy_est["workload_active_count"] == 4
    assert busy_est["workload_factor"] > free_est["workload_factor"]
    assert busy_est["estimated_median_minutes"] > free_est["estimated_median_minutes"]

    # Meaningful status transition Assigned -> In Progress reduces remaining estimated window
    in_prog = admin.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"})
    assert in_prog.status_code == 200
    prog_est = in_prog.json()["resolution_estimate"]
    assert prog_est["estimated_median_minutes"] < busy_est["estimated_median_minutes"]

    # Batch list endpoint also carries resolution_estimate without errors
    listed = admin.get("/api/complaints?paginated=true").json()["items"]
    assert any(item["complaint_id"] == cid and item["resolution_estimate"]["status_state"] == "active" for item in listed)

    # Resolving sets estimate to completed
    resolved = admin.patch(f"/api/complaints/{cid}/status", json={"status": "Resolved", "resolution_note": "Sanitized A1 washroom"})
    assert resolved.status_code == 200
    assert resolved.json()["resolution_estimate"]["status_state"] == "completed"

    # Reopening restores active estimate
    reopened = pax.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": False, "reason": "Still smells bad near berth"})
    assert reopened.status_code == 200
    assert reopened.json()["resolution_estimate"]["status_state"] == "active"

    # Critical emergency complaint shows immediate assistance guidance instead of a wait time
    critical = pax.post("/api/complaints", data={"description": "Medical emergency passenger injured in coach B1"}).json()
    crit_est = critical["resolution_estimate"]
    assert crit_est["status_state"] == "critical_emergency"
    assert crit_est["requires_immediate_assistance"] is True
    assert "139" in crit_est["immediate_assistance_guidance"]
    assert "112" in crit_est["immediate_assistance_guidance"]
    assert "Immediate assistance" in crit_est["estimated_range_display"]
    assert crit_est["is_guaranteed"] is False
