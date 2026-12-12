from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import Complaint, ComplaintDuplicateSuggestion, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification


def _png_bytes():
    buf = BytesIO()
    Image.new("RGB", (2, 2), "navy").save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def dup_client(tmp_path, monkeypatch):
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
        text = (description or "").lower()
        if "chest pain" in text or "unconscious" in text:
            cls = Classification("Medical Assistance", "Medical emergency", "Critical", 100, "Railway Emergency Control / Relevant Safety Team", 0.90, "Medical emergency.", ["chest pain"])
        elif "fire" in text or "smoke" in text:
            cls = Classification("Security", "Fire / smoke or electrical safety emergency", "Critical", 100, "Railway Emergency Control / Relevant Safety Team", 0.90, "Fire emergency.", ["fire"])
        elif "dust" in text or "garbage" in text or "trash" in text:
            cls = Classification("Cleanliness", "Garbage disposal", "Medium", 50, "Housekeeping", 0.80, "Garbage issue.", ["garbage"])
        elif "toilet" in text or "washroom" in text or "smell" in text or "dirty" in text:
            cls = Classification("Cleanliness", "Toilet hygiene", "Medium", 50, "Housekeeping", 0.80, "Toilet hygiene.", ["toilet"])
        elif "water" in text or "tap" in text:
            cls = Classification("Water Supply", "Washroom water supply", "High", 80, "Water / Sanitation", 0.80, "No water.", ["water"])
        else:
            cls = Classification("Other", "General complaint", "Medium", 50, "General Helpdesk", 0.35, "General.", [])
        return {
            "classification": cls,
            "category": cls.category,
            "subcategory": cls.subcategory,
            "severity": cls.severity,
            "priority_score": cls.priority_score,
            "department": cls.department,
            "confidence": cls.confidence,
            "confidence_info": {"score": cls.confidence, "basis": "keyword_rule_heuristic", "model_scores": {}, "explanation": "Test stub."},
            "evidence_sources": ["description"],
            "manual_review_required": False,
            "summary": cls.summary,
            "processing_notes": [],
            "transcript": "",
            "ocr_text": "",
            "metadata": {},
            "vision_labels": [],
            "evidence_statuses": [],
            "ai_method": "keyword_baseline",
        }

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True)
    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    monkeypatch.setattr(main.settings, "session_secret", "dup-test-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.settings, "duplicate_window_hours", 24)
    monkeypatch.setattr(main.settings, "duplicate_similarity_threshold", 0.55)
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin"),
        StaffUser(username="viewer_user", password_hash=hash_password("viewer-password-123"), role="viewer"),
        StaffUser(username="hk_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="elec_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Electrical", available=True),
    ])
    db.commit()
    db.close()

    with TestClient(main.app) as client:
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


def _register_passenger(email):
    client = TestClient(main.app)
    assert client.post("/api/passenger/register", json={"email": email, "password": "secure-passphrase-123"}).status_code == 201
    return client


def test_incident_grouping_schema_migration_preserves_existing_complaints(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE complaints (id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) NOT NULL)")
        connection.exec_driver_sql("INSERT INTO complaints (complaint_id) VALUES ('RM-OLD-DUP')")
    monkeypatch.setattr(database, "engine", engine)

    database.migrate_incident_grouping_schema()

    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT complaint_id, incident_group_id FROM complaints").one()
    assert row == ("RM-OLD-DUP", None)
    engine.dispose()


