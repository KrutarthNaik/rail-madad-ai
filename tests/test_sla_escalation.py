from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import AuditLog, Complaint, ComplaintStatusHistory, InAppNotification, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.sla import as_utc, calculate_sla_deadline, compute_sla_fields, get_sla_policy, run_sla_escalations


@pytest.fixture
def sla_client(monkeypatch):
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
    monkeypatch.setattr(main.settings, "session_secret", "sla-test-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "cron_secret", "sla-cron-secret-that-is-16-chars-plus")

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


def test_sla_schema_migration_backfills_existing_complaints(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql(
            "CREATE TABLE complaints (id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) NOT NULL, "
            "severity VARCHAR(20), created_at DATETIME)"
        )
        connection.exec_driver_sql(
            "INSERT INTO complaints (complaint_id, severity, created_at) "
            "VALUES ('RM-LEG-CRIT', 'Critical', '2026-12-12 10:00:00')"
        )
    monkeypatch.setattr(database, "engine", engine)

    database.migrate_sla_schema()

    with engine.connect() as connection:
        row = connection.exec_driver_sql(
            "SELECT sla_deadline, sla_escalated_at, sla_escalation_reason FROM complaints WHERE complaint_id='RM-LEG-CRIT'"
        ).one()
    assert str(row[0]).startswith("2026-12-12 10:15:00")
    assert row[1] is None
    assert row[2] is None
    engine.dispose()


def test_default_sla_deadlines_and_admin_policy_configuration(sla_client):
    _, session_factory = sla_client
    passenger = TestClient(main.app)
    assert passenger.post("/api/passenger/register", json={"email": "sla@example.in", "password": "secure-passphrase-123"}).status_code == 201

    created = passenger.post("/api/complaints", data={"description": "There is fire and smoke in coach B2"}).json()
    assert created["severity"] == "Critical"
    assert created["sla_deadline"] is not None
    assert created["sla_overdue"] is False
    created_dt = as_utc(datetime.fromisoformat(created["created_at"].replace("Z", "+00:00")))
    deadline_dt = as_utc(datetime.fromisoformat(created["sla_deadline"].replace("Z", "+00:00")))
    assert int((deadline_dt - created_dt).total_seconds()) == 15 * 60

    tracked = passenger.get(f"/api/complaints/{created['complaint_id']}").json()
    assert tracked["sla_deadline"] == created["sla_deadline"]
    assert tracked["sla_status"] in {"on_track", "due_soon"}

    # Non-admin users cannot update SLA policy or trigger manual sweep
    assert passenger.put("/api/admin/sla-policy", json={"Critical": 10, "High": 30, "Medium": 120, "Low": 720}).status_code == 403
    staff = TestClient(main.app)
    assert staff.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200
    assert staff.put("/api/admin/sla-policy", json={"Critical": 10, "High": 30, "Medium": 120, "Low": 720}).status_code == 403
    assert staff.post("/api/admin/sla/run").status_code == 403

    admin = TestClient(main.app)
    assert admin.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    saved = admin.put("/api/admin/sla-policy", json={"Critical": 10, "High": 30, "Medium": 120, "Low": 720})
    assert saved.status_code == 200
    assert saved.json()["deadlines_minutes"] == {"Critical": 10, "High": 30, "Medium": 120, "Low": 720}
    assert saved.json()["is_prototype_target"] is True

    # Subsequent High complaint uses updated 30-minute target
    high_case = passenger.post("/api/complaints", data={"description": "No water in washroom tap"}).json()
    assert high_case["severity"] == "High"
    h_created = as_utc(datetime.fromisoformat(high_case["created_at"].replace("Z", "+00:00")))
    h_deadline = as_utc(datetime.fromisoformat(high_case["sla_deadline"].replace("Z", "+00:00")))
    assert int((h_deadline - h_created).total_seconds()) == 30 * 60

    db = session_factory()
    assert get_sla_policy(db)["Critical"] == 10
    db.close()


def test_controlled_timestamp_escalation_idempotency_notifications_and_exclusions(sla_client):
    _, session_factory = sla_client
    t0 = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    policy = {"Critical": 15, "High": 60, "Medium": 240, "Low": 1440}

    db = session_factory()
    db.add_all([
        Complaint(
            complaint_id="RM-SLA-CRIT-EXP",
            category="Security",
            severity="Critical",
            priority_score=100,
            department="Housekeeping",
            status="Assigned",
            assigned_to="hk_staff",
            sla_deadline=calculate_sla_deadline(t0, "Critical", policy),
            created_at=t0,
            updated_at=t0,
        ),
        Complaint(
            complaint_id="RM-SLA-HIGH-OK",
            category="Electrical",
            severity="High",
            priority_score=80,
            department="Electrical",
            status="Assigned",
            assigned_to="elec_staff",
            sla_deadline=calculate_sla_deadline(t0, "High", policy),
            created_at=t0,
            updated_at=t0,
        ),
        Complaint(
            complaint_id="RM-SLA-RESOLVED",
            category="Cleanliness",
            severity="Critical",
            priority_score=100,
            department="Housekeeping",
            status="Resolved",
            assigned_to="hk_staff",
            sla_deadline=calculate_sla_deadline(t0, "Critical", policy),
            created_at=t0,
            updated_at=t0,
        ),
        Complaint(
            complaint_id="RM-SLA-CLOSED",
            category="Cleanliness",
            severity="Critical",
            priority_score=100,
            department="Housekeeping",
            status="Closed",
            assigned_to="hk_staff",
            sla_deadline=calculate_sla_deadline(t0, "Critical", policy),
            created_at=t0,
            updated_at=t0,
        ),
    ])
    db.commit()

    # Before 15m deadline: nothing escalates
    early = run_sla_escalations(db, now=t0 + timedelta(minutes=10), actor="sla_test")
    assert early["escalated_count"] == 0

    # At +20m: only RM-SLA-CRIT-EXP expires and escalates; Resolved/Closed/High stay untouched
    t_check = t0 + timedelta(minutes=20)
    first_run = run_sla_escalations(db, now=t_check, actor="sla_test")
    assert first_run["escalated_count"] == 1
    assert first_run["escalated_complaint_ids"] == ["RM-SLA-CRIT-EXP"]
    assert first_run["notifications_created"] == 2  # admin_user + hk_staff only

    crit = db.query(Complaint).filter_by(complaint_id="RM-SLA-CRIT-EXP").one()
    assert crit.status == "Escalated"
    assert crit.sla_escalated_at is not None
    assert "Automatic SLA escalation" in crit.sla_escalation_reason

    high = db.query(Complaint).filter_by(complaint_id="RM-SLA-HIGH-OK").one()
    assert high.status == "Assigned"
    assert db.query(Complaint).filter_by(complaint_id="RM-SLA-RESOLVED").one().status == "Resolved"
    assert db.query(Complaint).filter_by(complaint_id="RM-SLA-CLOSED").one().status == "Closed"

    history = db.query(ComplaintStatusHistory).filter_by(complaint_pk=crit.id).all()
    assert len(history) == 1
    assert history[0].from_status == "Assigned"
    assert history[0].to_status == "Escalated"
    assert history[0].actor_username == "sla_test"
    assert "Automatic SLA escalation" in history[0].note

    notifs = db.query(InAppNotification).filter_by(complaint_pk=crit.id, event="sla_escalated").all()
    assert {n.staff_username for n in notifs} == {"admin_user", "hk_staff"}

    audits = db.query(AuditLog).filter_by(action="complaint_sla_escalated", complaint_id="RM-SLA-CRIT-EXP").all()
    assert len(audits) == 1

    # Re-running at +25m is completely idempotent (even if staff resumes work as In Progress)
    crit.status = "In Progress"
    db.commit()
    second_run = run_sla_escalations(db, now=t0 + timedelta(minutes=25), actor="sla_test")
    assert second_run["escalated_count"] == 0
    assert second_run["notifications_created"] == 0
    assert db.query(InAppNotification).filter_by(complaint_pk=crit.id, event="sla_escalated").count() == 2

    # Check compute_sla_fields outputs at controlled times
    resolved = db.query(Complaint).filter_by(complaint_id="RM-SLA-RESOLVED").one()
    assert compute_sla_fields(resolved, now=t_check)["sla_status"] == "completed"
    assert compute_sla_fields(high, now=t_check)["sla_remaining_seconds"] == 40 * 60
    assert compute_sla_fields(high, now=t_check)["sla_overdue"] is False
    assert compute_sla_fields(crit, now=t_check)["sla_overdue"] is True
    db.close()


def test_queue_prioritizes_overdue_and_critical_and_preserves_status_transitions(sla_client):
    _, session_factory = sla_client
    now = datetime.now(timezone.utc)

    db = session_factory()
    db.add_all([
        Complaint(
            complaint_id="RM-Q-MED-ONTRACK",
            category="Cleanliness",
            severity="Medium",
            priority_score=50,
            department="Housekeeping",
            status="Assigned",
            assigned_to="hk_staff",
            sla_deadline=now + timedelta(minutes=120),
            created_at=now,
            updated_at=now,
        ),
        Complaint(
            complaint_id="RM-Q-CRIT-ONTRACK",
            category="Security",
            severity="Critical",
            priority_score=100,
            department="Housekeeping",
            status="Assigned",
            assigned_to="hk_staff",
            sla_deadline=now + timedelta(minutes=10),
            created_at=now,
            updated_at=now,
        ),
        Complaint(
            complaint_id="RM-Q-HIGH-OVERDUE",
            category="Water Supply",
            severity="High",
            priority_score=80,
            department="Housekeeping",
            status="Assigned",
            assigned_to="hk_staff",
            sla_deadline=now - timedelta(minutes=15),
            created_at=now - timedelta(minutes=75),
            updated_at=now - timedelta(minutes=75),
        ),
        Complaint(
            complaint_id="RM-Q-CRIT-RESOLVED",
            category="Security",
            severity="Critical",
            priority_score=100,
            department="Housekeeping",
            status="Resolved",
            assigned_to="hk_staff",
            sla_deadline=now - timedelta(minutes=50),
            created_at=now - timedelta(minutes=65),
            updated_at=now,
        ),
    ])
    db.commit()
    db.close()

    staff = TestClient(main.app)
    assert staff.post("/api/staff/login", json={"username": "hk_staff", "password": "staff-password-123"}).status_code == 200
    ordered = [item["complaint_id"] for item in staff.get("/api/complaints").json()]
    assert ordered == ["RM-Q-HIGH-OVERDUE", "RM-Q-CRIT-ONTRACK", "RM-Q-MED-ONTRACK", "RM-Q-CRIT-RESOLVED"]

    overdue_only = [item["complaint_id"] for item in staff.get("/api/complaints?sla_overdue=true").json()]
    assert overdue_only == ["RM-Q-HIGH-OVERDUE"]

    # Viewer cannot mutate status; staff cannot illegally jump Assigned -> Closed
    viewer = TestClient(main.app)
    assert viewer.post("/api/staff/login", json={"username": "viewer_user", "password": "viewer-password-123"}).status_code == 200
    assert viewer.patch("/api/complaints/RM-Q-HIGH-OVERDUE/status", json={"status": "Resolved"}).status_code == 403
    assert staff.patch("/api/complaints/RM-Q-HIGH-OVERDUE/status", json={"status": "Closed"}).status_code == 409


def test_cron_endpoint_auth_and_cli_sla_script(sla_client, tmp_path):
    _, session_factory = sla_client
    admin = TestClient(main.app)
    assert admin.post("/api/cron/sla").status_code == 401
    assert admin.post("/api/cron/sla", headers={"Authorization": "Bearer wrong-token"}).status_code == 401
    ok = admin.post("/api/cron/sla", headers={"Authorization": "Bearer sla-cron-secret-that-is-16-chars-plus"})
    assert ok.status_code == 200
    assert ok.json()["escalated_count"] == 0

    # Verify standalone CLI command runs cleanly against a temporary SQLite DB
    temp_db = tmp_path / "cli_sla.db"
    env = dict(os.environ)
    env["DATABASE_URL"] = f"sqlite:///{temp_db}"
    project_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(project_root / "scripts" / "run_sla_check.py")],
        cwd=str(project_root),
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    output = json.loads(proc.stdout.strip())
    assert output["escalated_count"] == 0
    assert "checked_at" in output
