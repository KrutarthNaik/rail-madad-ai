from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import Complaint, ComplaintAssignmentHistory, StaffUser
from app.security import hash_password
from app.security import _rate_limit_events
from app.services.classifier import CATEGORY_RULES
from app.services.routing import ROUTING_CONTACTS, route_complaint


@pytest.fixture
def routing_client(monkeypatch):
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
    monkeypatch.setattr(main.settings, "session_secret", "routing-test-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    with TestClient(main.app) as client:
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


@pytest.mark.parametrize("category,rule", CATEGORY_RULES.items())
def test_existing_categories_route_to_classifier_department(category, rule):
    routed = route_complaint(category, "General Helpdesk")
    assert routed["department"] == rule["department"]
    assert routed["routing_contact"] == ROUTING_CONTACTS[rule["department"]]


def test_critical_suggested_department_keeps_emergency_route():
    emergency = "Railway Emergency Control / Relevant Safety Team"
    assert route_complaint("Security", emergency)["department"] == emergency


def test_staff_routing_migration_preserves_legacy_accounts(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE staff_users (id INTEGER PRIMARY KEY, username VARCHAR(120), password_hash VARCHAR(300), role VARCHAR(20), enabled BOOLEAN, auth_version INTEGER)")
        connection.exec_driver_sql("INSERT INTO staff_users (username, password_hash, role, enabled, auth_version) VALUES ('legacy', 'hash', 'staff', 1, 1)")
    monkeypatch.setattr(database, "engine", engine)
    database.migrate_assignment_schema()
    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT username, department, available FROM staff_users").one()
    assert row == ("legacy", None, 1)
    engine.dispose()


def test_submission_auto_assigns_least_loaded_matching_available_staff_and_records_history(routing_client):
    http, session_factory = routing_client
    db = session_factory()
    db.add_all([
        StaffUser(username="a", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="b", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="other", password_hash="x", role="staff", department="Electrical", available=True),
        StaffUser(username="off", password_hash="x", role="staff", department="Housekeeping", available=False),
        Complaint(complaint_id="existing", category="Cleanliness", department="Housekeeping", assigned_to="a", status="In Progress"),
    ])
    db.commit()
    db.close()
    assert http.post("/api/passenger/register", json={"email": "p@example.in", "password": "secure-passphrase-123"}).status_code == 201
    created = http.post("/api/complaints", data={"description": "Dirty washroom"})
    assert created.status_code == 200, created.text
    data = created.json()
    assert data["department"] == "Housekeeping"
    assert data["assigned_to"] == "b"
    db = session_factory()
    history = db.query(ComplaintAssignmentHistory).filter(ComplaintAssignmentHistory.to_username == "b").one()
    assert history.action == "auto_assigned"
    db.close()


def test_no_eligible_staff_stays_queued_and_admin_reassignment_is_audited(routing_client):
    http, session_factory = routing_client
    db = session_factory()
    db.add(StaffUser(username="admin", password_hash=hash_password("admin-password-123"), role="admin"))
    db.add(StaffUser(username="worker", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True))
    db.commit()
    db.close()
    assert http.post("/api/passenger/register", json={"email": "p@example.in", "password": "secure-passphrase-123"}).status_code == 201
    created = http.post("/api/complaints", data={"description": "No matching staff case"})
    assert created.status_code == 200
    item = created.json()
    assert item["assigned_to"] is None
    assert http.get("/api/complaints?unassigned=true").status_code == 403
    assert http.get(f"/api/complaints/{item['complaint_id']}/assignment-history").status_code == 403
    db = session_factory()
    entry = db.query(ComplaintAssignmentHistory).filter(ComplaintAssignmentHistory.complaint_pk == item["id"]).one()
    assert entry.action == "queued_unassigned"
    db.close()

    assert http.post("/api/auth/logout").status_code == 200
    assert http.post("/api/staff/login", json={"username": "worker", "password": "staff-password-123"}).status_code == 200
    denied = http.patch(f"/api/complaints/{item['complaint_id']}/assignment", json={"assigned_to": "worker", "department": "Housekeeping"})
    assert denied.status_code == 403
    assert http.post("/api/auth/logout").status_code == 200
    assert http.post("/api/staff/login", json={"username": "admin", "password": "admin-password-123"}).status_code == 200
    assert [row["complaint_id"] for row in http.get("/api/complaints?unassigned=true").json()] == [item["complaint_id"]]
    changed = http.patch(f"/api/complaints/{item['complaint_id']}/assignment", json={"assigned_to": "worker", "department": "Housekeeping"})
    assert changed.status_code == 200, changed.text
    assert changed.json()["assigned_to"] == "worker"
    history = http.get(f"/api/complaints/{item['complaint_id']}/assignment-history")
    assert history.status_code == 200
    assert [entry["action"] for entry in history.json()] == ["queued_unassigned", "assigned"]


def test_staff_status_updates_cannot_change_assignment(routing_client):
    http, session_factory = routing_client
    db = session_factory()
    db.add(StaffUser(username="worker", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping"))
    db.add(StaffUser(username="other", password_hash="x", role="staff", department="Housekeeping"))
    db.add(Complaint(complaint_id="c1", category="Cleanliness", department="Housekeeping", assigned_to="worker", status="Assigned"))
    db.commit()
    db.close()
    assert http.post("/api/staff/login", json={"username": "worker", "password": "staff-password-123"}).status_code == 200
    response = http.patch("/api/complaints/c1/status", json={"status": "In Progress", "assigned_to": "other", "department": "Electrical"})
    assert response.status_code == 200
    assert response.json()["assigned_to"] == "worker"
    assert response.json()["department"] == "Housekeeping"
