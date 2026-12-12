from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
import sys
import types
import wave

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.models import Complaint, ComplaintAttachment, StaffUser
from app.security import _rate_limit_events, hash_password
from app.services.classifier import Classification


def image_bytes():
    buffer = BytesIO()
    Image.new("RGB", (4, 4), "navy").save(buffer, format="PNG")
    return buffer.getvalue()


def wav_bytes():
    buffer = BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(8000)
        audio.writeframes(b"\x01\x02" * 64)
    return buffer.getvalue()


def mp4_bytes():
    return b"\x00\x00\x00\x18ftypisom" + b"\x00\x00\x02\x00isomiso2" + b"\xab" * 64


@pytest.fixture
def attachment_client(tmp_path, monkeypatch):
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
        classification = Classification("Cleanliness", "Toilet hygiene", "Medium", 50, "Housekeeping", 0.75, "Cleanliness complaint.", ["dirty"])
        return {
            "classification": classification,
            "category": classification.category,
            "subcategory": classification.subcategory,
            "severity": classification.severity,
            "priority_score": classification.priority_score,
            "department": classification.department,
            "confidence": classification.confidence,
            "confidence_info": {"score": 0.75, "basis": "keyword_rule_heuristic", "model_scores": {}, "explanation": "Mocked test output."},
            "evidence_sources": ["text"],
            "manual_review_required": False,
            "summary": classification.summary,
            "processing_notes": [],
            "transcript": "",
            "ocr_text": "",
            "metadata": {},
            "vision_labels": [],
            "evidence_statuses": [],
            "ai_method": "keyword_baseline",
        }

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True)
    main.app.dependency_overrides[get_db] = override_db
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    monkeypatch.setattr(main.settings, "session_secret", "attachment-test-jwt-secret-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "blob_store_id", "")
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.settings, "max_upload_mb", 4)
    monkeypatch.setattr(main, "analyse_evidence", fake_analyse_evidence)

    db = testing_session()
    db.add_all([
        StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin"),
        StaffUser(username="viewer_user", password_hash=hash_password("viewer-password-123"), role="viewer"),
        StaffUser(username="worker_a", password_hash=hash_password("worker-password-123"), role="staff", department="Housekeeping", available=True),
        StaffUser(username="worker_b", password_hash=hash_password("worker-password-123"), role="staff", department="Electrical", available=True),
    ])
    db.commit()
    db.close()

    with TestClient(main.app) as client:
        yield client, testing_session, tmp_path
    main.app.dependency_overrides.clear()
    engine.dispose()


def _create_passenger_complaint(files=None, description="Dirty washroom"):
    client = TestClient(main.app)
    assert client.post("/api/passenger/register", json={"email": "owner@example.in", "password": "owner-password-123"}).status_code == 201
    created = client.post("/api/complaints", data={"description": description}, files=files)
    assert created.status_code == 200, created.text
    return client, created.json()


def test_authorized_access_across_passenger_staff_viewer_and_admin(attachment_client):
    _, _, _ = attachment_client
    png = image_bytes()
    wav = wav_bytes()
    mp4 = mp4_bytes()
    owner_client, complaint = _create_passenger_complaint(
        files=[
            ("files", ("toilet.png", png, "image/png")),
            ("files", ("voice.wav", wav, "audio/wav")),
            ("files", ("coach.mp4", mp4, "video/mp4")),
        ]
    )
    cid = complaint["complaint_id"]
    assert complaint["assigned_to"] == "worker_a"
    attachments = complaint["attachments"]
    assert len(attachments) == 3

    tracked = owner_client.get(f"/api/complaints/{cid}")
    assert tracked.status_code == 200
    tracked_json = tracked.json()
    assert [a["id"] for a in tracked_json["attachments"]] == [a["id"] for a in attachments]
    assert all("storage_path" not in a and "media_path" not in a for a in tracked_json["attachments"])

    expected_bytes = [png, wav, mp4]
    for att, raw in zip(attachments, expected_bytes):
        res = owner_client.get(f"/api/complaints/{cid}/attachments/{att['id']}")
        assert res.status_code == 200
        assert res.content == raw
        assert res.headers["content-type"].startswith(att["content_type"])
        assert res.headers["accept-ranges"] == "bytes"
        assert res.headers["cache-control"] == "no-store"
        assert res.headers["x-content-type-options"] == "nosniff"
        assert res.headers["content-disposition"].startswith("inline;")

    for username, password in [
        ("worker_a", "worker-password-123"),
        ("viewer_user", "viewer-password-123"),
        ("admin_user", "admin-password-123"),
    ]:
        staff_client = TestClient(main.app)
        assert staff_client.post("/api/staff/login", json={"username": username, "password": password}).status_code == 200
        res = staff_client.get(f"/api/complaints/{cid}/attachments/{attachments[0]['id']}")
        assert res.status_code == 200
        assert res.content == png


