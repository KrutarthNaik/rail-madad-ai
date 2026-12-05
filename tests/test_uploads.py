from contextlib import asynccontextmanager
from io import BytesIO
import wave

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.security import _rate_limit_events
from app.services.classifier import Classification
from app.services.uploads import validate_upload


def image_bytes():
    buffer = BytesIO()
    Image.new("RGB", (1, 1), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def wav_bytes():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x00\x00" * 8)
    return buffer.getvalue()


@pytest.fixture
def upload_client(tmp_path, monkeypatch):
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
    monkeypatch.setattr(main.settings, "session_secret", "upload-test-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "upload_dir", tmp_path / "uploads")
    monkeypatch.setattr(main.settings, "max_upload_mb", 1)
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)
    main.settings.upload_dir.mkdir(parents=True)
    with TestClient(main.app) as client:
        response = client.post("/api/passenger/register", json={"email": "upload@example.in", "password": "strong-password-123"})
        assert response.status_code == 201
        yield client, tmp_path / "uploads"
    main.app.dependency_overrides.clear()
    engine.dispose()


def test_requires_description_or_attachment(upload_client):
    client, _ = upload_client
    response = client.post("/api/complaints", data={"description": "   "})
    assert response.status_code == 422
    assert "description or attach" in response.json()["detail"]


def test_multiple_attachments_are_saved_and_private(upload_client):
    client, upload_dir = upload_client
    response = client.post(
        "/api/complaints", data={"description": "Evidence attached"},
        files=[
            ("files", ("washroom.png", image_bytes(), "image/png")),
            ("files", ("voice.wav", wav_bytes(), "audio/wav")),
            ("files", ("coach.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8, "video/mp4")),
        ],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["complaint_id"].startswith("RM-")
    assert [item["filename"] for item in body["attachments"]] == ["washroom.png", "voice.wav", "coach.mp4"]
    assert [item["media_type"] for item in body["attachments"]] == ["image", "audio", "video"]
    assert "media_path" not in body
    stored_files = list(upload_dir.iterdir())
    assert len(stored_files) == 3
    assert all(client.get(f"/uploads/{path.name}").status_code == 404 for path in stored_files)
    second = client.post("/api/complaints", data={"description": "Text only complaint"})
    assert second.status_code == 200
    assert second.json()["complaint_id"] != body["complaint_id"]
    assert second.json()["attachments"] == []


@pytest.mark.parametrize(
    "filename,content,status,message",
    [
        ("notes.txt", b"text", 400, "Unsupported attachment type"),
        ("broken.png", b"not an image", 400, "not a valid PNG image"),
        ("empty.wav", b"", 400, "is empty"),
    ],
)
def test_rejects_invalid_attachments(upload_client, filename, content, status, message):
    client, _ = upload_client
    response = client.post("/api/complaints", data={"description": "Evidence"}, files={"files": (filename, content)})
    assert response.status_code == status
    assert message in response.json()["detail"]


def test_upload_signature_must_match_extension():
    with pytest.raises(HTTPException) as exc:
        validate_upload("clip.mp4", b"RIFFxxxxWAVE" + b"\x00" * 16, 1024)
    assert "content does not match" in exc.value.detail
    assert validate_upload("clip.mp4", b"\x00\x00\x00\x18ftypisom" + b"\x00" * 8, 1024) == ("video", "video/mp4")


def test_rejects_total_size_over_limit_and_more_than_five_attachments(upload_client):
    client, upload_dir = upload_client
    too_large = client.post(
        "/api/complaints", data={"description": "Evidence"},
        files={"files": ("large.wav", b"x" * (1024 * 1024 + 1), "audio/wav")},
    )
    assert too_large.status_code == 413
    too_many = client.post(
        "/api/complaints", data={"description": "Evidence"},
        files=[("files", (f"{index}.png", image_bytes(), "image/png")) for index in range(6)],
    )
    assert too_many.status_code == 400
    assert "no more than 5" in too_many.json()["detail"]
    assert list(upload_dir.iterdir()) == []


def test_legacy_single_file_field_remains_supported(upload_client):
    client, _ = upload_client
    response = client.post("/api/complaints", data={}, files={"file": ("single.png", image_bytes(), "image/png")})
    assert response.status_code == 200
    assert response.json()["media_filename"] == "single.png"
