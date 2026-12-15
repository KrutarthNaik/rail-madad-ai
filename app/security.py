"""JWT authentication, readiness diagnostics, and password hashing for passenger and staff accounts."""
from base64 import urlsafe_b64encode, urlsafe_b64decode
from collections import deque
from hashlib import pbkdf2_hmac
import hmac
import logging
import secrets
import threading
import time

from fastapi import HTTPException, Request
import jwt
from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import PassengerUser, StaffUser

logger = logging.getLogger("rail_madad.auth")

SESSION_COOKIE = "rail_madad_staff"
SESSION_SECONDS = 8 * 60 * 60
PASSWORD_ITERATIONS = 310_000
ROLES = {"admin", "staff", "viewer"}
_PLACEHOLDER_PASSWORDS = {
    "change_me_min_12_characters",
    "changeme_min_12_characters",
    "your_password_here",
    "password123456",
}
_DUMMY_HASH = (
    f"pbkdf2_sha256${PASSWORD_ITERATIONS}$"
    f"{urlsafe_b64encode(b'rail-madad-dummy').decode()}$"
    f"{urlsafe_b64encode(b'0' * 32).decode()}"
)
_rate_limit_lock = threading.Lock()
_rate_limit_events: dict[str, deque[float]] = {}


def is_placeholder_password(password: str | None) -> bool:
    value = (password or "").strip().lower()
    if not value:
        return True
    if value in _PLACEHOLDER_PASSWORDS or value.startswith("change_me"):
        return True
    return False


def _client_ip(request: Request) -> str:
    if get_settings().vercel_deployment:
        forwarded = request.headers.get("x-vercel-forwarded-for") or request.headers.get("x-forwarded-for") or ""
        if forwarded:
            first_ip = forwarded.split(",", 1)[0].strip()
            if first_ip:
                return first_ip
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: Request, action: str, limit: int, window_seconds: int = 60) -> None:
    """Best-effort per-process limit; enforce stricter limits at the edge for public deployments."""
    client_ip = _client_ip(request)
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
            raise HTTPException(
                status_code=429,
                detail="Too many requests. Please try again shortly.",
                headers={"Retry-After": str(retry_after)},
            )
        events.append(now)


def staff_auth_configured() -> bool:
    settings = get_settings()
    return len(settings.session_secret or "") >= 32


