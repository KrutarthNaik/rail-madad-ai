from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import Complaint, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification


def _png_bytes(color="navy"):
    buf = BytesIO()
    Image.new("RGB", (6, 6), color).save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def resolution_client(tmp_path, monkeypatch):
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
        low = (description or "").lower()
        if "medical" in low or "injured" in low or "doctor" in low:
            cat, sub, sev, dept = "Medical Assistance", "Emergency", "Critical", "Medical Assistance"
        elif "security" in low or "theft" in low:
            cat, sub, sev, dept = "Security", "Safety Issue", "High", "Railway Protection Force (RPF)"
        else:
            cat, sub, sev, dept = "Cleanliness", "Dirty Washroom", "High", "Housekeeping"
        return {
            "classification": Classification(cat, sub, sev, 85, dept, 0.91, "Verified AI summary", ["verified"]),
            "summary": "Verified AI summary",
            "confidence_info": {"overall_confidence": 0.91, "is_heuristic": False},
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
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin", available=False),
        StaffUser(username="hk_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="other_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=False),
        StaffUser(username="med_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Medical Assistance", available=True),
        StaffUser(username="viewer_user", password_hash=hash_password("viewer-password-123"), role="viewer", available=False),
    ])
    db.commit()
    db.close()

    try:
        yield main.app, testing_session
    finally:
        main.app.dependency_overrides.clear()


def _register_passenger(app, email, password="passenger-password-123"):
    client = TestClient(app)
    assert client.post("/api/passenger/register", json={"email": email, "password": password}).status_code == 201
    return client


def _login_staff(app, username, password):
    client = TestClient(app)
    assert client.post("/api/staff/login", json={"username": username, "password": password}).status_code == 200
    return client


def test_verified_resolution_migration_preserves_legacy_rows(monkeypatch):
    legacy_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with legacy_engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE complaints ("
            "id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) UNIQUE, category VARCHAR(80), "
            "subcategory VARCHAR(100), severity VARCHAR(20), department VARCHAR(100), status VARCHAR(40))"
        ))
        conn.execute(text(
            "CREATE TABLE complaint_attachments ("
            "id INTEGER PRIMARY KEY, complaint_pk INTEGER, filename VARCHAR(255), "
            "media_type VARCHAR(20), content_type VARCHAR(120), size_bytes INTEGER, storage_path VARCHAR(500))"
        ))
        conn.execute(text(
            "INSERT INTO complaints (id, complaint_id, category, subcategory, severity, department, status) "
            "VALUES (1, 'RM-LEGACY-1', 'Cleanliness', 'Toilet', 'High', 'Housekeeping', 'Assigned')"
        ))
        conn.execute(text(
            "INSERT INTO complaint_attachments (id, complaint_pk, filename, media_type, content_type, size_bytes, storage_path) "
            "VALUES (1, 1, 'old.png', 'image', 'image/png', 100, 'old.png')"
        ))

    monkeypatch.setattr(database, "engine", legacy_engine)
    database.migrate_verified_resolution_schema()

    inspector = inspect(legacy_engine)
    assert "complaint_resolution_records" in inspector.get_table_names()
    c_cols = {col["name"] for col in inspector.get_columns("complaints")}
    a_cols = {col["name"] for col in inspector.get_columns("complaint_attachments")}
    assert {"resolution_note", "resolved_by", "resolved_at", "resolution_cycle", "passenger_confirmation_status", "reopen_count"} <= c_cols
    assert {"attachment_kind", "uploaded_by", "resolution_cycle"} <= a_cols
    with legacy_engine.connect() as conn:
        row = conn.execute(text("SELECT complaint_id, resolution_cycle, reopen_count FROM complaints WHERE id = 1")).one()
        att = conn.execute(text("SELECT attachment_kind FROM complaint_attachments WHERE id = 1")).one()
        assert row == ("RM-LEGACY-1", 0, 0)
        assert att == ("complaint",)


