from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import io
import warnings

from PIL import Image
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import AuditLog, Complaint, IncidentGroup, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.sla import run_sla_escalations


@pytest.fixture
def audit_e2e_env(monkeypatch, tmp_path):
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

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(main.settings, "session_secret", "audit-e2e-session-secret-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("AdminSecret1234!"), role="admin", enabled=True, available=True),
        StaffUser(username="house_staff", password_hash=hash_password("StaffSecret1234!"), role="staff", department="Housekeeping", enabled=True, available=True),
        StaffUser(username="elec_staff", password_hash=hash_password("StaffSecret1234!"), role="staff", department="Electrical", enabled=True, available=True),
        StaffUser(username="viewer_user", password_hash=hash_password("ViewerSecret1234!"), role="viewer", enabled=True, available=True),
    ])
    db.commit()
    db.close()

    try:
        yield main.app, testing_session
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def _png_bytes(color: str = "red") -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (32, 32), color).save(buf, format="PNG")
    return buf.getvalue()


def test_full_normal_e2e_complaint_lifecycle_and_audit_trail(audit_e2e_env):
    app, testing_session = audit_e2e_env
    pax = TestClient(app)
    staff = TestClient(app)
    admin = TestClient(app)

    # 1. Passenger registration & login
    reg = pax.post("/api/passenger/register", json={"email": "e2epax@example.com", "password": "PassengerPass123!"})
    assert reg.status_code == 201
    assert pax.get("/api/auth/session").json()["email"] == "e2epax@example.com"

    # 2-5. Submit multimedia complaint -> AI analysis -> Auto department & staff assignment
    created = pax.post(
        "/api/complaints",
        data={
            "description": "The ceiling fan is not working in hot weather",
            "train_number": "12951",
            "coach_number": "B2",
            "seat_number": "18",
        },
        files=[("files", ("coach_photo.png", _png_bytes("navy"), "image/png"))],
    )
    assert created.status_code == 200, created.text
    c_data = created.json()
    cid = c_data["complaint_id"]
    assert c_data["category"] == "Electrical"
    assert c_data["department"] == "Electrical"
    assert c_data["assigned_to"] == "elec_staff"
    assert c_data["status"] == "Assigned"
    assert len(c_data["attachments"]) == 1
    att_id = c_data["attachments"][0]["id"]

    # 6. Staff logs in, views complaint and retrieves media attachment with HTTP Range support
    assert staff.post("/api/staff/login", json={"username": "elec_staff", "password": "StaffSecret1234!"}).status_code == 200
    queue = staff.get("/api/complaints?paginated=true").json()
    assert [row["complaint_id"] for row in queue["items"]] == [cid]

    media_range = staff.get(
        f"/api/complaints/{cid}/attachments/{att_id}",
        headers={"Range": "bytes=0-15"},
    )
    assert media_range.status_code == 206
    assert len(media_range.content) == 16

    # 7. Staff submits HITL AI correction (preserves original ai_predicted_* fields)
    corr = staff.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Fan & ventilation fault",
            "severity": "High",
            "department": "Electrical",
            "reason": "Verified broken regulator in coach B2",
        },
    )
    assert corr.status_code == 200
    assert corr.json()["ai_corrected"] is True
    assert corr.json()["ai_predicted_severity"] == "Medium"
    assert corr.json()["severity"] == "High"

    # 8-9. Staff moves complaint to In Progress -> Passenger receives update notification
    prog = staff.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress", "human_reviewed": True})
    assert prog.status_code == 200
    pax_notifs = pax.get("/api/notifications").json()
    assert any(n["complaint_id"] == cid and "In Progress" in n["message"] for n in pax_notifs)

    # 10. Staff resolves complaint with resolution note + resolution photo evidence
    resolved = staff.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Replaced faulty fan capacitor and verified airflow.", "propagate_to_incident": "true"},
        files=[("files", ("fixed_fan.png", _png_bytes("green"), "image/png"))],
    )
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "Resolved"
    assert resolved.json()["passenger_confirmation_status"] == "pending"

    # 11a. Passenger rejects & reopens -> staff notified, reopen_count == 1
    reopened = pax.post(
        f"/api/complaints/{cid}/reopen",
        json={"reason": "Fan stops again after two minutes of operation."},
    )
    assert reopened.status_code == 200
    assert reopened.json()["status"] == "In Progress"
    assert reopened.json()["reopen_count"] == 1
    assert any(n["complaint_id"] == cid for n in staff.get("/api/notifications").json())

    # 11b. Admin filter ?reopened=true locates this complaint accurately
    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "AdminSecret1234!"}).status_code == 200
    reopened_list = admin.get("/api/complaints?reopened=true").json()
    assert [row["complaint_id"] for row in reopened_list] == [cid]

    # 11c. Staff resolves again -> Passenger accepts & closes -> Submits feedback
    assert staff.post(
        f"/api/complaints/{cid}/resolve",
        data={"resolution_note": "Replaced complete overhead fan motor assembly."},
    ).status_code == 200
    accepted = pax.post(f"/api/complaints/{cid}/confirm-resolution", json={"accepted": True})
    assert accepted.status_code == 200
    assert accepted.json()["status"] == "Closed"

    fb = pax.post(f"/api/complaints/{cid}/feedback", json={"feedback": "Thank you, fixed quickly after motor swap."})
    assert fb.status_code == 200
    assert fb.json()["sentiment"] == "Positive"

    # 12-13. Admin analytics and audit history reflect accurate DB state
    analytics = admin.get("/api/analytics").json()
    assert analytics["total_complaints"] == 1
    assert analytics["resolved_complaints"] == 1
    assert analytics["reopened_complaints"] == 1
    assert analytics["ai_review_metrics"]["corrected_complaints"] == 1

    audit = admin.get("/api/audit?limit=50").json()
    actions = {entry["action"] for entry in audit}
    assert {"complaint_ai_corrected", "complaint_status_updated", "complaint_resolved", "complaint_reopened_by_passenger", "complaint_resolution_accepted"} <= actions