def test_unauthorized_and_cross_complaint_access_blocked(attachment_client):
    _, _, tmp_path = attachment_client
    png = image_bytes()
    owner_client, complaint_a = _create_passenger_complaint(files=[("files", ("a.png", png, "image/png"))])
    cid_a = complaint_a["complaint_id"]
    att_a_id = complaint_a["attachments"][0]["id"]

    # Stored files are never exposed via static /uploads path
    stored_files = list((tmp_path / "uploads").iterdir())
    assert stored_files
    assert all(owner_client.get(f"/uploads/{item.name}").status_code == 404 for item in stored_files)

    # Unauthenticated request is rejected
    anon = TestClient(main.app)
    assert anon.get(f"/api/complaints/{cid_a}/attachments/{att_a_id}").status_code == 401

    # Different passenger is denied and gets their own separate complaint
    other_passenger = TestClient(main.app)
    assert other_passenger.post("/api/passenger/register", json={"email": "other@example.in", "password": "other-password-123"}).status_code == 201
    complaint_b = other_passenger.post(
        "/api/complaints",
        data={"description": "Electrical spark"},
        files=[("files", ("b.png", png, "image/png"))],
    ).json()
    assert other_passenger.get(f"/api/complaints/{cid_a}/attachments/{att_a_id}").status_code == 404

    # Cross-complaint attachment ID mismatch is rejected even for owner/admin
    assert owner_client.get(f"/api/complaints/{cid_a}/attachments/{complaint_b['attachments'][0]['id']}").status_code == 404

    # Staff assigned to another complaint cannot view complaint A attachment
    worker_b = TestClient(main.app)
    assert worker_b.post("/api/staff/login", json={"username": "worker_b", "password": "worker-password-123"}).status_code == 200
    assert worker_b.get(f"/api/complaints/{cid_a}/attachments/{att_a_id}").status_code == 404

    # Admin can access all complaints including complaint B
    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    assert admin_client.get(f"/api/complaints/{cid_a}/attachments/{att_a_id}").status_code == 200
    assert admin_client.get(f"/api/complaints/{complaint_b['complaint_id']}/attachments/{complaint_b['attachments'][0]['id']}").status_code == 200


def test_download_range_requests_and_head(attachment_client):
    _ = attachment_client
    mp4 = mp4_bytes()
    owner_client, complaint = _create_passenger_complaint(files=[("files", ("coach clip.mp4", mp4, "video/mp4"))])
    cid = complaint["complaint_id"]
    att_id = complaint["attachments"][0]["id"]
    url = f"/api/complaints/{cid}/attachments/{att_id}"

    dl = owner_client.get(f"{url}?download=true")
    assert dl.status_code == 200
    assert dl.headers["content-disposition"].startswith("attachment;")
    assert "coach clip.mp4" in dl.headers["content-disposition"]

    head = owner_client.head(url)
    assert head.status_code == 200
    assert head.content == b""
    assert head.headers["accept-ranges"] == "bytes"
    assert head.headers["content-length"] == str(len(mp4))

    r1 = owner_client.get(url, headers={"Range": "bytes=0-11"})
    assert r1.status_code == 206
    assert r1.content == mp4[:12]
    assert r1.headers["content-range"] == f"bytes 0-11/{len(mp4)}"
    assert r1.headers["content-length"] == "12"

    r2 = owner_client.get(url, headers={"Range": "bytes=12-"})
    assert r2.status_code == 206
    assert r2.content == mp4[12:]
    assert r2.headers["content-range"] == f"bytes 12-{len(mp4) - 1}/{len(mp4)}"

    r3 = owner_client.get(url, headers={"Range": "bytes=-8"})
    assert r3.status_code == 206
    assert r3.content == mp4[-8:]
    assert r3.headers["content-range"] == f"bytes {len(mp4) - 8}-{len(mp4) - 1}/{len(mp4)}"

    head_range = owner_client.head(url, headers={"Range": "bytes=0-7"})
    assert head_range.status_code == 206
    assert head_range.content == b""
    assert head_range.headers["content-length"] == "8"

    for invalid in ["bytes=999999-", "bytes=10-5", "bytes=0-1,2-3"]:
        bad = owner_client.get(url, headers={"Range": invalid})
        assert bad.status_code == 416
        assert bad.headers["content-range"] == f"bytes */{len(mp4)}"


def test_missing_corrupted_and_path_traversal_handling(attachment_client):
    _, testing_session, tmp_path = attachment_client
    png = image_bytes()
    owner_client, complaint = _create_passenger_complaint(files=[("files", ("evidence.png", png, "image/png"))])
    cid = complaint["complaint_id"]
    att_id = complaint["attachments"][0]["id"]
    url = f"/api/complaints/{cid}/attachments/{att_id}"

    # Non-existent attachment ID
    assert owner_client.get(f"/api/complaints/{cid}/attachments/99999").status_code == 404

    # Corrupt file on disk
    db = testing_session()
    att = db.query(ComplaintAttachment).filter(ComplaintAttachment.id == att_id).one()
    stored_path = Path(att.storage_path)
    stored_path.write_bytes(b"corrupted-not-a-png")
    corrupt_res = owner_client.get(url)
    assert corrupt_res.status_code == 422
    assert "corrupted" in corrupt_res.json()["detail"].lower()

    # Delete file on disk -> clear unavailable message
    stored_path.unlink()
    missing_res = owner_client.get(url)
    assert missing_res.status_code == 404
    assert "unavailable or missing" in missing_res.json()["detail"].lower()

    # Path traversal attempts (relative and absolute outside upload_dir)
    outside = tmp_path / "secret.png"
    outside.write_bytes(png)
    for bad_path in ["../secret.png", str(outside)]:
        att.storage_path = bad_path
        db.commit()
        trav_res = owner_client.get(url)
        assert trav_res.status_code == 403
        assert "invalid attachment storage path" in trav_res.json()["detail"].lower()
    db.close()