def get_auth_readiness(db: Session) -> dict[str, bool]:
    """Check session signing secret, database connectivity, and enabled staff/admin accounts."""
    secret_ok = staff_auth_configured()
    db_ok = False
    enabled_staff = 0
    enabled_admins = 0
    try:
        db.execute(text("SELECT 1"))
        db_ok = True
        enabled_staff = db.query(StaffUser).filter(StaffUser.enabled.is_(True)).count()
        enabled_admins = db.query(StaffUser).filter(StaffUser.role == "admin", StaffUser.enabled.is_(True)).count()
    except SQLAlchemyError as exc:
        logger.error("Authentication database readiness check failed: %s", exc.__class__.__name__)

    if not secret_ok:
        logger.warning("Authentication unavailable: SESSION_SECRET is missing or shorter than 32 characters.")
    if db_ok and enabled_staff == 0:
        logger.warning("Staff authentication unavailable: no enabled staff or admin accounts exist in the database.")

    return {
        "database_ok": db_ok,
        "session_secret_configured": secret_ok,
        "auth_configured": db_ok and secret_ok,
        "staff_auth_configured": db_ok and secret_ok and enabled_staff > 0,
        "admin_configured": db_ok and secret_ok and enabled_admins > 0,
    }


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
    """Create the initial administrator from environment settings once; never overwrite or reactivate."""
    settings = get_settings()
    if not settings.staff_username or len(settings.staff_password) < 12 or not staff_auth_configured():
        return
    if is_placeholder_password(settings.staff_password):
        logger.warning("Skipped STAFF_PASSWORD bootstrap because a placeholder password was supplied.")
        return
    existing = db.query(StaffUser).filter(StaffUser.username == settings.staff_username).first()
    if existing is None:
        db.add(
            StaffUser(
                username=settings.staff_username,
                password_hash=hash_password(settings.staff_password),
                role="admin",
                enabled=True,
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()


def authenticate_staff_user(db: Session, username: str, password: str) -> tuple[StaffUser | None, str]:
    """Authenticate a staff/admin user and distinguish invalid credentials from disabled accounts."""
    if not staff_auth_configured():
        return None, "unavailable"
    cleaned = (username or "").strip()
    if not cleaned or not password:
        return None, "invalid_credentials"

    user = db.query(StaffUser).filter(StaffUser.username == cleaned).first()
    if user is None and "@" in cleaned:
        user = db.query(StaffUser).filter(func.lower(StaffUser.username) == cleaned.lower()).first()
    if user is None:
        check_password(password, _DUMMY_HASH)
        return None, "invalid_credentials"
    if not check_password(password, user.password_hash):
        return None, "invalid_credentials"
    if not user.enabled:
        return None, "account_disabled"
    return user, "ok"


def authenticate_passenger_user(db: Session, email: str, password: str) -> tuple[PassengerUser | None, str]:
    """Authenticate a passenger user and distinguish invalid credentials from disabled accounts."""
    if not staff_auth_configured():
        return None, "unavailable"
    cleaned = (email or "").strip().lower()
    if not cleaned or not password:
        return None, "invalid_credentials"
    user = db.query(PassengerUser).filter(PassengerUser.email == cleaned).first()
    if user is None:
        check_password(password, _DUMMY_HASH)
        return None, "invalid_credentials"
    if not check_password(password, user.password_hash):
        return None, "invalid_credentials"
    if not user.enabled:
        return None, "account_disabled"
    return user, "ok"


def verify_login(db: Session, username: str, password: str) -> StaffUser | None:
    user, status = authenticate_staff_user(db, username, password)
    return user if status == "ok" else None


def verify_passenger_login(db: Session, email: str, password: str) -> PassengerUser | None:
    user, status = authenticate_passenger_user(db, email, password)
    return user if status == "ok" else None


def create_session(user: StaffUser | PassengerUser, user_type: str = "staff") -> str:
    settings = get_settings()
    role = user.role if isinstance(user, StaffUser) else "passenger"
    now = int(time.time())
    return jwt.encode(
        {
            "sub": f"{user_type}:{user.id}",
            "typ": user_type,
            "role": role,
            "ver": user.auth_version,
            "iat": now,
            "exp": now + SESSION_SECONDS,
        },
        settings.session_secret,
        algorithm="HS256",
    )


def _current_identity(request: Request, db: Session) -> tuple[str, StaffUser | PassengerUser]:
    settings = get_settings()
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        raise HTTPException(status_code=401, detail="Sign-in required")
    try:
        if len(settings.session_secret or "") < 32:
            raise ValueError("JWT signing key is not configured")
        claims = jwt.decode(
            token,
            settings.session_secret,
            algorithms=["HS256"],
            options={"require": ["sub", "typ", "role", "ver", "iat", "exp"]},
        )
        user_type, raw_id = claims["sub"].split(":", 1)
        if user_type != claims["typ"] or user_type not in {"staff", "passenger"}:
            raise ValueError("invalid subject")
        model = StaffUser if user_type == "staff" else PassengerUser
        user = db.query(model).filter(model.id == int(raw_id), model.enabled.is_(True)).first()
        role = user.role if user_type == "staff" and user is not None else ("passenger" if user_type == "passenger" else None)
        if user is None or user.auth_version != int(claims["ver"]) or claims["role"] != role:
            raise ValueError("invalidated identity")
        return user_type, user
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=401,
            detail="Session expired. Please sign in again.",
            headers={"X-Auth-Reason": "session_expired"},
        )
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(
            status_code=401,
            detail="Session expired. Please sign in again.",
            headers={"X-Auth-Reason": "session_invalid"},
        )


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
