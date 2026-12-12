from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import AuditLog, Complaint, IncidentGroup, PassengerUser, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification


@pytest.fixture
def maintenance_client(tmp_path, monkeypatch):
    _rate_limit_events.clear()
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
        return {
            "classification": Classification("Cleanliness", "Toilet hygiene", "High", 80, "Housekeeping", 0.90, "Summary", ["toilet"]),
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
    monkeypatch.setattr(main.settings, "maintenance_window_days", 30)
    monkeypatch.setattr(main.settings, "maintenance_min_incidents", 2)
    monkeypatch.setattr(main.settings, "maintenance_coach_flag_incidents", 3)
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin", available=False),
        StaffUser(username="hk_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="viewer_user", password_hash=hash_password("viewer-password-123"), role="viewer", available=False),
    ])
    db.add_all([
        PassengerUser(email=f"pax{i}@example.in", password_hash=hash_password("passenger-password-123"))
        for i in range(1, 6)
    ])
    db.commit()
    db.close()

    try:
        yield main.app, testing_session
    finally:
        main.app.dependency_overrides.clear()


def _login_staff(app, username, password):
    client = TestClient(app)
    assert client.post("/api/staff/login", json={"username": username, "password": password}).status_code == 200
    return client


def _login_passenger(app, email):
    client = TestClient(app)
    assert client.post("/api/passenger/login", json={"email": email, "password": "passenger-password-123"}).status_code == 200
    return client


def test_aggregation_normalization_time_window_and_categories(maintenance_client):
    app, session_factory = maintenance_client
    now = datetime.now(timezone.utc)
    db = session_factory()
    db.add_all([
        # Normalized to 12951:B2:Cleanliness (within 7 days)
        Complaint(
            complaint_id="M-CLN-1", passenger_user_id=1, train_number="Train 12951", coach_number="Coach b-02",
            category="Cleanliness", subcategory="Toilet hygiene", department="Housekeeping",
            severity="High", priority_score=80, status="Assigned", assigned_to="hk_staff",
            created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1),
        ),
        # Second occurrence 15 days ago -> excluded in 7-day window, included in 30-day window
        Complaint(
            complaint_id="M-CLN-2", passenger_user_id=2, train_number="12951", coach_number="B2",
            category="Cleanliness", subcategory="Garbage disposal", department="Housekeeping",
            severity="Medium", priority_score=50, status="Closed",
            created_at=now - timedelta(days=15), updated_at=now - timedelta(days=14),
        ),
        # Electrical + Water Supply + Coach Maintenance all detected in 30-day window
        Complaint(
            complaint_id="M-ELEC-1", passenger_user_id=1, train_number="12951", coach_number="A1",
            category="Electrical", subcategory="Air conditioning", department="Electrical",
            severity="High", priority_score=80, status="Open",
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2),
        ),
        Complaint(
            complaint_id="M-ELEC-2", passenger_user_id=2, train_number="12951", coach_number="A1",
            category="Electrical", subcategory="Fan issue", department="Electrical",
            severity="High", priority_score=80, status="Closed",
            created_at=now - timedelta(days=4), updated_at=now - timedelta(days=4),
        ),
        Complaint(
            complaint_id="M-WAT-1", passenger_user_id=1, train_number="12002", coach_number="C4",
            category="Water Supply", subcategory="Washroom water supply", department="Water / Sanitation",
            severity="High", priority_score=80, status="In Progress",
            created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1),
        ),
        Complaint(
            complaint_id="M-WAT-2", passenger_user_id=3, train_number="12002", coach_number="C4",
            category="Water Supply", subcategory="Drinking water", department="Water / Sanitation",
            severity="Medium", priority_score=50, status="In Progress",
            created_at=now - timedelta(days=3), updated_at=now - timedelta(days=3),
        ),
        Complaint(
            complaint_id="M-MECH-1", passenger_user_id=2, train_number="12002", coach_number="C4",
            category="Coach Maintenance", subcategory="Door damage", department="Coach Maintenance",
            severity="High", priority_score=80, status="Assigned",
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2),
        ),
        Complaint(
            complaint_id="M-MECH-2", passenger_user_id=4, train_number="12002", coach_number="C4",
            category="Coach Maintenance", subcategory="Seat / berth damage", department="Coach Maintenance",
            severity="Medium", priority_score=50, status="Assigned",
            created_at=now - timedelta(days=5), updated_at=now - timedelta(days=5),
        ),
        # Non-maintenance category (Catering) & missing train+coach must be excluded
        Complaint(
            complaint_id="M-CAT-1", passenger_user_id=1, train_number="12951", coach_number="B2",
            category="Catering", subcategory="Food quality", department="Catering",
            severity="High", priority_score=80, status="Submitted",
            created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1),
        ),
        Complaint(
            complaint_id="M-CAT-2", passenger_user_id=2, train_number="12951", coach_number="B2",
            category="Catering", subcategory="Food quality", department="Catering",
            severity="High", priority_score=80, status="Submitted",
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2),
        ),
        Complaint(
            complaint_id="M-NOTRAIN-1", passenger_user_id=1, train_number=None, coach_number=None,
            category="Cleanliness", subcategory="Toilet hygiene", department="Housekeeping",
            severity="High", priority_score=80, status="Submitted",
            created_at=now - timedelta(days=1), updated_at=now - timedelta(days=1),
        ),
        Complaint(
            complaint_id="M-NOTRAIN-2", passenger_user_id=2, train_number="", coach_number="",
            category="Cleanliness", subcategory="Toilet hygiene", department="Housekeeping",
            severity="High", priority_score=80, status="Submitted",
            created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2),
        ),
    ])
    db.commit()
    db.close()

    admin = _login_staff(app, "admin_user", "admin-password-123")
    res_30 = admin.get("/api/maintenance/recommendations?window_days=30")
    assert res_30.status_code == 200
    data_30 = res_30.json()
    assert data_30["is_predictive_model"] is False
    assert "rule-based" in data_30["methodology_label"].lower()
    assert "not trained predictive maintenance" in data_30["disclaimer"].lower()

    keys_30 = {rec["recommendation_key"] for rec in data_30["recommendations"]}
    assert keys_30 == {
        "12951:B2:Cleanliness",
        "12951:A1:Electrical",
        "12002:C4:Water Supply",
        "12002:C4:Coach Maintenance",
    }

    # 7-day window drops 12951:B2:Cleanliness (only 1 report inside 7 days)
    res_7 = admin.get("/api/maintenance/recommendations?window_days=7")
    assert res_7.status_code == 200
    keys_7 = {rec["recommendation_key"] for rec in res_7.json()["recommendations"]}
    assert "12951:B2:Cleanliness" not in keys_7
    assert {"12951:A1:Electrical", "12002:C4:Water Supply", "12002:C4:Coach Maintenance"} <= keys_7

    # Also exposed in /api/analytics without breaking recurring_patterns
    analytics = admin.get("/api/analytics").json()
    assert len(analytics["maintenance_intelligence"]["recommendations"]) == 4