def test_resolution_note_required_evidence_upload_and_permissions(resolution_client):
    app, _ = resolution_client
    p1 = _register_passenger(app, "pax1@example.in")
    p2 = _register_passenger(app, "pax2@example.in")
    hk = _login_staff(app, "hk_staff", "staff-password-123")
    other_staff = _login_staff(app, "other_staff", "staff-password-123")
    viewer = _login_staff(app, "viewer_user", "viewer-password-123")
    admin = _login_staff(app, "admin_user", "admin-password-123")

    created = p1.post(
        "/api/complaints",
        data={"train_number": "12951", "coach_number": "B2", "description": "Dirty toilet in coach B2"},
        files=[("files", ("before.png", _png_bytes("red"), "image/png"))],
    )
    assert created.status_code == 200
    cid = created.json()["complaint_id"]
    assert hk.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"}).status_code == 200

    # Staff without assignment or viewer cannot resolve
    assert other_staff.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "Cleaned toilet"}).status_code == 403
    assert viewer.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "Cleaned toilet"}).status_code == 403

    # Missing or short resolution note is rejected even via PATCH /status
    assert hk.patch(f"/api/complaints/{cid}/status", json={"status": "Resolved"}).status_code == 422
    assert hk.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "ok"}).status_code == 422

    # Invalid resolution attachment file is rejected cleanly without changing status
    bad_file = hk.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Cleaned toilet thoroughly."},
        files=[("files", ("script.exe", b"MZ-invalid", "application/octet-stream"))],
    )
    assert bad_file.status_code == 400
    assert p1.get(f"/api/complaints/{cid}").json()["status"] == "In Progress"

    # Assigned staff resolves with note + photographic evidence
    resolved = hk.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Sanitized toilet and restored water supply."},
        files=[("files", ("after.png", _png_bytes("green"), "image/png"))],
    )
    assert resolved.status_code == 200
    body = resolved.json()
    assert body["status"] == "Resolved"
    assert body["resolved_by"] == "hk_staff"
    assert body["resolution_note"] == "Sanitized toilet and restored water supply."
    assert body["resolution_cycle"] == 1
    assert body["passenger_confirmation_status"] == "pending"
    assert [att["attachment_kind"] for att in body["attachments"]] == ["complaint", "resolution"]
    res_att_id = body["attachments"][1]["id"]
    orig_att_id = body["attachments"][0]["id"]

    # Duplicate resolution confirmation requests are blocked
    assert hk.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "Duplicate note"}).status_code == 409
    assert admin.patch(f"/api/complaints/{cid}/status", json={"status": "Resolved", "resolution_note": "Duplicate"}).status_code == 409
    # Staff cannot bypass passenger confirmation by closing directly
    assert admin.patch(f"/api/complaints/{cid}/status", json={"status": "Closed"}).status_code == 409

    # Evidence retrieval permissions apply equally to original and resolution files
    assert p1.get(f"/api/complaints/{cid}/attachments/{orig_att_id}").status_code == 200
    assert p1.get(f"/api/complaints/{cid}/attachments/{res_att_id}").status_code == 200
    assert hk.get(f"/api/complaints/{cid}/attachments/{res_att_id}").status_code == 200
    assert admin.get(f"/api/complaints/{cid}/attachments/{res_att_id}").status_code == 200
    assert p2.get(f"/api/complaints/{cid}/attachments/{res_att_id}").status_code == 404
    assert other_staff.get(f"/api/complaints/{cid}/attachments/{res_att_id}").status_code == 404


def test_sensitive_categories_do_not_require_resolution_photos(resolution_client):
    app, _ = resolution_client
    p1 = _register_passenger(app, "medpax@example.in")
    med = _login_staff(app, "med_staff", "staff-password-123")

    created = p1.post("/api/complaints", data={"train_number": "12951", "description": "Medical emergency, passenger injured in B1"})
    assert created.status_code == 200
    data = created.json()
    assert data["category"] == "Medical Assistance"
    assert data["resolution_evidence_optional_reason"]
    cid = data["complaint_id"]

    assert med.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"}).status_code == 200
    resolved = med.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "Doctor attended passenger at Vadodara junction."})
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "Resolved"
    assert resolved.json()["attachments"] == []


def test_passenger_accept_closes_complaint_and_enables_feedback(resolution_client):
    app, _ = resolution_client
    p1 = _register_passenger(app, "accept1@example.in")
    p2 = _register_passenger(app, "other@example.in")
    hk = _login_staff(app, "hk_staff", "staff-password-123")

    cid = p1.post("/api/complaints", data={"description": "Dirty floor in B3"}).json()["complaint_id"]
    assert hk.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"}).status_code == 200
    assert hk.post(f"/api/complaints/{cid}/resolve", data={"resolution_note": "Mopped coach B3 corridor."}).status_code == 200

    # Feedback is blocked until complaint is accepted & closed
    assert p1.post(f"/api/complaints/{cid}/feedback", json={"feedback": "Helpful"}).status_code == 409
    # Unrelated passenger cannot confirm
    assert p2.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": True}).status_code == 404

    accepted = p1.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": True})
    assert accepted.status_code == 200
    closed = accepted.json()
    assert closed["status"] == "Closed"
    assert closed["passenger_confirmation_status"] == "accepted"
    assert closed["progress_percent"] == 100
    assert closed["resolution_history"][0]["confirmation_status"] == "accepted"

    # Duplicate accept or reopen after closing is blocked
    assert p1.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": True}).status_code == 409
    assert p1.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": False, "reason": "Late mind change"}).status_code == 409

    # Feedback is now permitted
    fb = p1.post(f"/api/complaints/{cid}/feedback", json={"feedback": "Very quick response, thank you"})
    assert fb.status_code == 200
    assert fb.json()["sentiment"] == "Positive"