def test_chatbot_e2e_registration_and_post_submission_tracking(audit_e2e_env):
    app, _ = audit_e2e_env
    pax = TestClient(app)
    staff = TestClient(app)

    assert pax.post("/api/passenger/register", json={"email": "chate2e@example.com", "password": "PassengerPass123!"}).status_code == 201
    assert staff.post("/api/staff/login", json={"username": "elec_staff", "password": "StaffSecret1234!"}).status_code == 200

    # Help -> Issue -> Journey -> Correction -> Confirm -> Track
    h = pax.post("/api/chatbot", json={"message": "How do I register a complaint?"}).json()
    conv_id = h["conversation_id"]
    assert h["intent"] == "app_usage_help"

    s1 = pax.post("/api/chatbot", json={"conversation_id": conv_id, "message": "Fan is not working in B2"}).json()
    assert s1["detected_category"] == "Electrical"
    assert s1["collected"]["coach_number"] == "B2"

    s2 = pax.post("/api/chatbot", json={"conversation_id": conv_id, "message": "Train 12951"}).json()
    assert s2["stage"] == "await_confirmation"

    sub = pax.post("/api/chatbot", json={"conversation_id": conv_id, "action": "confirm"}).json()
    assert sub["stage"] == "submitted"
    cid = sub["complaint_id"]
    assert cid and cid.startswith("RM-")

    # Staff updates status to In Progress -> Passenger asks chatbot right inside same thread
    assert staff.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress", "human_reviewed": True}).status_code == 200
    status_res = pax.post("/api/chatbot", json={"conversation_id": conv_id, "message": "What is the status of my complaint?"}).json()
    assert status_res["track_complaint_id"] == cid
    assert "In Progress" in status_res["reply"]


