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


def test_vercel_import_without_database_url_fails_closed_without_crash():
    import os
    import subprocess
    import sys

    env = os.environ.copy()
    env["VERCEL"] = "1"
    env.pop("DATABASE_URL", None)
    env.pop("POSTGRES_URL", None)
    env.pop("SESSION_SECRET", None)
    env.pop("BLOB_STORE_ID", None)
    env.pop("BLOB_READ_WRITE_TOKEN", None)
    env["VERCEL_URL"] = "rail-madad-check.vercel.app"

    script = (
        "from fastapi.testclient import TestClient; "
        "import app.database as dbmod, app.main as mainmod; "
        "assert dbmod.engine is None; "
        "assert dbmod.SessionLocal is None; "
        "assert dbmod.database_config_error; "
        "client = TestClient(mainmod.app, base_url='https://rail-madad-check.vercel.app'); "
        "assert client.get('/').status_code == 200; "
        "h = client.get('/api/health'); "
        "assert h.status_code == 503 and h.json()['database'] == 'unconfigured'; "
        "assert 'DATABASE_URL' in h.json()['missing_configuration']; "
        "a = client.get('/api/auth/status'); "
        "assert a.status_code == 503 and a.json()['database'] == 'unavailable'; "
        "assert client.get('/api/complaints').status_code == 503; "
        "print('OK')"
    )
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "OK" in proc.stdout


def test_vercel_import_accepts_postgres_url_uses_nullpool_and_tmp_upload_dir():
    import os
    import subprocess
    import sys
    import tempfile

    env = os.environ.copy()
    env["VERCEL"] = "1"
    env.pop("DATABASE_URL", None)
    env["POSTGRES_URL"] = "postgresql://user:pass@ep-pooler.neon.tech/neondb?sslmode=require"
    env["UPLOAD_DIR"] = "./uploads"
    env["SESSION_SECRET"] = "z" * 40

    expected_tmp = tempfile.gettempdir()
    script = f"""
import sqlalchemy
from sqlalchemy.pool import NullPool

captured = {{}}

def fake_create_engine(url, **kwargs):
    captured["url"] = url
    captured["kwargs"] = kwargs
    return type("FakeEngine", (), {{"url": url, "pool": NullPool(lambda: None)}})()

sqlalchemy.create_engine = fake_create_engine
import app.database as dbmod
import app.config as cfgmod

assert dbmod.database_config_error is None
assert dbmod.engine is not None
assert captured["url"].startswith("postgresql+psycopg://")
assert captured["kwargs"]["poolclass"] is NullPool
assert captured["kwargs"]["connect_args"] == {{"connect_timeout": 10}}
assert captured["kwargs"]["pool_pre_ping"] is True
assert str(cfgmod.get_settings().upload_dir).startswith({expected_tmp!r})
print("OK")
"""
    proc = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "OK" in proc.stdout


def test_run_schema_migrations_single_connection_pool_has_no_deadlock(tmp_path):
    import threading
    from sqlalchemy.pool import QueuePool
    from app.database import run_schema_migrations, schema_is_current

    db_file = tmp_path / "single_conn_pool.db"
    single_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        poolclass=QueuePool,
        pool_size=1,
        max_overflow=0,
        pool_timeout=5,
        connect_args={"check_same_thread": False},
    )
    try:
        assert schema_is_current(single_engine) is False
        # Must complete cleanly twice without exhausting pool_size=1, max_overflow=0
        run_schema_migrations(single_engine)
        assert schema_is_current(single_engine) is True
        run_schema_migrations(single_engine)

        # Concurrent callers sharing a 1-connection pool must serialize without deadlock.
        barrier = threading.Barrier(4)
        errors: list[BaseException] = []

        def worker():
            try:
                barrier.wait(timeout=5)
                run_schema_migrations(single_engine)
            except BaseException as exc:  # pragma: no cover - captured for assertion
                errors.append(exc)

        threads = [threading.Thread(target=worker) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=15)
        assert not errors, f"Concurrent migration errors: {errors!r}"
        assert schema_is_current(single_engine) is True
    finally:
        single_engine.dispose()


