from contextlib import asynccontextmanager
from datetime import datetime, timezone

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import PassengerUser, StaffUser
from app.security import _rate_limit_events, hash_password
from scripts.seed_sample_data import seed_legacy_samples, seed_showcase_data


@pytest.fixture
def showcase_seed_env(monkeypatch, tmp_path):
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
    monkeypatch.setattr(main.settings, "session_secret", "showcase-seed-test-secret-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add_all([
        StaffUser(
            username="demo_admin",
            password_hash=hash_password("AdminShowcase123!"),
            role="admin",
            enabled=True,
            available=True,
        ),
        StaffUser(
            username="demo_hk_staff",
            password_hash=hash_password("StaffShowcase123!"),
            role="staff",
            department="Housekeeping",
            enabled=True,
            available=True,
        ),
        PassengerUser(
            email="krutarthn12@gmail.com",
            password_hash=hash_password("PassengerShowcase123!"),
            enabled=True,
        ),
        PassengerUser(
            email="sample.passenger.20261205@rail-madad.test",
            password_hash=hash_password("PassengerShowcase123!"),
            enabled=True,
        ),
    ])
    db.commit()
    db.close()

    try:
        yield main.app, testing_session, upload_dir
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_seed_showcase_data_is_idempotent_and_populates_all_three_portals(showcase_seed_env):
    app, testing_session, upload_dir = showcase_seed_env
    fixed_now = datetime(2026, 12, 14, 9, 0, tzinfo=timezone.utc)

    db = testing_session()
    try:
        legacy_first = seed_legacy_samples(db, now=fixed_now)
        db.commit()
        first = seed_showcase_data(db, upload_dir, now=fixed_now)

        assert legacy_first == 10
        assert first["showcase_complaints_added"] == 16
        assert first["attachments_added"] == 5
        assert first["staff_added"] == 5
        assert first["notifications_added"] == 6
        assert first["audits_added"] == 6
        assert first["admin_username"] == "demo_admin"
        assert first["housekeeping_staff_username"] == "demo_hk_staff"
        assert first["primary_passenger_email"] == "krutarthn12@gmail.com"

        # Re-run to verify strict idempotency
        legacy_second = seed_legacy_samples(db, now=fixed_now)
        db.commit()
        second = seed_showcase_data(db, upload_dir, now=fixed_now)
        assert legacy_second == 0
        assert second["showcase_complaints_added"] == 0
        assert second["attachments_added"] == 0
        assert second["staff_added"] == 0
        assert second["notifications_added"] == 0
        assert second["audits_added"] == 0
    finally:
        db.close()

    # 1. Passenger side: active, reopened, resolved w/ before+after PNGs, notifications
    pax_client = TestClient(app)
    assert pax_client.post(
        "/api/passenger/login",
        json={"email": "krutarthn12@gmail.com", "password": "PassengerShowcase123!"},
    ).status_code == 200

    pax_list = pax_client.get("/api/complaints?paginated=true&page_size=50").json()["items"]
    pax_ids = {item["complaint_id"] for item in pax_list}
    assert {"RM-SHOW-0101", "RM-SHOW-0103", "RM-SHOW-0105", "RM-SHOW-0106", "RM-SHOW-0107", "RM-SHOW-0108", "RM-SHOW-0201"} <= pax_ids

    c0107 = next(item for item in pax_list if item["complaint_id"] == "RM-SHOW-0107")
    assert c0107["status"] == "Resolved"
    assert c0107["passenger_confirmation_status"] == "pending"
    assert len(c0107["attachments"]) == 2
    assert {att["attachment_kind"] for att in c0107["attachments"]} == {"complaint", "resolution"}
    for att in c0107["attachments"]:
        media_res = pax_client.get(f"/api/complaints/RM-SHOW-0107/attachments/{att['id']}")
        assert media_res.status_code == 200
        assert media_res.headers["content-type"] == "image/png"
        assert media_res.content.startswith(b"\x89PNG")

    pax_notifs = pax_client.get("/api/notifications").json()
    assert any(n["complaint_id"] == "RM-SHOW-0107" for n in pax_notifs)

    # 2. Staff side: work queue across critical/overdue, reopened, resolved, and duplicate suggestion
    staff_client = TestClient(app)
    assert staff_client.post(
        "/api/staff/login",
        json={"username": "demo_hk_staff", "password": "StaffShowcase123!"},
    ).status_code == 200

    staff_items = staff_client.get("/api/complaints?paginated=true&page_size=50").json()["items"]
    staff_ids = {item["complaint_id"] for item in staff_items}
    assert {"RM-SHOW-0101", "RM-SHOW-0102", "RM-SHOW-0106", "RM-SHOW-0107", "RM-SHOW-0108"} <= staff_ids

    c0102 = next(item for item in staff_items if item["complaint_id"] == "RM-SHOW-0102")
    assert c0102["resolution_estimate"]["source"] == "historical"

    dups = staff_client.get("/api/complaints/RM-SHOW-0102/duplicates").json()["suggestions"]
    assert any(d["status"] == "pending" and d["other_complaint_id"] == "RM-SHOW-0101" for d in dups)

    # 3. Admin side: analytics KPIs, AI review, grouped incidents, historical ETA & maintenance
    admin_client = TestClient(app)
    assert admin_client.post(
        "/api/staff/login",
        json={"username": "demo_admin", "password": "AdminShowcase123!"},
    ).status_code == 200

    metrics = admin_client.get("/api/analytics").json()
    assert metrics["total_complaints"] == 26
    assert metrics["critical_complaints"] >= 2
    assert metrics["unassigned_complaints"] >= 1
    assert metrics["reopened_complaints"] >= 1
    assert metrics["ai_review_metrics"]["corrected_complaints"] >= 1
    assert metrics["ai_review_metrics"]["low_confidence_unreviewed"] >= 2
    assert metrics["incident_metrics"]["total_incident_groups"] >= 1
    assert metrics["incident_metrics"]["grouped_complaints"] >= 2
    assert metrics["incident_metrics"]["pending_duplicate_suggestions"] >= 1
    assert metrics["resolution_estimate_metrics"]["valid_historical_samples"] >= 3
    maint_summary = metrics["maintenance_intelligence"]["summary"]
    assert maint_summary["open_recommendations"] >= 2
    assert maint_summary["acknowledged_recommendations"] >= 1
    assert maint_summary["flagged_coaches_count"] >= 1
