from contextlib import asynccontextmanager
import csv
import io
import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import AuditLog, Complaint, ComplaintAssignmentHistory, ComplaintStatusHistory, StaffUser
from app.security import _rate_limit_events, hash_password


@pytest.fixture
def hitl_client(monkeypatch):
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

    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    monkeypatch.setattr(main.settings, "session_secret", "hitl-test-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin"),
        StaffUser(username="viewer_user", password_hash=hash_password("viewer-password-123"), role="viewer"),
        StaffUser(username="hk_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="elec_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Electrical", available=True),
        StaffUser(username="other_hk", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
    ])
    db.commit()
    db.close()

    with TestClient(main.app) as client:
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


def _seed_complaint(session_factory, **overrides):
    db = session_factory()
    defaults = dict(
        complaint_id="RM-HITL-001",
        passenger_name="Ravi Sharma",
        passenger_contact="9876543210",
        train_number="12951",
        coach_number="B2",
        seat_number="35",
        description="Washroom fan sparking and wire loose; call ravi@example.in or 9876543210",
        media_type="image",
        media_filename="coach_photo.png",
        media_path="./uploads/private_photo.png",
        category="Cleanliness",
        subcategory="Toilet hygiene",
        severity="Medium",
        priority_score=50,
        department="Housekeeping",
        ai_predicted_category="Cleanliness",
        ai_predicted_subcategory="Toilet hygiene",
        ai_predicted_severity="Medium",
        ai_predicted_department="Housekeeping",
        ai_confidence=0.45,
        manual_review_required=True,
        ai_method="keyword_baseline",
        status="Assigned",
        assigned_to="hk_staff",
        human_reviewed=False,
    )
    defaults.update(overrides)
    complaint = Complaint(**defaults)
    db.add(complaint)
    db.flush()
    db.add(ComplaintStatusHistory(
        complaint_pk=complaint.id,
        from_status=None,
        to_status=complaint.status,
        actor_username="system",
        note="Seeded for test",
    ))
    db.commit()
    db.refresh(complaint)
    cid = complaint.complaint_id
    db.close()
    return cid