def test_grouped_duplicates_do_not_inflate_incident_counts(maintenance_client):
    app, session_factory = maintenance_client
    now = datetime.now(timezone.utc)
    db = session_factory()

    group = IncidentGroup(
        incident_id="INC-MAINT-1",
        primary_complaint_id="DUP-1",
        train_number_norm="12951",
        coach_number_norm="B2",
        category="Water Supply",
        subcategory="Washroom water supply",
        department="Water / Sanitation",
        title="No water in B2 washroom",
        status="Open",
        created_by="admin_user",
        created_at=now - timedelta(hours=4),
        updated_at=now - timedelta(hours=4),
    )
    db.add(group)
    db.flush()

    # 4 different passengers in ONE grouped incident must count as incident_count == 1
    for idx in range(1, 5):
        db.add(Complaint(
            complaint_id=f"DUP-{idx}",
            passenger_user_id=idx,
            train_number="12951",
            coach_number="B2",
            category="Water Supply",
            subcategory="Washroom water supply",
            department="Water / Sanitation",
            severity="High",
            priority_score=80,
            status="Assigned",
            incident_group_id=group.id,
            created_at=now - timedelta(hours=4) + timedelta(minutes=idx * 5),
            updated_at=now - timedelta(hours=4) + timedelta(minutes=idx * 5),
        ))
    db.commit()
    db.close()

    admin = _login_staff(app, "admin_user", "admin-password-123")
    single_incident = admin.get("/api/maintenance/recommendations").json()
    assert single_incident["summary"]["distinct_incidents"] == 1
    assert single_incident["summary"]["affected_passengers"] == 4
    assert single_incident["recommendations"] == []

    # Add a 2nd independent incident on a different day -> triggers recommendation with incident_count=2, affected_passengers=5
    db = session_factory()
    db.add(Complaint(
        complaint_id="SEP-2",
        passenger_user_id=5,
        train_number="12951",
        coach_number="B2",
        category="Water Supply",
        subcategory="Washroom water supply",
        department="Water / Sanitation",
        severity="High",
        priority_score=80,
        status="In Progress",
        created_at=now - timedelta(days=3),
        updated_at=now - timedelta(days=3),
    ))
    db.commit()
    db.close()

    two_incidents = admin.get("/api/maintenance/recommendations").json()
    assert len(two_incidents["recommendations"]) == 1
    rec = two_incidents["recommendations"][0]
    assert rec["incident_count"] == 2
    assert rec["complaint_count"] == 5
    assert rec["affected_passengers"] == 5
    assert rec["grouped_duplicate_complaints"] == 4
    assert rec["incident_group_ids"] == ["INC-MAINT-1"]
    assert "INC-MAINT-1" in str(rec["evidence_samples"])