def test_postgres_migration_lock_timeouts_and_direct_url(monkeypatch):
    from sqlalchemy.pool import NullPool
    import app.database as dbmod

    executed: list[tuple[str, dict | None]] = []

    class FakeConn:
        dialect = types.SimpleNamespace(name="postgresql")

        def execute(self, stmt, params=None):
            executed.append((str(stmt), params))

    with dbmod.migration_lock(FakeConn()):
        pass

    sql_text = " | ".join(sql for sql, _ in executed)
    assert "set_config('lock_timeout'" in sql_text
    assert "set_config('statement_timeout'" in sql_text
    assert "pg_advisory_xact_lock" in sql_text

    # apply_statement_timeout issues transaction-local set_config on PostgreSQL
    executed.clear()

    class FakeDB:
        def get_bind(self):
            return types.SimpleNamespace(dialect=types.SimpleNamespace(name="postgresql"))

        def execute(self, stmt, params=None):
            executed.append((str(stmt), params))

    dbmod.apply_statement_timeout(FakeDB(), 5000)
    assert executed == [("SELECT set_config('statement_timeout', :val, true)", {"val": "5000ms"})]

    # create_migration_engine prefers DIRECT_DATABASE_URL and configures NullPool
    captured = {}

    def fake_create_engine(url, **kwargs):
        captured["url"] = url
        captured["kwargs"] = kwargs
        return types.SimpleNamespace(url=url, dispose=lambda: None)

    monkeypatch.setattr(dbmod, "create_engine", fake_create_engine)
    monkeypatch.setattr(dbmod.settings, "direct_database_url", "postgresql://u:p@ep-direct.neon.tech/neondb?sslmode=require")
    mig_engine, should_dispose = dbmod.create_migration_engine()
    assert should_dispose is True
    assert mig_engine is not dbmod.engine
    assert captured["url"].startswith("postgresql+psycopg://")
    assert captured["kwargs"]["poolclass"] is NullPool
    assert captured["kwargs"]["connect_args"] == {"connect_timeout": dbmod.settings.db_connect_timeout}


