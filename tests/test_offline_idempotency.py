from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import Complaint, ComplaintAttachment, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification


def _png_bytes():
    buf = BytesIO()
    Image.new("RGB", (4, 4), "navy").save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def idempotency_client(tmp_path, monkeypatch):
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

    ai_calls = {"count": 0}

    def fake_analyse_evidence(description, _attachments, **_limits):
        ai_calls["count"] += 1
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
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = testing_session()
    db.add(StaffUser(username="hk_staff", password_hash=hash_password("staff-password-123"), role="staff", department="Housekeeping", available=True))
    db.commit()
    db.close()

    try:
        yield main.app, testing_session, upload_dir, ai_calls
    finally:
        main.app.dependency_overrides.clear()


def _register_passenger(app, email):
    client = TestClient(app)
    assert client.post("/api/passenger/register", json={"email": email, "password": "passenger-password-123"}).status_code == 201
    return client


def test_offline_idempotency_migration_preserves_existing_rows(monkeypatch):
    legacy_engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with legacy_engine.begin() as conn:
        conn.execute(text(
            "CREATE TABLE complaints ("
            "id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) UNIQUE, category VARCHAR(80), "
            "subcategory VARCHAR(100), severity VARCHAR(20), department VARCHAR(100), status VARCHAR(40))"
        ))
        conn.execute(text(
            "INSERT INTO complaints (id, complaint_id, category, subcategory, severity, department, status) "
            "VALUES (1, 'RM-OLD-1', 'Cleanliness', 'Toilet hygiene', 'High', 'Housekeeping', 'Submitted')"
        ))

    monkeypatch.setattr(database, "engine", legacy_engine)
    database.migrate_offline_idempotency_schema()

    inspector = inspect(legacy_engine)
    cols = {col["name"] for col in inspector.get_columns("complaints")}
    indexes = {idx["name"] for idx in inspector.get_indexes("complaints")}
    assert "idempotency_key" in cols
    assert "ux_complaints_idempotency_key" in indexes
    with legacy_engine.connect() as conn:
        row = conn.execute(text("SELECT complaint_id, idempotency_key FROM complaints WHERE id = 1")).one()
        assert row == ("RM-OLD-1", None)


def test_idempotent_retry_returns_existing_complaint_without_duplicate(idempotency_client):
    app, session_factory, upload_dir, ai_calls = idempotency_client
    pax = _register_passenger(app, "offline1@example.in")
    key = "RMQ-550e8400-e29b-41d4-a716-446655440000"

    first = pax.post(
        "/api/complaints",
        headers={"Idempotency-Key": key, "X-Expected-Passenger-Email": "offline1@example.in"},
        data={"train_number": "12951", "coach_number": "B2", "description": "Washroom dirty after boarding"},
        files=[("files", ("evidence.png", _png_bytes(), "image/png"))],
    )
    assert first.status_code == 200
    assert first.headers.get("x-idempotency-replayed") is None
    body_1 = first.json()
    assert body_1["idempotency_key"] == key
    assert ai_calls["count"] == 1

    # Retrying with same key (via header or form field) replays safely with zero duplicate rows/uploads
    second = pax.post(
        "/api/complaints",
        headers={"Idempotency-Key": key},
        data={"train_number": "12951", "coach_number": "B2", "description": "Washroom dirty after boarding"},
        files=[("files", ("evidence.png", _png_bytes(), "image/png"))],
    )
    assert second.status_code == 200
    assert second.headers.get("x-idempotency-replayed") == "true"
    assert second.json()["complaint_id"] == body_1["complaint_id"]

    third = pax.post(
        "/api/complaints",
        data={"idempotency_key": key, "description": "Washroom dirty after boarding"},
    )
    assert third.status_code == 200
    assert third.headers.get("x-idempotency-replayed") == "true"
    assert third.json()["complaint_id"] == body_1["complaint_id"]
    assert ai_calls["count"] == 1

    db = session_factory()
    assert db.query(Complaint).count() == 1
    assert db.query(ComplaintAttachment).count() == 1
    assert len(list(upload_dir.iterdir())) == 1
    db.close()


def test_cross_account_idempotency_and_validation_guards(idempotency_client):
    app, session_factory, _, _ = idempotency_client
    pax_a = _register_passenger(app, "paxa@example.in")
    pax_b = _register_passenger(app, "paxb@example.in")

    # Invalid idempotency key or mismatched header vs form key is rejected
    assert pax_a.post("/api/complaints", headers={"Idempotency-Key": "bad"}, data={"description": "Too short key"}).status_code == 422
    assert pax_a.post(
        "/api/complaints",
        headers={"Idempotency-Key": "RMQ-key-111111"},
        data={"idempotency_key": "RMQ-key-222222", "description": "Mismatched keys"},
    ).status_code == 422

    # Cross-account expected email guard rejects before storing complaint
    wrong_account = pax_b.post(
        "/api/complaints",
        headers={"Idempotency-Key": "RMQ-queue-item-01", "X-Expected-Passenger-Email": "paxa@example.in"},
        data={"description": "Attempted sync under wrong account"},
    )
    assert wrong_account.status_code == 409

    # Passenger A submits; Passenger B cannot replay or hijack the same idempotency key
    assert pax_a.post(
        "/api/complaints",
        headers={"Idempotency-Key": "RMQ-owned-by-a-01"},
        data={"description": "Dirty seat in coach S1"},
    ).status_code == 200

    hijack = pax_b.post(
        "/api/complaints",
        headers={"Idempotency-Key": "RMQ-owned-by-a-01"},
        data={"description": "Dirty seat in coach S1"},
    )
    assert hijack.status_code == 409

    db = session_factory()
    assert db.query(Complaint).count() == 1
    db.close()


def test_service_worker_and_private_api_cache_headers(idempotency_client):
    app, _, _, _ = idempotency_client
    pax = _register_passenger(app, "sw@example.in")

    sw = pax.get("/service-worker.js")
    assert sw.status_code == 200
    assert "/static/offline-queue.js" in sw.text
    assert "url.pathname.startsWith('/api/')" in sw.text
    assert "no-store" in sw.text
    assert "addEventListener('sync'" in sw.text

    session_res = pax.get("/api/auth/session")
    assert session_res.status_code == 200
    assert session_res.headers.get("cache-control") == "no-store"

    list_res = pax.get("/api/complaints")
    assert list_res.status_code == 200
    assert list_res.headers.get("cache-control") == "no-store"
