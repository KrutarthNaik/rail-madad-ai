from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.notifications import NotificationProviders


@pytest.fixture
def tracking_client(monkeypatch):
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
    monkeypatch.setattr(main.settings, "session_secret", "tracking-test-secret-long-enough-for-jwt")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    with TestClient(main.app) as client:
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


def test_transitions_create_history_and_passenger_staff_notifications(tracking_client):
    http, session_factory = tracking_client
    db = session_factory()
    db.add_all([
        StaffUser(username="admin", password_hash=hash_password("admin-password-123"), role="admin"),
        StaffUser(username="worker", password_hash=hash_password("worker-password-123"), role="staff", department="Housekeeping"),
    ])
    db.commit()
    db.close()
    assert http.post("/api/passenger/register", json={"email": "passenger@example.in", "password": "passenger-password-123"}).status_code == 201
    created = http.post("/api/complaints", data={"description": "Dirty washroom"})
    assert created.status_code == 200
    complaint = created.json()
    assert complaint["status"] == "Assigned"
    passenger_notifications = http.get("/api/notifications").json()
    assert [item["event"] for item in passenger_notifications] == ["assigned"]
    assigned_notice_id = passenger_notifications[0]["id"]

    http.post("/api/auth/logout")
    assert http.post("/api/staff/login", json={"username": "worker", "password": "worker-password-123"}).status_code == 200
    staff_notifications = http.get("/api/notifications").json()
    assert [item["event"] for item in staff_notifications] == ["assigned"]
    cid = complaint["complaint_id"]
    assert http.patch(f"/api/complaints/{cid}/status", json={"status": "In Progress"}).status_code == 200
    assert http.patch(f"/api/complaints/{cid}/status", json={"status": "Escalated"}).status_code == 200
    escalations = http.get("/api/notifications").json()
    assert any(item["event"] == "escalated" for item in escalations)
    invalid = http.patch(f"/api/complaints/{cid}/status", json={"status": "Closed"})
    assert invalid.status_code == 409
    resolved = http.patch(
        f"/api/complaints/{cid}/status",
        json={"status": "Resolved", "resolution_note": "Sanitized the washroom and refilled water."},
    )
    assert resolved.status_code == 200

    http.post("/api/auth/logout")
    assert http.post("/api/passenger/login", json={"email": "passenger@example.in", "password": "passenger-password-123"}).status_code == 200
    tracked = http.get(f"/api/complaints/{cid}")
    assert tracked.status_code == 200
    details = tracked.json()
    assert details["department"] == "Housekeeping"
    assert details["assigned_to"] == "worker"
    assert details["progress_percent"] == 90
    assert [event["to_status"] for event in details["status_history"]] == ["Assigned", "In Progress", "Escalated", "Resolved"]
    events = [item["event"] for item in http.get("/api/notifications").json()]
    assert "updated" in events and "resolved" in events and "assigned" in events
    assert http.patch(f"/api/notifications/{assigned_notice_id}/read").status_code == 200
    assert all(item["id"] != assigned_notice_id for item in http.get("/api/notifications?unread_only=true").json())


def test_notifications_are_private_to_their_recipient(tracking_client):
    http, session_factory = tracking_client
    db = session_factory()
    db.add(StaffUser(username="worker", password_hash=hash_password("worker-password-123"), role="staff", department="Housekeeping"))
    db.commit()
    db.close()
    assert http.post("/api/passenger/register", json={"email": "first@example.in", "password": "passenger-password-123"}).status_code == 201
    complaint = http.post("/api/complaints", data={"description": "Dirty washroom"}).json()
    notice_id = http.get("/api/notifications").json()[0]["id"]
    http.post("/api/auth/logout")
    assert http.get("/api/notifications").status_code == 401
    assert http.post("/api/passenger/register", json={"email": "second@example.in", "password": "passenger-password-123"}).status_code == 201
    assert http.get("/api/notifications").json() == []
    assert http.patch(f"/api/notifications/{notice_id}/read").status_code == 404
    assert http.get(f"/api/complaints/{complaint['complaint_id']}").status_code == 404


def test_future_email_and_sms_providers_are_unconfigured_by_default():
    providers = NotificationProviders()
    assert providers.email is None
    assert providers.sms is None
