"""Offline-friendly staff authentication with signed sessions and hashed passwords."""
from base64 import urlsafe_b64encode, urlsafe_b64decode
from hashlib import pbkdf2_hmac, sha256
import hmac
import json
import secrets
import threading
import time
from collections import deque

from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import StaffUser

SESSION_COOKIE = "rail_madad_staff"
SESSION_SECONDS = 8 * 60 * 60
PASSWORD_ITERATIONS = 310_000
ROLES = {"admin", "staff", "viewer"}
_rate_limit_lock = threading.Lock()
_rate_limit_events: dict[str, deque[float]] = {}


def enforce_rate_limit(request: Request, action: str, limit: int, window_seconds: int = 60) -> None:
    """Best-effort per-process limit; enforce stricter limits at the edge for public deployments."""
    client_ip = request.client.host if request.client else "unknown"
    key = f"{action}:{client_ip}"
    now = time.monotonic()
    with _rate_limit_lock:
        if len(_rate_limit_events) > 10_000:
            _rate_limit_events.clear()
        events = _rate_limit_events.setdefault(key, deque())
        while events and now - events[0] >= window_seconds:
            events.popleft()
        if len(events) >= limit:
            retry_after = max(1, int(window_seconds - (now - events[0])))
            raise HTTPException(status_code=429, detail="Too many requests. Please try again shortly.", headers={"Retry-After": str(retry_after)})
        events.append(now)


def staff_auth_configured() -> bool:
    settings = get_settings()
    return bool(settings.session_secret)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = pbkdf2_hmac("sha256", password.encode(), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${urlsafe_b64encode(salt).decode()}${urlsafe_b64encode(digest).decode()}"


def check_password(password: str, stored: str) -> bool:
    try:
        algorithm, iterations, salt_text, digest_text = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        salt = urlsafe_b64decode(salt_text)
        expected = urlsafe_b64decode(digest_text)
        actual = pbkdf2_hmac("sha256", password.encode(), salt, int(iterations))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def bootstrap_admin(db: Session) -> None:
    """Create the initial administrator from .env once; never overwrite it."""
    settings = get_settings()
    if not settings.staff_username or len(settings.staff_password) < 12 or not settings.session_secret:
        return
    existing = db.query(StaffUser).filter(StaffUser.username == settings.staff_username).first()
    if existing is None:
        db.add(StaffUser(username=settings.staff_username, password_hash=hash_password(settings.staff_password), role="admin", enabled=True))
        db.commit()


def verify_login(db: Session, username: str, password: str) -> StaffUser | None:
    if not get_settings().session_secret:
        return None
    user = db.query(StaffUser).filter(StaffUser.username == username, StaffUser.enabled.is_(True)).first()
    if user is not None and check_password(password, user.password_hash):
        return user
    return None


def create_session(user: StaffUser) -> str:
    settings = get_settings()
    payload = urlsafe_b64encode(json.dumps({"uid": user.id, "ver": user.auth_version, "exp": int(time.time()) + SESSION_SECONDS}, separators=(",", ":")).encode()).decode().rstrip("=")
    signature = hmac.new(settings.session_secret.encode(), payload.encode(), sha256).digest()
    return payload + "." + urlsafe_b64encode(signature).decode().rstrip("=")


def require_staff(request: Request, db: Session) -> StaffUser:
    settings = get_settings()
    token = request.cookies.get(SESSION_COOKIE, "")
    try:
        payload, supplied_sig = token.split(".", 1)
        expected_sig = urlsafe_b64encode(hmac.new(settings.session_secret.encode(), payload.encode(), sha256).digest()).decode().rstrip("=")
        if not settings.session_secret or not hmac.compare_digest(supplied_sig, expected_sig):
            raise ValueError("invalid signature")
        data = json.loads(urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        if int(data.get("exp", 0)) < int(time.time()):
            raise ValueError("expired session")
        user = db.query(StaffUser).filter(StaffUser.id == int(data["uid"]), StaffUser.enabled.is_(True)).first()
        if user is None or user.auth_version != int(data["ver"]):
            raise ValueError("invalidated session")
        return user
    except Exception:
        raise HTTPException(status_code=401, detail="Staff sign-in required")


def require_roles(request: Request, db: Session, *allowed: str) -> StaffUser:
    user = require_staff(request, db)
    if user.role not in allowed:
        raise HTTPException(status_code=403, detail="Your staff role does not allow this action")
    return user