def test_legacy_media_path_fallback_supported_for_admin(attachment_client):
    _, testing_session, tmp_path = attachment_client
    png = image_bytes()
    legacy_file = tmp_path / "uploads" / "legacy.png"
    legacy_file.write_bytes(png)

    db = testing_session()
    db.add(Complaint(
        complaint_id="RM-LEGACY-100",
        description="Legacy complaint with single media path",
        media_type="image",
        media_filename="legacy.png",
        media_path=str(legacy_file),
        category="Cleanliness",
        department="Housekeeping",
        status="Submitted",
    ))
    db.commit()
    db.close()

    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200
    listed = admin_client.get("/api/complaints?q=RM-LEGACY-100").json()
    assert len(listed) == 1
    assert listed[0]["attachments"][0]["id"] == 0
    assert listed[0]["attachments"][0]["filename"] == "legacy.png"

    res = admin_client.get("/api/complaints/RM-LEGACY-100/attachments/0")
    assert res.status_code == 200
    assert res.content == png


def test_private_vercel_blob_retrieval_range_and_errors(attachment_client, monkeypatch):
    _, testing_session, _ = attachment_client
    png = image_bytes()
    mp4 = mp4_bytes()

    class BlobNotFoundError(Exception):
        status_code = 404

    blob_store = {}

    async def fake_get_blob(pathname, access="public"):
        assert access == "private"
        if pathname not in blob_store:
            raise BlobNotFoundError("not found")
        return types.SimpleNamespace(body=blob_store[pathname])

    fake_blob_mod = types.ModuleType("vercel.blob")
    fake_blob_mod.get_blob = fake_get_blob
    fake_blob_mod.BlobNotFoundError = BlobNotFoundError
    fake_vercel_pkg = types.ModuleType("vercel")
    fake_vercel_pkg.blob = fake_blob_mod
    monkeypatch.setitem(sys.modules, "vercel", fake_vercel_pkg)
    monkeypatch.setitem(sys.modules, "vercel.blob", fake_blob_mod)
    monkeypatch.setattr(main.settings, "blob_store_id", "store_test_123")

    db = testing_session()
    complaint = Complaint(
        complaint_id="RM-CLOUD-001",
        description="Cloud attachment test",
        category="Electrical",
        department="Electrical",
        status="Submitted",
    )
    valid_key = "complaints/RM-CLOUD-001/video.mp4"
    corrupt_key = "complaints/RM-CLOUD-001/bad.png"
    missing_key = "complaints/RM-CLOUD-001/missing.png"
    blob_store[valid_key] = mp4
    blob_store[corrupt_key] = b"not-a-png"

    att_valid = ComplaintAttachment(filename="video.mp4", media_type="video", content_type="video/mp4", size_bytes=len(mp4), storage_path=f"vercel-blob:{valid_key}")
    att_corrupt = ComplaintAttachment(filename="bad.png", media_type="image", content_type="image/png", size_bytes=9, storage_path=f"vercel-blob:{corrupt_key}")
    att_missing = ComplaintAttachment(filename="missing.png", media_type="image", content_type="image/png", size_bytes=10, storage_path=f"vercel-blob:{missing_key}")
    att_trav = ComplaintAttachment(filename="evil.png", media_type="image", content_type="image/png", size_bytes=10, storage_path="vercel-blob:complaints/RM-OTHER-999/evil.png")
    complaint.attachments.extend([att_valid, att_corrupt, att_missing, att_trav])
    db.add(complaint)
    db.commit()
    ids = [att_valid.id, att_corrupt.id, att_missing.id, att_trav.id]
    db.close()

    admin_client = TestClient(main.app)
    assert admin_client.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"}).status_code == 200

    full = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[0]}")
    assert full.status_code == 200
    assert full.content == mp4

    partial = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[0]}", headers={"Range": "bytes=0-15"})
    assert partial.status_code == 206
    assert partial.content == mp4[:16]
    assert partial.headers["content-range"] == f"bytes 0-15/{len(mp4)}"

    corrupt = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[1]}")
    assert corrupt.status_code == 422

    missing = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[2]}")
    assert missing.status_code == 404

    traversal = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[3]}")
    assert traversal.status_code == 403

    monkeypatch.setattr(main.settings, "blob_store_id", "")
    unconfigured = admin_client.get(f"/api/complaints/RM-CLOUD-001/attachments/{ids[0]}")
    assert unconfigured.status_code == 503