def test_passenger_reject_reopens_restores_sla_preserves_history_and_notifies(resolution_client):
    app, session_factory = resolution_client
    p1 = _register_passenger(app, "reopen@example.in")
    hk = _login_staff(app, "hk_staff", "staff-password-123")
    admin = _login_staff(app, "admin_user", "admin-password-123")

    cid = p1.post("/api/complaints", data={"description": "Washroom tap leaking heavily"}).json()["complaint_id"]
    assert hk.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"}).status_code == 200

    # Simulate past SLA breach before Cycle 1 resolution
    db = session_factory()
    row = db.query(Complaint).filter(Complaint.complaint_id == cid).first()
    old_deadline = datetime.now(timezone.utc) - timedelta(hours=2)
    row.sla_deadline = old_deadline
    row.sla_escalated_at = datetime.now(timezone.utc) - timedelta(hours=1)
    row.sla_escalation_reason = "SLA overdue"
    db.commit()
    db.close()

    # Cycle 1 resolution with attachment
    res1 = hk.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Cycle 1: tightened sink valve."},
        files=[("files", ("cycle1.png", _png_bytes("blue"), "image/png"))],
    )
    assert res1.status_code == 200

    # Reject requires meaningful reason (>= 5 chars)
    assert p1.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": False, "reason": "no"}).status_code == 422

    rejected = p1.post(
        f"/api/complaints/{cid}/confirm-resolution",
        json={"accepted": False, "reason": "Sink valve is still leaking onto floor"},
    )
    assert rejected.status_code == 200
    reopened = rejected.json()
    assert reopened["status"] == "In Progress"
    assert reopened["reopen_count"] == 1
    assert reopened["passenger_confirmation_status"] == "rejected"
    assert reopened["sla_escalated_at"] is None
    restored_deadline = datetime.fromisoformat(reopened["sla_deadline"].replace("Z", "+00:00"))
    if restored_deadline.tzinfo is None:
        restored_deadline = restored_deadline.replace(tzinfo=timezone.utc)
    assert restored_deadline > datetime.now(timezone.utc) + timedelta(minutes=30)

    # Assigned staff and enabled admin both receive reopened notification
    assert any(n["event"] == "reopened" for n in hk.get("/api/notifications").json())
    assert any(n["event"] == "reopened" for n in admin.get("/api/notifications").json())

    # Cycle 2 resolution preserves Cycle 1 history and attachment
    res2 = hk.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Cycle 2: replaced faulty valve washer."},
        files=[("files", ("cycle2.png", _png_bytes("green"), "image/png"))],
    )
    assert res2.status_code == 200
    assert p1.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": True}).status_code == 200

    tracked = p1.get(f"/api/complaints/{cid}").json()
    assert tracked["status"] == "Closed"
    assert len(tracked["resolution_history"]) == 2
    assert tracked["resolution_history"][0]["cycle"] == 1
    assert tracked["resolution_history"][0]["confirmation_status"] == "rejected"
    assert tracked["resolution_history"][0]["rejection_reason"] == "Sink valve is still leaking onto floor"
    assert tracked["resolution_history"][1]["cycle"] == 2
    assert tracked["resolution_history"][1]["confirmation_status"] == "accepted"
    assert [a["filename"] for a in tracked["attachments"]] == ["cycle1.png", "cycle2.png"]


def test_grouped_incident_retains_independent_passenger_confirmation(resolution_client):
    app, _ = resolution_client
    p1 = _register_passenger(app, "g1@example.in")
    p2 = _register_passenger(app, "g2@example.in")
    hk = _login_staff(app, "hk_staff", "staff-password-123")
    admin = _login_staff(app, "admin_user", "admin-password-123")

    c1 = p1.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Toilet is filthy and overflowing in coach B2",
    }).json()["complaint_id"]
    c2 = p2.post("/api/complaints", data={
        "train_number": "12951", "coach_number": "B2", "journey_date": "2026-12-12",
        "description": "Washroom dirty and overflowing in coach B2",
    }).json()["complaint_id"]

    dups = admin.get(f"/api/complaints/{c2}/duplicates").json()["suggestions"]
    assert dups
    assert admin.post(f"/api/complaints/{c2}/duplicates/{dups[0]['id']}/confirm").status_code == 200

    assert hk.patch(f"/api/complaints/{c1}/status", json={"status": "In Progress"}).status_code == 200
    res = hk.post(
        f"/api/complaints/{c1}/resolve",
        data={"resolution_note": "Deep cleaned B2 washroom.", "propagate_to_incident": "true"},
        files=[("files", ("shared_clean.png", _png_bytes("white"), "image/png"))],
    )
    assert res.status_code == 200

    # Both complaints receive Resolved status and resolution evidence, while p2 still has to confirm independently
    t2 = p2.get(f"/api/complaints/{c2}").json()
    assert t2["status"] == "Resolved"
    assert t2["passenger_confirmation_status"] == "pending"
    assert [a["attachment_kind"] for a in t2["attachments"]] == ["resolution"]
    assert p2.get(f"/api/complaints/{c2}/attachments/{t2['attachments'][0]['id']}").status_code == 200

    assert p1.post(f"/api/complaints/{c1}/confirm-resolution", json={"accepted": True}).status_code == 200
    assert p2.get(f"/api/complaints/{c2}").json()["status"] == "Resolved"

    assert p2.post(f"/api/complaints/{c2}/confirm-resolution", json={"accepted": False, "reason": "Smell persists near my seat"}).status_code == 200
    assert p2.get(f"/api/complaints/{c2}").json()["status"] == "In Progress"
    assert p1.get(f"/api/complaints/{c1}").json()["status"] == "Closed"