def test_config_reads_direct_database_url_fallbacks_and_startup_mode(monkeypatch, tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("", encoding="utf-8")
    monkeypatch.delenv("DIRECT_DATABASE_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://u:p@unpooled.neon.tech/db")
    monkeypatch.setenv("POSTGRES_URL_NON_POOLING", "postgresql://u:p@legacy.neon.tech/db")
    monkeypatch.setenv("RUN_MIGRATIONS_ON_STARTUP", "false")
    monkeypatch.setenv("DB_CONNECT_TIMEOUT", "7")
    monkeypatch.setenv("DB_POOL_TIMEOUT", "8")
    monkeypatch.setenv("DB_STATEMENT_TIMEOUT_MS", "12000")
    monkeypatch.setenv("DB_LOCK_TIMEOUT_MS", "6000")

    cfg = Settings(env_path=env_file, auto_generate_secret=False)
    assert cfg.direct_database_url == "postgresql://u:p@unpooled.neon.tech/db"
    assert cfg.run_migrations_on_startup == "false"
    assert cfg.db_connect_timeout == 7
    assert cfg.db_pool_timeout == 8
    assert cfg.db_statement_timeout_ms == 12000
    assert cfg.db_lock_timeout_ms == 6000


def test_lifespan_skips_migrations_when_schema_is_current(monkeypatch, tmp_path):
    from app.database import run_schema_migrations

    db_file = tmp_path / "startup_skip.db"
    test_engine = create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    TestingSession = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)
    run_schema_migrations(test_engine)

    called = {"migrate": 0, "backfill": 0}
    monkeypatch.setattr(main, "engine", test_engine)
    monkeypatch.setattr(main, "SessionLocal", TestingSession)
    monkeypatch.setattr(main.settings, "vercel_deployment", False)
    monkeypatch.setattr(main.settings, "app_env", "development")
    monkeypatch.setattr(main.settings, "run_migrations_on_startup", "auto")
    monkeypatch.setattr(main, "run_schema_migrations", lambda *_a, **_kw: called.__setitem__("migrate", called["migrate"] + 1))
    monkeypatch.setattr(main, "backfill_missing_status_history", lambda *_a, **_kw: called.__setitem__("backfill", called["backfill"] + 1))

    with TestClient(main.app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/static/styles.css").status_code == 200
        assert client.get("/static/app.js").status_code == 200
        assert client.get("/favicon.ico").status_code == 204
        health = client.get("/api/health")
        assert health.status_code == 200
        body = health.json()
        assert body["database"] == "ok"
        assert isinstance(body["configuration_ready"], bool)

    assert called == {"migrate": 0, "backfill": 0}
    test_engine.dispose()


def test_live_postgres_optional():
    import os
    pg_url = os.getenv("TEST_POSTGRES_URL", "").strip()
    if not pg_url:
        pytest.skip("TEST_POSTGRES_URL not set; live PostgreSQL verification runs against Vercel Neon deployment.")
    from app.database import _normalize_pg_url, run_schema_migrations, schema_is_current
    pg_engine = create_engine(_normalize_pg_url(pg_url), pool_pre_ping=True, connect_args={"connect_timeout": 10})
    try:
        run_schema_migrations(pg_engine)
        assert schema_is_current(pg_engine) is True
    finally:
        pg_engine.dispose()


def test_vercel_production_like_smoke_flow(vercel_runtime_env):
    import io
    from PIL import Image

    app, TestingSession, monkeypatch = vercel_runtime_env
    blob_store: dict[str, bytes] = {}

    async def fake_put_blob(pathname, content, access="private", content_type=None):
        assert access == "private"
        blob_store[pathname] = bytes(content)
        return types.SimpleNamespace(pathname=pathname)

    async def fake_get_blob(pathname, access="private"):
        assert access == "private"
        return types.SimpleNamespace(body=blob_store[pathname])

    fake_blob_mod = types.ModuleType("vercel.blob")
    fake_blob_mod.put_blob = fake_put_blob
    fake_blob_mod.get_blob = fake_get_blob
    fake_vercel_pkg = types.ModuleType("vercel")
    fake_vercel_pkg.blob = fake_blob_mod
    monkeypatch.setitem(sys.modules, "vercel", fake_vercel_pkg)
    monkeypatch.setitem(sys.modules, "vercel.blob", fake_blob_mod)
    monkeypatch.setattr(main.settings, "vercel_deployment", True)
    monkeypatch.setattr(main.settings, "blob_read_write_token", "vercel_blob_rw_smoke")

    # Add regular staff member for staff login smoke check
    db = TestingSession()
    db.add(StaffUser(username="staff_elec", password_hash=hash_password("StaffElecPass123!"), role="staff", department="Electrical", enabled=True, available=True))
    db.commit()
    db.close()

    pax = TestClient(app)
    staff = TestClient(app)
    admin = TestClient(app)

    assert pax.get("/").status_code == 200
    assert pax.get("/api/health").status_code == 200

    assert pax.post("/api/passenger/register", json={"email": "smoke@rail.test", "password": "SmokePassenger123!"}).status_code == 201
    assert staff.post("/api/staff/login", json={"username": "staff_elec", "password": "StaffElecPass123!"}).status_code == 200
    assert admin.post("/api/staff/login", json={"username": "admin_ops", "password": "AdminOpsPass123!"}).status_code == 200

    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "teal").save(buf, format="PNG")
    created = pax.post(
        "/api/complaints",
        data={"description": "Fan stopped working in coach B2", "train_number": "12951", "coach_number": "B2"},
        files=[("files", ("fan.png", buf.getvalue(), "image/png"))],
    )
    assert created.status_code == 200
    cid = created.json()["complaint_id"]
    att_id = created.json()["attachments"][0]["id"]

    assert pax.get(f"/api/complaints/{cid}").status_code == 200
    assert pax.get(f"/api/complaints/{cid}/attachments/{att_id}").status_code == 200
    assert staff.get(f"/api/complaints/{cid}/attachments/{att_id}").status_code == 200
    assert admin.get(f"/api/complaints/{cid}/attachments/{att_id}").status_code == 200
    assert pax.post("/api/chatbot", json={"message": f"What is the status of {cid}?"}).status_code == 200
