from contextlib import asynccontextmanager

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app import main
from app import database
from app.database import Base, get_db
from app.models import PassengerUser, StaffUser
from app.security import SESSION_COOKIE, hash_password


@pytest.fixture
def client(monkeypatch):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    @asynccontextmanager
    async def no_lifespan(_app):
        yield

    main.app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr(main.app.router, "lifespan_context", no_lifespan)
    monkeypatch.setattr(main.settings, "session_secret", "test-only-jwt-secret-that-is-long-enough")
    monkeypatch.setattr(main.settings, "session_cookie_secure", False)
    with TestClient(main.app) as test_client:
        yield test_client, TestingSession
    main.app.dependency_overrides.clear()
    engine.dispose()


def register(client, email="passenger@example.in", password="secure-passphrase-123"):
    return client.post("/api/passenger/register", json={"email": email, "password": password})


def test_passenger_registration_hashes_password_and_issues_jwt(client):
    http, TestingSession = client
    response = http.post("/api/passenger/register", json={
        "email": "passenger@example.in",
        "password": "secure-passphrase-123",
        "role": "admin",
    })
    assert response.status_code == 201
    assert response.json() == {"email": "passenger@example.in", "role": "passenger"}
    cookie = response.cookies[SESSION_COOKIE]
    assert jwt.get_unverified_header(cookie)["alg"] == "HS256"
    assert response.headers["set-cookie"].lower().find("httponly") >= 0
    user = TestingSession().query(main.PassengerUser).filter_by(email="passenger@example.in").one()
    assert user.password_hash != "secure-passphrase-123"
    assert http.get("/api/auth/session").json()["role"] == "passenger"


def test_passenger_complaint_access_is_limited_to_owner(client):
    http, _ = client
    unauthenticated = TestClient(main.app)
    assert unauthenticated.get("/api/complaints").status_code == 401
    assert unauthenticated.post("/api/complaints", data={"description": "Dirty washroom"}).status_code == 401

    assert register(http).status_code == 201
    created = http.post("/api/complaints", data={"description": "Dirty washroom"})
    assert created.status_code == 200
    complaint_id = created.json()["complaint_id"]
    assert [item["complaint_id"] for item in http.get("/api/complaints").json()] == [complaint_id]
    assert http.get(f"/api/complaints/{complaint_id}").status_code == 200
    assert unauthenticated.get(f"/api/complaints/{complaint_id}").status_code == 401
    assert unauthenticated.get("/api/audit").status_code == 401

    other = TestClient(main.app)
    assert register(other, "other@example.in").status_code == 201
    assert other.get("/api/complaints").json() == []
    assert other.get(f"/api/complaints/{complaint_id}").status_code == 404
    assert other.post(f"/api/complaints/{complaint_id}/feedback", json={"feedback": "Thanks"}).status_code == 404
    assert other.post("/api/staff/users", json={"username": "attacker", "password": "secure-passphrase-123", "role": "admin"}).status_code == 403


@pytest.mark.parametrize("role,expected_status", [("staff", 200), ("viewer", 403)])
def test_staff_roles_gate_complaint_management(client, role, expected_status):
    http, TestingSession = client
    db = TestingSession()
    db.add(StaffUser(username=f"{role}_user", password_hash=hash_password("staff-password-123"), role=role, department="Water / Sanitation" if role == "staff" else None))
    db.commit()
    db.close()

    login = http.post("/api/staff/login", json={"username": f"{role}_user", "password": "staff-password-123"})
    assert login.status_code == 200
    assert jwt.decode(http.cookies[SESSION_COOKIE], main.settings.session_secret, algorithms=["HS256"])["role"] == role
    created = http.post("/api/complaints", data={"description": "No water"})
    assert created.status_code == 403
    assert http.get("/api/analytics").status_code == 200
    assert http.post("/api/staff/users", json={"username": "escalated", "password": "staff-password-123", "role": "admin"}).status_code == 403

    passenger_client = TestClient(main.app)
    assert register(passenger_client, f"{role}@example.in").status_code == 201
    complaint = passenger_client.post("/api/complaints", data={"description": "No water"})
    assert complaint.status_code == 200
    changed = http.patch(
        f"/api/complaints/{complaint.json()['complaint_id']}/status",
        json={"status": "Under Review"},
    )
    assert changed.status_code == expected_status
    assert passenger_client.get("/api/analytics").status_code == 403


def test_staff_login_accepts_configured_username_forms_and_handles_failures(client):
    http, TestingSession = client
    db = TestingSession()
    for username in ("station_staff", "staff@example.in"):
        db.add(StaffUser(username=username, password_hash=hash_password("staff-password-123"), role="staff"))
    db.commit()
    db.close()

    invalid_password = http.post("/api/staff/login", json={"username": "station_staff", "password": "wrong-password"})
    missing_user = http.post("/api/staff/login", json={"username": "missing_staff", "password": "staff-password-123"})
    assert invalid_password.status_code == missing_user.status_code == 401
    assert invalid_password.json()["detail"] == missing_user.json()["detail"] == "Invalid username or password"

    login = http.post("/api/staff/login", json={"username": "staff@example.in", "password": "staff-password-123"})
    assert login.status_code == 200
    assert http.get("/api/auth/session").json() == {
        "type": "staff", "username": "staff@example.in", "role": "staff",
    }
    assert http.post("/api/staff/users", json={"username": "not-allowed", "password": "another-password-123", "role": "admin"}).status_code == 403
    assert http.post("/api/auth/logout").status_code == 200
    assert http.get("/api/auth/session").status_code == 401