def test_risk_scoring_coach_flagging_and_inspection_recommendations(maintenance_client):
    app, session_factory = maintenance_client
    now = datetime.now(timezone.utc)
    db = session_factory()

    # High-risk recurring Critical/High Electrical spark hazard across 3 dates + reopen in 12951 B3
    for idx, day_offset in enumerate([1, 4, 8]):
        db.add(Complaint(
            complaint_id=f"RISK-HI-{idx}",
            passenger_user_id=(idx % 4) + 1,
            train_number="12951",
            coach_number="B3",
            category="Electrical",
            subcategory="Possible electrical hazard",
            department="Electrical",
            severity="Critical" if idx == 0 else "High",
            priority_score=100 if idx == 0 else 80,
            status="In Progress",
            reopen_count=1 if idx == 0 else 0,
            created_at=now - timedelta(days=day_offset),
            updated_at=now - timedelta(days=day_offset),
        ))
    # Plus Cleanliness on same coach B3 so B3 has multiple affected subsystems & >= 3 incidents
    db.add(Complaint(
        complaint_id="RISK-B3-CLN",
        passenger_user_id=5,
        train_number="12951",
        coach_number="B3",
        category="Cleanliness",
        subcategory="Toilet hygiene",
        department="Housekeeping",
        severity="High",
        priority_score=80,
        status="Assigned",
        created_at=now - timedelta(days=2),
        updated_at=now - timedelta(days=2),
    ))

    # Lower-risk resolved Low Cleanliness issue in 12951 S4
    for idx in range(2):
        db.add(Complaint(
            complaint_id=f"RISK-LO-{idx}",
            passenger_user_id=idx + 1,
            train_number="12951",
            coach_number="S4",
            category="Cleanliness",
            subcategory="Coach cleanliness",
            department="Housekeeping",
            severity="Low",
            priority_score=20,
            status="Closed",
            created_at=now - timedelta(days=12 + idx),
            updated_at=now - timedelta(days=11 + idx),
        ))
    db.commit()
    db.close()

    admin = _login_staff(app, "admin_user", "admin-password-123")
    intel = admin.get("/api/maintenance/recommendations").json()
    recs = {r["recommendation_key"]: r for r in intel["recommendations"]}

    high_rec = recs["12951:B3:Electrical"]
    low_rec = recs["12951:S4:Cleanliness"]
    assert high_rec["risk_score"] > low_rec["risk_score"]
    assert high_rec["risk_level"] in {"Critical", "High"}
    assert high_rec["score_breakdown"]["severity_score"] > low_rec["score_breakdown"]["severity_score"]
    assert high_rec["score_breakdown"]["recurrence_score"] > low_rec["score_breakdown"]["recurrence_score"]
    assert "insulation" in high_rec["recommendation"].lower() or "electrical" in high_rec["recommendation"].lower()
    assert high_rec["recent_complaint_ids"][0] == "RISK-HI-0"
    assert high_rec["top_subcategories"][0]["subcategory"] == "Possible electrical hazard"
    # Privacy check: no passenger PII exposed in supporting evidence
    assert "pax1@example.in" not in str(high_rec)

    # Frequently affected multi-category coach B3 is flagged for depot inspection
    flagged = {f"{f['train_number']}:{f['coach_number']}": f for f in intel["flagged_coaches"]}
    assert "12951:B3" in flagged
    assert flagged["12951:B3"]["flagged_for_inspection"] is True
    assert flagged["12951:B3"]["incident_count"] == 4
    assert sorted(flagged["12951:B3"]["categories_affected"]) == ["Cleanliness", "Electrical"]
    assert "12951:S4" not in flagged