def test_hitl_migration_preserves_legacy_complaints_and_backfills_ai_predictions(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE complaints ("
            "id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) NOT NULL, "
            "category VARCHAR(80), subcategory VARCHAR(100), severity VARCHAR(20), department VARCHAR(100))"
        )
        connection.exec_driver_sql(
            "INSERT INTO complaints (complaint_id, category, subcategory, severity, department) "
            "VALUES ('RM-OLD-1', 'Electrical', 'Fan issue', 'High', 'Electrical')"
        )
    monkeypatch.setattr(database, "engine", engine)

    database.migrate_hitl_correction_schema()

    with engine.connect() as connection:
        row = connection.exec_driver_sql(
            "SELECT ai_predicted_category, ai_predicted_subcategory, ai_predicted_severity, "
            "ai_predicted_department, ai_corrected, corrected_by FROM complaints WHERE complaint_id='RM-OLD-1'"
        ).one()
    assert row == ("Electrical", "Fan issue", "High", "Electrical", 0, None)
    engine.dispose()


def test_correction_permissions_and_required_reason(hitl_client):
    _, session_factory = hitl_client
    cid = _seed_complaint(session_factory)

    payload = {
        "category": "Electrical",
        "subcategory": "Wiring issue",
        "severity": "High",
        "department": "Electrical",
        "reason": "Photo shows exposed wiring in coach B2",
    }

    anon = TestClient(main.app)
    assert anon.patch(f"/api/complaints/{cid}/correction", json=payload).status_code == 401
    assert anon.get("/api/admin/reviewed-export").status_code == 401

    passenger = TestClient(main.app)
    assert passenger.post("/api/passenger/register", json={"email": "p@example.in", "password": "secure-passphrase-123"}).status_code == 201
    assert passenger.patch(f"/api/complaints/{cid}/correction", json=payload).status_code == 403
    assert passenger.get(f"/api/complaints/{cid}/corrections").status_code == 403

    viewer = TestClient(main.app)
    assert viewer.post("/api/staff/login", json={"username": "viewer_user", "password": "viewer-password-123"}).status_code == 200
    assert viewer.patch(f"/api/complaints/{cid}/correction", json=payload).status_code == 403
    assert viewer.get("/api/complaints?review_queue=all").status_code == 403
    assert viewer.get("/api/admin/reviewed-export").status_code == 403

    other_staff = TestClient(main.app)
    assert other_staff.post("/api/staff/login", json={"username": "other_hk", "password": "staff-password-123"}).status_code == 200
    assert other_staff.patch(f"/api/complaints/{cid}/correction", json=payload).status_code == 403
    assert other_staff.get("/api/complaints?review_queue=low_confidence").status_code == 403

    assigned_staff = TestClient(main.app)
    assert assigned_staff.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200
    short_reason = assigned_staff.patch(f"/api/complaints/{cid}/correction", json={**payload, "reason": "ok"})
    assert short_reason.status_code == 422


def test_correction_preserves_original_ai_status_recalculates_priority_and_reassigns_safely(hitl_client):
    _, session_factory = hitl_client
    cid = _seed_complaint(session_factory)

    staff_client = TestClient(main.app)
    assert staff_client.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200

    first_res = staff_client.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Wiring issue",
            "severity": "High",
            "department": "Electrical",
            "reason": "AI confused washroom electrical issue with cleanliness",
        },
    )
    assert first_res.status_code == 200, first_res.text
    first_data = first_res.json()
    assert first_data["category"] == "Electrical"
    assert first_data["subcategory"] == "Wiring issue"
    assert first_data["severity"] == "High"
    assert first_data["priority_score"] == 80
    assert first_data["department"] == "Electrical"
    assert first_data["status"] == "Assigned"  # Preserved!
    assert first_data["assigned_to"] == "elec_staff"  # Safely reassigned to Electrical staff
    assert first_data["human_reviewed"] is True
    assert first_data["ai_corrected"] is True
    assert first_data["corrected_by"] == "hk_staff"
    assert first_data["corrected_at"] is not None
    assert first_data["correction_reason"] == "AI confused washroom electrical issue with cleanliness"
    # Original AI prediction preserved
    assert first_data["ai_predicted_category"] == "Cleanliness"
    assert first_data["ai_predicted_subcategory"] == "Toilet hygiene"
    assert first_data["ai_predicted_severity"] == "Medium"
    assert first_data["ai_predicted_department"] == "Housekeeping"

    # Admin performs a second refinement without changing department; original AI stays intact
    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    second_res = admin_client.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Possible electrical hazard",
            "severity": "Critical",
            "department": "Electrical",
            "reason": "Upgraded severity after checking wire photos",
        },
    )
    assert second_res.status_code == 200
    second_data = second_res.json()
    assert second_data["priority_score"] == 100
    assert second_data["assigned_to"] == "elec_staff"
    assert second_data["status"] == "Assigned"
    assert second_data["ai_predicted_category"] == "Cleanliness"
    assert second_data["ai_predicted_severity"] == "Medium"
    assert second_data["corrected_by"] == "admin_user"

    history = admin_client.get(f"/api/complaints/{cid}/corrections")
    assert history.status_code == 200
    items = history.json()
    assert len(items) == 2
    assert items[0]["reviewer_username"] == "hk_staff"
    assert items[1]["reviewer_username"] == "admin_user"
    assert items[1]["original_category"] == "Cleanliness"
    assert items[1]["previous_severity"] == "High"
    assert items[1]["corrected_severity"] == "Critical"

    db = session_factory()
    assign_hist = db.query(ComplaintAssignmentHistory).all()
    assert len(assign_hist) == 1
    assert assign_hist[0].from_username == "hk_staff"
    assert assign_hist[0].to_username == "elec_staff"
    audits = db.query(AuditLog).filter(AuditLog.action == "complaint_ai_corrected").all()
    assert len(audits) == 2
    db.close()


