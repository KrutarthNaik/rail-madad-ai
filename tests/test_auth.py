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