def test_matching_duplicate_suggestion_and_non_destructive_grouping(dup_client):
    _, _ = dup_client
    p1 = _register_passenger("p1@example.in")
    p2 = _register_passenger("p2@example.in")

    c1 = p1.post(
        "/api/complaints",
        data={
            "passenger_name": "Passenger One",
            "passenger_contact": "9999900001",
            "train_number": "12951",
            "coach_number": "B-02",
            "seat_number": "12",
            "journey_date": "2026-12-12",
            "description": "The washroom toilet is dirty and smells awful",
        },
        files=[("files", ("p1.png", _png_bytes(), "image/png"))],
    ).json()

    c2 = p2.post(
        "/api/complaints",
        data={
            "passenger_name": "Passenger Two",
            "passenger_contact": "9999900002",
            "train_number": "Train #12951",
            "coach_number": "b2",
            "seat_number": "45",
            "journey_date": "2026-12-12",
            "description": "Toilet inside the bathroom is filthy and stinking badly",
        },
        files=[("files", ("p2.png", _png_bytes(), "image/png"))],
    ).json()

    assert c1["complaint_id"] != c2["complaint_id"]
    assert len(c1["attachments"]) == 1 and len(c2["attachments"]) == 1

    staff = TestClient(main.app)
    assert staff.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200
    dups = staff.get(f"/api/complaints/{c2['complaint_id']}/duplicates")
    assert dups.status_code == 200
    suggestions = dups.json()["suggestions"]
    assert len(suggestions) == 1
    assert suggestions[0]["other_complaint_id"] == c1["complaint_id"]
    assert suggestions[0]["status"] == "pending"
    assert any("12951" in r for r in suggestions[0]["match_reasons"])
    assert any("B2" in r for r in suggestions[0]["match_reasons"])

    confirmed = staff.post(f"/api/complaints/{c2['complaint_id']}/duplicates/{suggestions[0]['id']}/confirm")
    assert confirmed.status_code == 200
    grp = confirmed.json()["incident_group"]
    assert grp["incident_id"].startswith("INC-")
    assert grp["affected_passengers_count"] == 2
    assert grp["related_complaints_count"] == 2
    assert set(grp["related_complaint_ids"]) == {c1["complaint_id"], c2["complaint_id"]}

    # Each passenger keeps their own complaint ID, attachments, and zero PII/IDs leaked from other passengers
    track1 = p1.get(f"/api/complaints/{c1['complaint_id']}").json()
    track2 = p2.get(f"/api/complaints/{c2['complaint_id']}").json()
    assert track1["incident_group"]["incident_id"] == grp["incident_id"]
    assert track1["incident_group"]["affected_passengers_count"] == 2
    assert track1["incident_group"]["related_complaint_ids"] == []
    assert track2["incident_group"]["related_complaint_ids"] == []
    assert "Passenger One" not in json.dumps(track2)
    assert p1.get(f"/api/complaints/{c1['complaint_id']}/attachments/{c1['attachments'][0]['id']}").status_code == 200
    assert p2.get(f"/api/complaints/{c2['complaint_id']}/attachments/{c2['attachments'][0]['id']}").status_code == 200


def test_false_positives_and_different_journeys_do_not_match(dup_client):
    _, session_factory = dup_client
    p1 = _register_passenger("fp1@example.in")
    p2 = _register_passenger("fp2@example.in")

    base = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()

    # Different train
    diff_train = p2.post("/api/complaints", data={
        "train_number": "12952", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()
    # Different journey date
    diff_date = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-13",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()
    # Different coach
    diff_coach = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B4", "journey_date": "2026-12-12",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()
    # Same train+coach+category but different subcategory & unrelated issue text
    diff_issue = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Overflowing garbage dust bin near aisle",
    }).json()

    # Expired window (>24h ago)
    db = session_factory()
    old_c = db.query(Complaint).filter_by(complaint_id=base["complaint_id"]).one()
    old_c.created_at = datetime.now(timezone.utc) - timedelta(hours=30)
    db.commit()
    expired_match = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()

    admin = TestClient(main.app)
    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    for item in (diff_train, diff_date, diff_coach, diff_issue, expired_match):
        assert admin.get(f"/api/complaints/{item['complaint_id']}/duplicates").json()["suggestions"] == []
    db.close()


def test_critical_and_medical_complaints_are_never_grouped_or_suppressed(dup_client):
    _ = dup_client
    p1 = _register_passenger("crit1@example.in")
    p2 = _register_passenger("crit2@example.in")

    m1 = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Passenger has chest pain and breathing difficulty",
    }).json()
    m2 = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Passenger has chest pain and appears unconscious",
    }).json()
    f1 = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Smoke and fire seen inside the coach",
    }).json()
    f2 = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Smoke and fire in coach B2",
    }).json()

    admin = TestClient(main.app)
    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    for item in (m1, m2, f1, f2):
        assert item["severity"] == "Critical"
        dups = admin.get(f"/api/complaints/{item['complaint_id']}/duplicates").json()
        assert dups["suggestions"] == []
        assert dups["incident_group"] is None