def test_admin_can_manage_staff_but_self_registration_cannot_escalate(client):
    http, TestingSession = client
    db = TestingSession()
    db.add(StaffUser(username="admin_user", password_hash=hash_password("admin-password-123"), role="admin"))
    db.commit()
    db.close()

    assert register(http, "new@example.in", "new-passphrase-1234").status_code == 201
    # Passenger credentials cannot call staff management, regardless of a supplied role.
    assert http.post("/api/staff/users", json={"username": "newstaff", "password": "staff-password-123", "role": "admin"}).status_code == 403

    assert http.post("/api/auth/logout").status_code == 200
    login = http.post("/api/staff/login", json={"username": "admin_user", "password": "admin-password-123"})
    assert login.status_code == 200
    created = http.post("/api/staff/users", json={"username": "newstaff", "password": "staff-password-123", "role": "staff"})
    assert created.status_code == 201
    assert created.json()["role"] == "staff"
    staff_client = TestClient(main.app)
    assert staff_client.post("/api/staff/login", json={"username": "newstaff", "password": "staff-password-123"}).status_code == 200
    assert http.patch("/api/staff/users/newstaff", json={"role": "viewer"}).status_code == 200
    assert staff_client.get("/api/auth/session").status_code == 401


def test_auth_schema_migration_preserves_existing_complaints(monkeypatch):
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    PassengerUser.__table__.create(engine)
    with engine.begin() as connection:
        connection.exec_driver_sql("CREATE TABLE complaints (id INTEGER PRIMARY KEY, complaint_id VARCHAR(40) NOT NULL)")
        connection.exec_driver_sql("INSERT INTO complaints (complaint_id) VALUES ('RM-LEGACY-001')")
    monkeypatch.setattr(database, "engine", engine)

    database.migrate_auth_schema()

    with engine.connect() as connection:
        row = connection.exec_driver_sql("SELECT complaint_id, passenger_user_id FROM complaints").one()
    assert row == ("RM-LEGACY-001", None)
    engine.dispose()


def test_missing_session_secret_blocks_auth_with_concise_503_and_fails_production(client, monkeypatch):
    http, TestingSession = client
    db = TestingSession()
    db.add(StaffUser(username="admin_ok", password_hash=hash_password("admin-password-123"), role="admin", enabled=True))
    db.commit()
    db.close()

    monkeypatch.setattr(main.settings, "session_secret", "")

    status_res = http.get("/api/auth/status")
    assert status_res.status_code == 200
    assert status_res.json()["auth_configured"] is False
    assert status_res.json()["staff_auth_configured"] is False

    cfg_res = http.get("/api/config")
    assert cfg_res.status_code == 200
    assert cfg_res.json()["staff_auth_configured"] is False

    staff_res = http.post("/api/staff/login", json={"username": "admin_ok", "password": "admin-password-123"})
    assert staff_res.status_code == 503
    assert "SESSION_SECRET" not in staff_res.json()["detail"]
    assert "STAFF_PASSWORD" not in staff_res.json()["detail"]

    reg_res = http.post("/api/passenger/register", json={"email": "blocked@example.in", "password": "secure-passphrase-123"})
    assert reg_res.status_code == 503
    assert "SESSION_SECRET" not in reg_res.json()["detail"]

    db = TestingSession()
    with pytest.raises(RuntimeError, match="SESSION_SECRET"):
        main.validate_production_settings(db)
    db.close()


def test_local_session_secret_autogen_persists_without_regeneration_and_db_path_anchored(tmp_path, monkeypatch):
    from app.config import PROJECT_ROOT, Settings, normalize_database_url

    env_file = tmp_path / ".env"
    env_file.write_text("APP_NAME=TestApp\nSESSION_SECRET=\n", encoding="utf-8")
    monkeypatch.delenv("SESSION_SECRET", raising=False)
    monkeypatch.setenv("APP_ENV", "development")
    monkeypatch.delenv("VERCEL", raising=False)

    s1 = Settings(env_path=env_file, auto_generate_secret=True)
    assert len(s1.session_secret) >= 32
    persisted_text = env_file.read_text(encoding="utf-8")
    assert "APP_NAME=TestApp" in persisted_text
    assert f"SESSION_SECRET={s1.session_secret}" in persisted_text

    # Subsequent server restarts preserve the exact generated secret.
    s2 = Settings(env_path=env_file, auto_generate_secret=True)
    assert s2.session_secret == s1.session_secret

    anchored = normalize_database_url("sqlite:///./rail_madad.db")
    assert anchored == f"sqlite:///{(PROJECT_ROOT / 'rail_madad.db').resolve().as_posix()}"


