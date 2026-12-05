from contextlib import asynccontextmanager

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import database, main
from app.database import Base, get_db
from app.models import Complaint
from app.security import _rate_limit_events
from app.services.classifier import Classification
from app.services.journey import is_valid_pnr, mask_pnr


@pytest.fixture
def journey_client(tmp_path, monkeypatch):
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

    def fake_analyse_evidence(_description, _attachments, **_limits):
        classification = Classification("Other", "General complaint", "Medium", 50, "General Helpdesk", 0.35, "General complaint reported.", [])
        return {"classification": classification, "category": classification.category, "subcategory": classification.subcategory,
                "severity": classification.severity, "priority_score": classification.priority_score,
                "department": classification.department, "confidence": classification.confidence,
                "confidence_info": {"score": 0.35, "basis": "keyword_rule_heuristic", "model_scores": {}, "explanation": "Mocked test output."},
                "evidence_sources": [], "manual_review_required": True, "summary": classification.summary,
                "processing_notes": [], "transcript": "", "ocr_text": "", "metadata": {},
                "vision_labels": [], "evidence_statuses": [], "ai_method": "keyword_baseline"}

    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    monkeypatch.setattr(main.settings, "session_secret", "journey-test-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "journey_provider", "disabled")
    monkeypatch.setattr(main.settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    main.settings.upload_dir.mkdir(parents=True)
    with TestClient(main.app) as client:
        response = client.post("/api/passenger/register", json={"email": "journey@example.in", "password": "strong-password-123"})
        assert response.status_code == 201
        yield client, testing_session
    main.app.dependency_overrides.clear()
    engine.dispose()


@pytest.mark.parametrize("value", ["1234567890", "0000000000"])
def test_pnr_format_accepts_only_ten_digits(value):
    assert is_valid_pnr(value)


@pytest.mark.parametrize("value", ["123456789", "12345678901", "12345ABCDE", " 1234567890"])
def test_pnr_format_rejects_invalid_values(value):
    assert not is_valid_pnr(value)


def test_pnr_lookup_is_disabled_and_masks_valid_pnr(journey_client):
    client, _ = journey_client
    response = client.post("/api/journey/lookup", json={"pnr": "1234567890"})
    assert response.status_code == 200
    assert response.json()["available"] is False
    assert response.json()["provider"] == "disabled"
    assert response.json()["pnr_masked"] == "******7890"
    assert "1234567890" not in response.text
    assert "manually" in response.json()["message"]


def test_pnr_lookup_requires_passenger_authentication(journey_client):
    client, _ = journey_client
    unauthenticated = TestClient(main.app)
    response = unauthenticated.post("/api/journey/lookup", json={"pnr": "1234567890"})
    assert response.status_code == 401


def test_lookup_rejects_bad_pnr_without_echoing_value(journey_client):
    client, _ = journey_client
    value = "12345678901"
    response = client.post("/api/journey/lookup", json={"pnr": value})
    assert response.status_code == 422
    assert "10 digits" in response.json()["detail"]
    assert value not in response.text


def test_mock_provider_is_explicitly_labeled_and_returns_demo_details(journey_client, monkeypatch):
    client, _ = journey_client
    monkeypatch.setattr(main.settings, "journey_provider", "mock")
    response = client.post("/api/journey/lookup", json={"pnr": "1234567890"})
    data = response.json()
    assert data["available"] is True
    assert data["is_mock"] is True
    assert data["provider"] == "mock_demo"
    assert "DEMO DATA" in data["message"]
    assert "not railway records" in data["message"]
    assert data["train_number"] == "DEMO-0001"
    assert data["journey_date"] == "2030-01-01"
    assert "1234567890" not in response.text


def test_manual_journey_details_and_date_are_stored_without_pnr(journey_client):
    client, testing_session = journey_client
    response = client.post("/api/complaints", data={
        "description": "Broken light",
        "train_number": "12951",
        "train_name": "Manual train name",
        "journey_date": "2026-05-12",
        "coach_number": "B2",
        "seat_number": "35",
        "journey_from": "Station A",
        "journey_to": "Station B",
    })
    assert response.status_code == 200
    data = response.json()
    assert data["train_number"] == "12951"
    assert data["train_name"] == "Manual train name"
    assert data["journey_date"] == "2026-05-12"
    assert data["coach_number"] == "B2"
    assert data["seat_number"] == "35"
    assert data["journey_from"] == "Station A"
    assert data["journey_to"] == "Station B"
    assert "pnr" not in data
    db = testing_session()
    complaint = db.query(Complaint).filter_by(complaint_id=data["complaint_id"]).one()
    assert complaint.journey_date.isoformat() == "2026-05-12"
    assert not hasattr(complaint, "pnr")
    db.close()


def test_manual_journey_date_requires_iso_format(journey_client):
    client, _ = journey_client
    response = client.post("/api/complaints", data={"description": "Issue", "journey_date": "12/05/2026"})
    assert response.status_code == 422
    assert "YYYY-MM-DD" in response.json()["detail"]


def test_journey_date_migration_preserves_existing_complaint(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE complaints (id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) NOT NULL)")
        connection.exec_driver_sql("INSERT INTO complaints (complaint_id) VALUES ('RM-LEGACY-002')")
    monkeypatch.setattr(database, "engine", engine)

    database.migrate_journey_schema()

    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT complaint_id, journey_date FROM complaints").one()
    assert row == ("RM-LEGACY-002", None)
    engine.dispose()


def test_mask_pnr_shows_only_last_four_digits():
    assert mask_pnr("1234567890") == "******7890"