def test_resolution_propagation_independent_reopen_feedback_rejection_and_access_control(dup_client):
    _ = dup_client
    p1 = _register_passenger("res1@example.in")
    p2 = _register_passenger("res2@example.in")

    c1 = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "The washroom toilet is dirty and smells awful",
    }).json()
    c2 = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Washroom toilet is dirty and stinking",
    }).json()

    admin = TestClient(main.app)
    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    sug_id = admin.get(f"/api/complaints/{c2['complaint_id']}/duplicates").json()["suggestions"][0]["id"]

    # Access control: passenger, viewer, and unassigned staff cannot confirm/reject
    assert p1.get(f"/api/complaints/{c1['complaint_id']}/duplicates").status_code == 403
    assert p1.post(f"/api/complaints/{c2['complaint_id']}/duplicates/{sug_id}/confirm").status_code == 403
    viewer = TestClient(main.app)
    assert viewer.post("/api/staff/login", json={"username": "viewer_user", "password": "viewer-password-123"}).status_code == 200
    assert viewer.post(f"/api/complaints/{c2['complaint_id']}/duplicates/{sug_id}/confirm").status_code == 403
    other_staff = TestClient(main.app)
    assert other_staff.post("/api/staff/login", json={"username": "elec_staff", "password": "staff-password-123"}).status_code == 200
    assert other_staff.post(f"/api/complaints/{c2['complaint_id']}/duplicates/{sug_id}/confirm").status_code == 403

    # Confirm grouping
    assert admin.post(f"/api/complaints/{c2['complaint_id']}/duplicates/{sug_id}/confirm").status_code == 200

    # Resolving c1 propagates Resolved to c2 safely
    assert admin.patch(f"/api/complaints/{c1['complaint_id']}/status", json={"status": "Under Review"}).status_code == 200
    assert admin.patch(
        f"/api/complaints/{c1['complaint_id']}/status",
        json={"status": "Resolved", "resolution_note": "Cleaned washroom and checked water supply in coach B2."},
    ).status_code == 200
    assert p1.get(f"/api/complaints/{c1['complaint_id']}").json()["status"] == "Resolved"
    assert p2.get(f"/api/complaints/{c2['complaint_id']}").json()["status"] == "Resolved"

    # Confirmation, feedback and reopening remain strictly independent per passenger
    assert p2.post(f"/api/complaints/{c2['complaint_id']}/feedback", json={"feedback": "Too early"}).status_code == 409
    assert p1.post(f"/api/complaints/{c1['complaint_id']}/confirm-resolution", json={"accepted": True}).status_code == 200
    assert p1.post(f"/api/complaints/{c1['complaint_id']}/feedback", json={"feedback": "Thank you, fixed quickly"}).status_code == 200
    assert p2.get(f"/api/complaints/{c2['complaint_id']}").json()["status"] == "Resolved"
    reopened = p2.post(f"/api/complaints/{c2['complaint_id']}/reopen", json={"reason": "Toilet is still dirty near my berth"})
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "In Progress"
    assert p1.get(f"/api/complaints/{c1['complaint_id']}").json()["status"] == "Closed"

    # Admin analytics reflects grouped incidents
    inc_metrics = admin.get("/api/analytics").json()["incident_metrics"]
    assert inc_metrics["total_incident_groups"] == 1
    assert inc_metrics["active_incident_groups"] == 1
    assert inc_metrics["grouped_complaints"] == 2
    assert inc_metrics["confirmed_duplicate_suggestions"] == 1

    # Third complaint suggestion can be rejected cleanly without grouping
    c3 = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Washroom toilet is dirty again",
    }).json()
    c3_dups = admin.get(f"/api/complaints/{c3['complaint_id']}/duplicates").json()["suggestions"]
    assert len(c3_dups) >= 1
    rej = admin.post(f"/api/complaints/{c3['complaint_id']}/duplicates/{c3_dups[0]['id']}/reject")
    assert rej.status_code == 200
    assert rej.json()["status"] == "rejected"
    assert p1.get(f"/api/complaints/{c3['complaint_id']}").json()["incident_group"] is None