def test_audit_scoping_incident_serialization_sla_and_idempotency_fixes(audit_e2e_env):
    app, testing_session = audit_e2e_env
    admin = TestClient(app)
    house_staff = TestClient(app)
    elec_staff = TestClient(app)
    pax = TestClient(app)

    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "AdminSecret1234!"}).status_code == 200
    assert house_staff.post("/api/staff/login", json={"username": "house_staff", "password": "StaffSecret1234!"}).status_code == 200
    assert elec_staff.post("/api/staff/login", json={"username": "elec_staff", "password": "StaffSecret1234!"}).status_code == 200
    assert pax.post("/api/passenger/register", json={"email": "scope@example.com", "password": "PassengerPass123!"}).status_code == 201

    # Idempotent submission check
    idem_key = "offline-key-1234567890"
    r1 = pax.post(
        "/api/complaints",
        data={"description": "Dirty toilet in coach S3", "train_number": "12951", "coach_number": "S3", "idempotency_key": idem_key},
    )
    r2 = pax.post(
        "/api/complaints",
        data={"description": "Dirty toilet in coach S3", "train_number": "12951", "coach_number": "S3", "idempotency_key": idem_key},
    )
    assert r1.status_code == 200 and r2.status_code == 200
    assert r1.json()["complaint_id"] == r2.json()["complaint_id"]
    assert r2.headers.get("X-Idempotency-Replayed") == "true"
    c_house_id = r1.json()["complaint_id"]

    # Create a grouped Housekeeping incident in DB + unrelated Electrical complaint
    db = testing_session()
    c_house = db.query(Complaint).filter(Complaint.complaint_id == c_house_id).one()
    grp = IncidentGroup(
        incident_id="INC-AUDIT-01",
        primary_complaint_id=c_house_id,
        title="Housekeeping issue",
        category="Cleanliness",
        subcategory="Toilet hygiene",
        department="Housekeeping",
        train_number_norm="12951",
        coach_number_norm="S3",
        status="Open",
        created_by="admin_user",
    )
    db.add(grp)
    db.flush()
    c_house.incident_group_id = grp.id
    # Also create an overdue open complaint and test SLA escalation idempotency
    c_house.sla_deadline = datetime.now(timezone.utc) - timedelta(minutes=20)
    db.add(AuditLog(actor="admin_user", action="staff_user_updated", details='{"username":"elec_staff"}'))
    db.commit()
    db.close()

    # Bug 4 regression: Complaint serialization with incident_group emits zero Pydantic serializer warnings
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        list_res = admin.get("/api/complaints?paginated=true")
        assert list_res.status_code == 200
        assert list_res.json()["items"][0]["incident_group"]["incident_id"] == "INC-AUDIT-01"
    pydantic_warns = [w for w in caught if "PydanticSerializationUnexpectedValue" in str(w.message)]
    assert pydantic_warns == []

    # Bug 1 regression: elec_staff must NOT see Housekeeping's incident group in /api/analytics or Housekeeping audit events
    elec_metrics = elec_staff.get("/api/analytics").json()
    assert elec_metrics["incident_metrics"]["active_incident_groups"] == 0
    assert elec_metrics["incident_metrics"]["top_incidents"] == []
    elec_audit = elec_staff.get("/api/audit").json()
    assert all(entry["complaint_id"] != c_house_id and entry["action"] != "staff_user_updated" for entry in elec_audit)

    # SLA check escalates once and never duplicates on repeat run
    db = testing_session()
    sla_run1 = run_sla_escalations(db, actor="sla_test")
    sla_run2 = run_sla_escalations(db, actor="sla_test")
    db.close()
    assert sla_run1["escalated_count"] == 1
    assert sla_run2["escalated_count"] == 0

    # Bug 5 regression: assignment on Submitted transitions Submitted->Assigned; Closed cannot be reassigned
    db = testing_session()
    c_unassigned = Complaint(complaint_id="RM-TEST-UNASSIGNED", category="Electrical", department="Electrical", status="Submitted")
    c_closed = Complaint(complaint_id="RM-TEST-CLOSED", category="Electrical", department="Electrical", status="Closed")
    db.add_all([c_unassigned, c_closed])
    db.commit()
    db.close()

    assigned_res = admin.patch("/api/complaints/RM-TEST-UNASSIGNED/assignment", json={"assigned_to": "elec_staff", "department": "Electrical"})
    assert assigned_res.status_code == 200
    assert assigned_res.json()["status"] == "Assigned"

    closed_res = admin.patch("/api/complaints/RM-TEST-CLOSED/assignment", json={"assigned_to": "elec_staff", "department": "Electrical"})
    assert closed_res.status_code == 409
