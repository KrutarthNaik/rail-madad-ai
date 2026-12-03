"""JWT authentication and password hashing for passenger and staff accounts."""
from base64 import urlsafe_b64encode, urlsafe_b64decode
from hashlib import pbkdf2_hmac
import hmac
import secrets
import threading
import time
from collections import deque

import jwt
from fastapi import HTTPException, Request
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import PassengerUser, StaffUser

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
    return len(settings.session_secret) >= 32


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
    if not settings.staff_username or len(settings.staff_password) < 12 or not staff_auth_configured():
        return
    existing = db.query(StaffUser).filter(StaffUser.username == settings.staff_username).first()
    if existing is None:
        db.add(StaffUser(username=settings.staff_username, password_hash=hash_password(settings.staff_password), role="admin", enabled=True))
        db.commit()


def verify_login(db: Session, username: str, password: str) -> StaffUser | None:
    if not staff_auth_configured():
        return None
    user = db.query(StaffUser).filter(StaffUser.username == username, StaffUser.enabled.is_(True)).first()
    if user is not None and check_password(password, user.password_hash):
        return user
    return None


def verify_passenger_login(db: Session, email: str, password: str) -> PassengerUser | None:
    if not staff_auth_configured():
        return None
    user = db.query(PassengerUser).filter(PassengerUser.email == email.lower(), PassengerUser.enabled.is_(True)).first()
    if user is not None and check_password(password, user.password_hash):
        return user
    return None


def create_session(user: StaffUser | PassengerUser, user_type: str = "staff") -> str:
    settings = get_settings()
    role = user.role if isinstance(user, StaffUser) else "passenger"
    now = int(time.time())
    return jwt.encode({
        "sub": f"{user_type}:{user.id}",
        "typ": user_type,
        "role": role,
        "ver": user.auth_version,
        "iat": now,
        "exp": now + SESSION_SECONDS,
    }, settings.session_secret, algorithm="HS256")


def _current_identity(request: Request, db: Session) -> tuple[str, StaffUser | PassengerUser]:
    settings = get_settings()
    token = request.cookies.get(SESSION_COOKIE, "")
    try:
        if len(settings.session_secret) < 32:
            raise ValueError("JWT signing key is not configured")
        claims = jwt.decode(token, settings.session_secret, algorithms=["HS256"], options={"require": ["sub", "typ", "role", "ver", "iat", "exp"]})
        user_type, raw_id = claims["sub"].split(":", 1)
        if user_type != claims["typ"] or user_type not in {"staff", "passenger"}:
            raise ValueError("invalid subject")
        model = StaffUser if user_type == "staff" else PassengerUser
        user = db.query(model).filter(model.id == int(raw_id), model.enabled.is_(True)).first()
        role = user.role if user_type == "staff" and user is not None else ("passenger" if user_type == "passenger" else None)
        if user is None or user.auth_version != int(claims["ver"]) or claims["role"] != role:
            raise ValueError("invalidated identity")
        return user_type, user
    except Exception:
        raise HTTPException(status_code=401, detail="Sign-in required")


def require_staff(request: Request, db: Session) -> StaffUser:
    user_type, user = _current_identity(request, db)
    if user_type != "staff":
        raise HTTPException(status_code=403, detail="Railway staff access required")
    return user


def require_passenger(request: Request, db: Session) -> PassengerUser:
    user_type, user = _current_identity(request, db)
    if user_type != "passenger":
        raise HTTPException(status_code=403, detail="Passenger account required")
    return user


def current_identity(request: Request, db: Session) -> tuple[str, StaffUser | PassengerUser]:
    return _current_identity(request, db)


def require_roles(request: Request, db: Session, *allowed: str) -> StaffUser:
    user = require_staff(request, db)
    if user.role not in allowed:
        raise HTTPException(status_code=403, detail="Your staff role does not allow this action")
    return user
