from contextlib import asynccontextmanager
import sys
import types

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app.config import Settings
from app.database import Base, get_db
from app.models import Complaint, PassengerUser, StaffUser
from app.security import _rate_limit_events, hash_password


def test_vercel_config_merges_hosts_and_detects_blob_token(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.setenv("ALLOWED_HOSTS", "https://custom.rail.example.com/, *.preview.local")
    monkeypatch.setenv("VERCEL_URL", "rail-madad-git-feat.vercel.app")
    monkeypatch.setenv("VERCEL_BRANCH_URL", "https://rail-madad-branch.vercel.app")
    monkeypatch.setenv("VERCEL_PROJECT_PRODUCTION_URL", "rail-madad.vercel.app")
    monkeypatch.setenv("BLOB_STORE_ID", "")
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_test_token")
    monkeypatch.setenv("SESSION_SECRET", "s" * 40)

    cfg = Settings(env_path=env_file, auto_generate_secret=False)
    assert cfg.vercel_deployment is True
    assert cfg.app_env == "production"
    assert cfg.blob_configured is True
    assert cfg.allowed_hosts == [
        "custom.rail.example.com",
        "*.preview.local",
        "rail-madad-git-feat.vercel.app",
        "rail-madad-branch.vercel.app",
        "rail-madad.vercel.app",
    ]


def test_validate_production_settings_enforces_vercel_postgres_blob_and_upload_cap(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    db.add(StaffUser(username="prod_admin", password_hash=hash_password("ProdAdminPass123!"), role="admin", enabled=True))
    db.commit()

    monkeypatch.setattr(main.settings, "session_secret", "p" * 40)
    monkeypatch.setattr(main.settings, "session_cookie_secure", True)
    monkeypatch.setattr(main.settings, "enable_hsts", True)
    monkeypatch.setattr(main.settings, "allowed_hosts", ["rail-madad.vercel.app"])
    monkeypatch.setattr(main.settings, "vercel_deployment", True)
    monkeypatch.setattr(main.settings, "database_url", "postgresql+psycopg://user:pass@host/db?sslmode=require")
    monkeypatch.setattr(main.settings, "blob_store_id", "")
    monkeypatch.setattr(main.settings, "blob_read_write_token", "vercel_blob_rw_123")
    monkeypatch.setattr(main.settings, "max_upload_mb", 4)

    # Valid Vercel config passes cleanly
    main.validate_production_settings(db)

    # SQLite rejected on Vercel
    monkeypatch.setattr(main.settings, "database_url", "sqlite:///./rail_madad.db")
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        main.validate_production_settings(db)
    monkeypatch.setattr(main.settings, "database_url", "postgresql+psycopg://user:pass@host/db")

    # Missing Blob credentials rejected
    monkeypatch.setattr(main.settings, "blob_read_write_token", "")
    with pytest.raises(RuntimeError, match="Blob"):
        main.validate_production_settings(db)
    monkeypatch.setattr(main.settings, "blob_read_write_token", "vercel_blob_rw_123")

    # Upload cap > 4 MB rejected on Vercel
    monkeypatch.setattr(main.settings, "max_upload_mb", 10)
    with pytest.raises(RuntimeError, match="MAX_UPLOAD_MB"):
        main.validate_production_settings(db)

    db.close()
    engine.dispose()


@pytest.fixture
def vercel_runtime_env(monkeypatch, tmp_path):
    _rate_limit_events.clear()
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    @asynccontextmanager
    async def no_lifespan(_app):
        yield

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(main.settings, "session_secret", "vercel-runtime-test-secret-long-enough-123")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    monkeypatch.setattr(main.settings, "upload_dir", upload_dir)
    monkeypatch.setattr(main.settings, "max_upload_mb", 4)
    monkeypatch.setattr(main.settings, "cron_secret", "cron-secret-value-at-least-16-chars")
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    main.app.dependency_overrides[get_db] = override_db

    db = TestingSession()
    db.add_all([
        StaffUser(username="admin_ops", password_hash=hash_password("AdminOpsPass123!"), role="admin", enabled=True),
        PassengerUser(email="pax@vercel.test", password_hash=hash_password("PassengerPass123!"), enabled=True),
    ])
    db.commit()
    db.close()

    try:
        yield main.app, TestingSession, monkeypatch
    finally:
        main.app.dependency_overrides.clear()
        engine.dispose()


def test_orphan_blob_cleanup_on_upload_and_db_failure(vercel_runtime_env):
    app, TestingSession, monkeypatch = vercel_runtime_env
    deleted_paths: list[str] = []
    uploaded_paths: list[str] = []
    upload_counter = {"n": 0}

    async def fake_put_blob(pathname, content, access="private", content_type=None):
        upload_counter["n"] += 1
        if upload_counter["n"] == 2:
            raise RuntimeError("transient blob outage")
        uploaded_paths.append(pathname)
        return types.SimpleNamespace(pathname=pathname)

    async def fake_delete_blob(pathname):
        deleted_paths.append(pathname)

    fake_blob_mod = types.ModuleType("vercel.blob")
    fake_blob_mod.put_blob = fake_put_blob
    fake_blob_mod.delete_blob = fake_delete_blob
    fake_vercel_pkg = types.ModuleType("vercel")
    fake_vercel_pkg.blob = fake_blob_mod
    monkeypatch.setitem(sys.modules, "vercel", fake_vercel_pkg)
    monkeypatch.setitem(sys.modules, "vercel.blob", fake_blob_mod)
    monkeypatch.setattr(main.settings, "vercel_deployment", True)
    monkeypatch.setattr(main.settings, "blob_read_write_token", "vercel_blob_rw_live_test")

    client = TestClient(app)
    assert client.post(
        "/api/passenger/login",
        json={"email": "pax@vercel.test", "password": "PassengerPass123!"},
    ).status_code == 200

    # 1. Second file fails mid-loop -> first file Blob must be cleaned up automatically
    from PIL import Image
    import io
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "navy").save(buf, format="PNG")
    png_bytes = buf.getvalue()

    res_mid_fail = client.post(
        "/api/complaints",
        data={"description": "Water leaking near vestibule"},
        files=[
            ("files", ("one.png", png_bytes, "image/png")),
            ("files", ("two.png", png_bytes, "image/png")),
        ],
    )
    assert res_mid_fail.status_code == 502
    assert len(uploaded_paths) == 1
    assert deleted_paths == uploaded_paths

    # 2. Upload succeeds, DB fails -> uploaded Blob must be cleaned up automatically
    upload_counter["n"] = 10
    deleted_paths.clear()
    uploaded_paths.clear()

    def failing_register(*args, **kwargs):
        raise RuntimeError("db unavailable")

    monkeypatch.setattr(main, "_register_complaint_in_db", failing_register)
    with pytest.raises(RuntimeError, match="db unavailable"):
        client.post(
            "/api/complaints",
            data={"description": "Fan broken in B2"},
            files=[("files", ("one.png", png_bytes, "image/png"))],
        )
    assert len(uploaded_paths) == 1
    assert deleted_paths == uploaded_paths


def test_csrf_origin_guard_health_failure_sw_cache_and_cron_methods(vercel_runtime_env):
    app, TestingSession, monkeypatch = vercel_runtime_env
    client = TestClient(app)

    assert client.post(
        "/api/passenger/login",
        json={"email": "pax@vercel.test", "password": "PassengerPass123!"},
    ).status_code == 200

    # Cross-origin cookie-authenticated POST is rejected with 403
    csrf_bad = client.post(
        "/api/chatbot",
        json={"message": "Hello"},
        headers={"Origin": "https://evil.example.org"},
    )
    assert csrf_bad.status_code == 403

    # Same-origin POST succeeds
    csrf_ok = client.post(
        "/api/chatbot",
        json={"message": "How do I register a complaint?"},
        headers={"Origin": "http://testserver"},
    )
    assert csrf_ok.status_code == 200

    # Service worker endpoint sets explicit no-cache
    sw = client.get("/service-worker.js")
    assert sw.status_code == 200
    assert "no-cache" in sw.headers.get("cache-control", "")

    # Cron supports GET (Vercel Cron) and validates CRON_SECRET cleanly
    assert client.get("/api/cron/sla").status_code == 401
    cron_ok = client.get(
        "/api/cron/sla",
        headers={"Authorization": "Bearer cron-secret-value-at-least-16-chars"},
    )
    assert cron_ok.status_code == 200
    assert cron_ok.json()["escalated_count"] == 0

    # x-vercel-forwarded-for isolates rate limit buckets cleanly on Vercel
    monkeypatch.setattr(main.settings, "vercel_deployment", True)
    _rate_limit_events.clear()
    for _ in range(2):
        r1 = client.get(
            "/api/complaints",
            headers={"x-vercel-forwarded-for": "198.51.100.1"},
        )
        assert r1.status_code == 200

    # /api/health returns 503 degraded without exposing DB internals
    class BrokenDB:
        def execute(self, *_args, **_kwargs):
            raise SQLAlchemyError("postgresql://secret_user:secret_pass@neon.tech/db")

        def close(self):
            pass

    def broken_db_dep():
        yield BrokenDB()

    app.dependency_overrides[get_db] = broken_db_dep
    health_err = client.get("/api/health")
    assert health_err.status_code == 503
    body = health_err.json()
    assert body["status"] == "degraded"
    assert body["database"] == "unavailable"
    assert "secret_pass" not in health_err.text