def test_missing_admin_and_idempotent_bootstrap_and_password_reset(client):
    from scripts.manage_admin import bootstrap_admin_account, reset_staff_password

    http, TestingSession = client
    res_missing = http.get("/api/auth/status")
    assert res_missing.status_code == 200
    assert res_missing.json()["staff_auth_configured"] is False
    assert res_missing.json()["admin_configured"] is False
    assert http.post("/api/staff/login", json={"username": "admin1", "password": "admin-password-123"}).status_code == 503

    db = TestingSession()
    admin1, created1 = bootstrap_admin_account(db, "admin1", "AdminPass!2026")
    assert created1 is True
    assert admin1.role == "admin" and admin1.enabled is True

    # Running bootstrap again never overwrites password or creates duplicates.
    admin1_again, created2 = bootstrap_admin_account(db, "admin2", "DifferentPass!2026")
    assert created2 is False
    assert admin1_again.username == "admin1"
    assert db.query(StaffUser).filter(StaffUser.role == "admin").count() == 1

    # Disable admin1 and verify bootstrap does not silently reactivate disabled accounts.
    admin1.enabled = False
    db.commit()
    disabled_check, created3 = bootstrap_admin_account(db, "admin1", "NewPassAttempt!2026")
    assert created3 is False
    assert disabled_check.enabled is False
    db.close()

    # Reset password with --enable=False preserves disabled state; add an enabled staff so service is active -> 403 disabled.
    db = TestingSession()
    db.add(StaffUser(username="active_staff", password_hash=hash_password("staff-password-123"), role="staff", enabled=True))
    db.commit()
    reset_staff_password(db, "admin1", "UpdatedAdminPass!2026", enable=False)
    db.close()
    assert http.post("/api/staff/login", json={"username": "admin1", "password": "UpdatedAdminPass!2026"}).status_code == 403

    db = TestingSession()
    reset_staff_password(db, "admin1", "UpdatedAdminPass!2026", enable=True)
    db.close()
    login1 = http.post("/api/staff/login", json={"username": "admin1", "password": "UpdatedAdminPass!2026"})
    assert login1.status_code == 200
    assert http.get("/api/auth/session").json()["role"] == "admin"

    # Resetting password again invalidates existing session via auth_version increment.
    db = TestingSession()
    reset_staff_password(db, "admin1", "SecondAdminPass!2026", enable=True)
    db.close()
    expired_res = http.get("/api/auth/session")
    assert expired_res.status_code == 401


def test_disabled_accounts_and_expired_jwt_messages(client):
    http, TestingSession = client
    db = TestingSession()
    db.add(StaffUser(username="enabled_admin", password_hash=hash_password("admin-password-123"), role="admin", enabled=True))
    db.add(StaffUser(username="disabled_staff", password_hash=hash_password("staff-password-123"), role="staff", enabled=False))
    db.add(PassengerUser(email="disabled_pax@example.in", password_hash=hash_password("pax-password-123"), enabled=False))
    db.commit()
    db.close()

    # Wrong password for disabled user still returns generic 401 (no account status leak).
    assert http.post("/api/staff/login", json={"username": "disabled_staff", "password": "wrong-password"}).status_code == 401
    # Valid password for disabled user returns 403 disabled message.
    dis_staff = http.post("/api/staff/login", json={"username": "disabled_staff", "password": "staff-password-123"})
    assert dis_staff.status_code == 403
    assert "disabled" in dis_staff.json()["detail"].lower()

    assert http.post("/api/passenger/login", json={"email": "disabled_pax@example.in", "password": "wrong-password"}).status_code == 401
    dis_pax = http.post("/api/passenger/login", json={"email": "disabled_pax@example.in", "password": "pax-password-123"})
    assert dis_pax.status_code == 403
    assert "disabled" in dis_pax.json()["detail"].lower()

    # Expired JWT returns clear Session expired message.
    expired_token = jwt.encode(
        {"sub": "staff:1", "typ": "staff", "role": "admin", "ver": 1, "iat": 1000, "exp": 1001},
        main.settings.session_secret,
        algorithm="HS256",
    )
    http.cookies.set(SESSION_COOKIE, expired_token)
    sess = http.get("/api/auth/session")
    assert sess.status_code == 401
    assert sess.json()["detail"] == "Session expired. Please sign in again."
    assert sess.headers.get("x-auth-reason") == "session_expired"


def test_database_connectivity_failure_returns_503(client):
    from sqlalchemy.exc import OperationalError

    http, _ = client

    class BrokenSession:
        def execute(self, *_args, **_kwargs):
            raise OperationalError("SELECT 1", {}, Exception("db down"))

        def close(self):
            pass

    def broken_db():
        yield BrokenSession()

    main.app.dependency_overrides[get_db] = broken_db
    res = http.get("/api/auth/status")
    assert res.status_code == 503
    assert res.json()["database"] == "unavailable"
    login_res = http.post("/api/staff/login", json={"username": "admin", "password": "password-12345"})
    assert login_res.status_code == 503
    assert "temporarily unavailable" in login_res.json()["detail"].lower()
