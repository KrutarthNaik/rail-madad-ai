from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import Complaint, ComplaintStatusHistory, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.analytics import dashboard_metrics


@pytest.fixture
def dashboard_client(monkeypatch):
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
    monkeypatch.setattr(main.settings, "session_secret", "dashboard-test-secret-long-enough-for-jwt")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    with TestClient(main.app) as client:
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


def test_analytics_calculates_status_overdue_resolution_feedback_and_workload(dashboard_client):
    _, session_factory = dashboard_client
    now = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    db = session_factory()
    staff = StaffUser(username="agent", password_hash="hash", role="staff", department="Housekeeping")
    db.add(staff)
    db.flush()
    complaints = [
        Complaint(complaint_id="pending", category="Cleanliness", department="Housekeeping", status="Submitted", severity="Critical", created_at=now - timedelta(days=9), updated_at=now - timedelta(days=9)),
        Complaint(complaint_id="assigned", category="Water Supply", department="Water / Sanitation", status="Assigned", severity="High", assigned_to="agent", created_at=now - timedelta(days=2), updated_at=now - timedelta(days=2)),
        Complaint(complaint_id="progress", category="Cleanliness", department="Housekeeping", status="In Progress", severity="Medium", assigned_to="agent", created_at=now - timedelta(days=3), updated_at=now - timedelta(days=2)),
        Complaint(complaint_id="resolved", category="Electrical", department="Electrical", status="Resolved", severity="Low", assigned_to="agent", feedback_sentiment="Positive", created_at=now - timedelta(days=4), updated_at=now - timedelta(days=2)),
        Complaint(complaint_id="closed", category="Catering", department="Catering", status="Closed", severity="Low", feedback_sentiment="Negative", created_at=now - timedelta(days=5), updated_at=now - timedelta(days=1)),
    ]
    db.add_all(complaints)
    db.flush()
    db.add(ComplaintStatusHistory(complaint_pk=complaints[3].id, from_status="In Progress", to_status="Resolved", actor_username="agent", created_at=now - timedelta(days=2)))
    db.commit()

    metrics = dashboard_metrics(db, as_of=now)
    assert metrics["total_complaints"] == 5
    assert metrics["pending_complaints"] == 1
    assert metrics["assigned_complaints"] == 1
    assert metrics["in_progress_complaints"] == 1
    assert metrics["resolved_complaints"] == 2
    assert metrics["critical_complaints"] == 1
    assert metrics["unassigned_complaints"] == 1
    assert metrics["reopened_complaints"] == 0
    assert len(metrics["daily_trend"]) == 14
    assert sum(day["count"] for day in metrics["daily_trend"]) == 5
    assert metrics["overdue_complaints"] == 1
    assert metrics["average_resolution_hours"] == 72.0
    assert metrics["feedback_count"] == 2
    assert metrics["satisfaction_percent"] == 50.0
    assert {item["username"]: item["active_complaints"] for item in metrics["staff_workload"]} == {"agent": 2}
    db.close()


def test_staff_dashboard_and_complaint_access_are_limited_to_assigned_cases(dashboard_client):
    http, session_factory = dashboard_client
    db = session_factory()
    db.add_all([
        StaffUser(username="worker", password_hash=hash_password("worker-password-123"), role="staff", department="Housekeeping"),
        StaffUser(username="other", password_hash=hash_password("other-password-123"), role="staff", department="Electrical"),
        Complaint(complaint_id="owned", category="Cleanliness", department="Housekeeping", status="Assigned", assigned_to="worker", description="Dirty washroom"),
        Complaint(complaint_id="private", category="Electrical", department="Electrical", status="Assigned", assigned_to="other", description="Broken fan"),
    ])
    db.commit()
    db.close()
    assert http.post("/api/staff/login", json={"username": "worker", "password": "worker-password-123"}).status_code == 200
    page = http.get("/api/complaints?paginated=true&page=1&page_size=1").json()
    assert page["total"] == 1
    assert [item["complaint_id"] for item in page["items"]] == ["owned"]
    metrics = http.get("/api/analytics").json()
    assert metrics["total_complaints"] == 1
    assert http.get("/api/complaints/private").status_code == 404
    assert http.patch("/api/complaints/private/status", json={"status": "In Progress"}).status_code == 403
    assert http.patch("/api/complaints/owned/status", json={"status": "In Progress"}).status_code == 200


def test_complaint_search_filters_and_pagination_are_database_backed(dashboard_client):
    http, session_factory = dashboard_client
    db = session_factory()
    db.add(StaffUser(username="admin", password_hash=hash_password("admin-password-123"), role="admin"))
    db.add_all([
        Complaint(complaint_id="RM-SEARCH-1", category="Cleanliness", subcategory="Toilet hygiene", department="Housekeeping", status="Submitted", description="Dirty washroom by the rear coach", passenger_contact="do-not-return-this", priority_score=80),
        Complaint(complaint_id="RM-SEARCH-2", category="Cleanliness", subcategory="Coach cleanliness", department="Housekeeping", status="Under Review", description="Garbage near the door", priority_score=70),
        Complaint(complaint_id="RM-SEARCH-3", category="Electrical", department="Electrical", status="Submitted", description="Broken fan", priority_score=60),
    ])
    db.commit()
    db.close()
    assert http.post("/api/staff/login", json={"username": "admin", "password": "admin-password-123"}).status_code == 200
    page_one = http.get("/api/complaints?paginated=true&page=1&page_size=1&q=Dirty&department=Housekeeping")
    assert page_one.status_code == 200
    assert page_one.json()["total"] == 1
    assert page_one.json()["items"][0]["complaint_id"] == "RM-SEARCH-1"
    assert "passenger_contact" not in page_one.json()["items"][0]
    all_cases = http.get("/api/complaints?paginated=true&page=2&page_size=1")
    assert all_cases.json()["pages"] == 3
    assert all_cases.json()["page"] == 2
    assert len(all_cases.json()["items"]) == 1