def test_critical_complaints_cannot_be_unsafely_downgraded(hitl_client):
    _, session_factory = hitl_client
    cid = _seed_complaint(
        session_factory,
        complaint_id="RM-CRIT-1",
        category="Security",
        subcategory="Fire / smoke or electrical safety emergency",
        severity="Critical",
        priority_score=100,
        department="Railway Security / RPF- GRP as applicable",
        ai_predicted_category="Security",
        ai_predicted_subcategory="Fire / smoke or electrical safety emergency",
        ai_predicted_severity="Critical",
        ai_predicted_department="Railway Security / RPF- GRP as applicable",
        assigned_to="hk_staff",
    )

    staff_client = TestClient(main.app)
    assert staff_client.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200
    downgrade_by_staff = staff_client.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Lighting issue",
            "severity": "Low",
            "department": "Electrical",
            "reason": "Attempted downgrade by non-admin staff",
            "confirm_critical_downgrade": True,
        },
    )
    assert downgrade_by_staff.status_code == 403

    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    unconfirmed = admin_client.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Lighting issue",
            "severity": "Medium",
            "department": "Electrical",
            "reason": "Minor light flicker, not fire",
            "confirm_critical_downgrade": False,
        },
    )
    assert unconfirmed.status_code == 409

    confirmed = admin_client.patch(
        f"/api/complaints/{cid}/correction",
        json={
            "category": "Electrical",
            "subcategory": "Lighting issue",
            "severity": "Medium",
            "department": "Electrical",
            "reason": "Verified on-site: minor light flicker only",
            "confirm_critical_downgrade": True,
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["severity"] == "Medium"
    assert confirmed.json()["priority_score"] == 50
    assert confirmed.json()["ai_predicted_severity"] == "Critical"


def test_admin_review_queue_analytics_and_pii_safe_export(hitl_client):
    _, session_factory = hitl_client
    c_low = _seed_complaint(session_factory, complaint_id="RM-Q-LOW", ai_confidence=0.35, manual_review_required=True, human_reviewed=False)
    c_corr = _seed_complaint(session_factory, complaint_id="RM-Q-CORR", ai_confidence=0.80, manual_review_required=False, human_reviewed=False, assigned_to="hk_staff")
    _seed_complaint(session_factory, complaint_id="RM-Q-OK", ai_confidence=0.90, manual_review_required=False, human_reviewed=True, ai_corrected=False)

    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200

    res = admin_client.patch(
        f"/api/complaints/{c_corr}/correction",
        json={
            "category": "Water Supply",
            "subcategory": "Washroom water supply",
            "severity": "High",
            "department": "Water / Sanitation",
            "reason": "Dry tap issue rather than dirty toilet",
        },
    )
    assert res.status_code == 200
    # Water / Sanitation has no staff in fixture -> safely unassigned rather than left on Housekeeping staff
    assert res.json()["assigned_to"] is None

    q_low = admin_client.get("/api/complaints?review_queue=low_confidence").json()
    assert [row["complaint_id"] for row in q_low] == [c_low]

    q_corr = admin_client.get("/api/complaints?review_queue=corrected").json()
    assert [row["complaint_id"] for row in q_corr] == [c_corr]

    q_all = admin_client.get("/api/complaints?review_queue=all").json()
    assert {row["complaint_id"] for row in q_all} == {c_low, c_corr}

    metrics = admin_client.get("/api/analytics").json()["ai_review_metrics"]
    assert metrics["human_reviewed_complaints"] == 2
    assert metrics["corrected_complaints"] == 1
    assert metrics["low_confidence_unreviewed"] == 1
    assert metrics["review_queue_total"] == 2
    assert metrics["correction_rate_percent"] == 50.0
    assert {item["label"]: item["count"] for item in metrics["field_change_breakdown"]} == {
        "Category": 1, "Subcategory": 1, "Severity": 1, "Department": 1
    }

    export_json = admin_client.get("/api/admin/reviewed-export?format=json")
    assert export_json.status_code == 200
    payload = export_json.json()
    assert payload["pii_excluded"] is True
    assert payload["media_excluded"] is True
    assert payload["count"] == 2
    dumped = json.dumps(payload)
    assert "Ravi Sharma" not in dumped
    assert "9876543210" not in dumped
    assert "ravi@example.in" not in dumped
    assert "private_photo.png" not in dumped
    assert "coach_photo.png" not in dumped
    assert "[REDACTED_EMAIL]" in dumped
    assert "[REDACTED_NUMBER]" in dumped

    export_csv = admin_client.get("/api/admin/reviewed-export?format=csv")
    assert export_csv.status_code == 200
    assert "text/csv" in export_csv.headers["content-type"]
    rows = list(csv.DictReader(io.StringIO(export_csv.text)))
    assert len(rows) == 2
    assert "passenger_name" not in rows[0]
    assert "media_path" not in rows[0]