def test_admin_acknowledge_dismiss_rbac_and_retrigger(maintenance_client):
    app, session_factory = maintenance_client
    now = datetime.now(timezone.utc)
    db = session_factory()
    for idx in range(2):
        db.add(Complaint(
            complaint_id=f"ACT-{idx}",
            passenger_user_id=idx + 1,
            train_number="12951",
            coach_number="B5",
            category="Coach Maintenance",
            subcategory="Door damage",
            department="Coach Maintenance",
            severity="High",
            priority_score=80,
            status="Assigned",
            created_at=now - timedelta(days=idx + 1),
            updated_at=now - timedelta(days=idx + 1),
        ))
    db.commit()
    db.close()

    admin = _login_staff(app, "admin_user", "admin-password-123")
    staff = _login_staff(app, "hk_staff", "staff-password-123")
    viewer = _login_staff(app, "viewer_user", "viewer-password-123")
    pax = _login_passenger(app, "pax1@example.in")

    key = "12951:B5:Coach Maintenance"
    # RBAC and validation checks
    assert TestClient(app).post("/api/admin/maintenance/recommendations/action", json={"recommendation_key": key, "status": "acknowledged", "reason": "Inspection ordered"}).status_code == 401
    assert pax.post("/api/admin/maintenance/recommendations/action", json={"recommendation_key": key, "status": "acknowledged", "reason": "Inspection ordered"}).status_code == 403
    assert staff.post("/api/admin/maintenance/recommendations/action", json={"recommendation_key": key, "status": "acknowledged", "reason": "Inspection ordered"}).status_code == 403
    assert viewer.post("/api/admin/maintenance/recommendations/action", json={"recommendation_key": key, "status": "acknowledged", "reason": "Inspection ordered"}).status_code == 403
    assert admin.post("/api/admin/maintenance/recommendations/action", json={"recommendation_key": key, "status": "acknowledged", "reason": "ok"}).status_code == 422

    # Acknowledge
    ack = admin.post(
        "/api/admin/maintenance/recommendations/action",
        json={"recommendation_key": key, "status": "acknowledged", "reason": "Depot carriage team inspecting B5 sliding door at next terminal"},
    )
    assert ack.status_code == 200
    assert ack.json()["status"] == "acknowledged"
    assert ack.json()["acted_by"] == "admin_user"
    assert ack.json()["incident_count_at_action"] == 2

    intel_ack = admin.get("/api/maintenance/recommendations").json()
    assert intel_ack["recommendations"][0]["review_status"] == "acknowledged"
    assert "Depot carriage team" in intel_ack["recommendations"][0]["review_reason"]

    # Dismiss
    dismiss = admin.post(
        "/api/admin/maintenance/recommendations/action",
        json={"recommendation_key": key, "status": "dismissed", "reason": "Duplicate coach typo corrected in depot log"},
    )
    assert dismiss.status_code == 200
    assert admin.get("/api/maintenance/recommendations?include_dismissed=false").json()["recommendations"] == []
    assert admin.get("/api/maintenance/recommendations?include_dismissed=true").json()["recommendations"][0]["review_status"] == "dismissed"

    # New distinct incident re-surfaces dismissed recommendation automatically
    db = session_factory()
    db.add(Complaint(
        complaint_id="ACT-3",
        passenger_user_id=3,
        train_number="12951",
        coach_number="B5",
        category="Coach Maintenance",
        subcategory="Door damage",
        department="Coach Maintenance",
        severity="High",
        priority_score=80,
        status="Submitted",
        created_at=now - timedelta(hours=1),
        updated_at=now - timedelta(hours=1),
    ))
    assert db.query(AuditLog).filter(AuditLog.action == "maintenance_recommendation_acknowledged").count() == 1
    db.commit()
    db.close()

    resurfaced = admin.get("/api/maintenance/recommendations?include_dismissed=false").json()["recommendations"]
    assert len(resurfaced) == 1
    assert resurfaced[0]["retriggered_after_dismissal"] is True
    assert resurfaced[0]["incident_count"] == 3
