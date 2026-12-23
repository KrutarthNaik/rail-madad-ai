from contextlib import asynccontextmanager
import csv
from datetime import date, datetime, timedelta, timezone
import hmac
import io
import logging
from pathlib import Path
import re
from urllib.parse import urlsplit
from uuid import uuid4
import json
from typing import Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy import case, or_, text

from app.config import get_settings
from app.database import (
    Base,
    SessionLocal,
    apply_statement_timeout,
    backfill_missing_status_history,
    create_migration_engine,
    database_config_error,
    engine,
    get_db,
    migrate_ai_prediction_schema,
    migrate_assignment_schema,
    migrate_auth_schema,
    migrate_chatbot_schema,
    migrate_hitl_correction_schema,
    migrate_incident_grouping_schema,
    migrate_journey_schema,
    migrate_maintenance_schema,
    migrate_offline_idempotency_schema,
    migrate_sla_schema,
    migrate_verified_resolution_schema,
    migration_lock,
    run_schema_migrations,
    schema_is_current,
)
from app.models import AuditLog, ChatbotConversation, Complaint, ComplaintAICorrection, ComplaintAssignmentHistory, ComplaintAttachment, ComplaintDuplicateSuggestion, ComplaintResolutionRecord, ComplaintStatusHistory, IncidentGroup, InAppNotification, MaintenanceRecommendationAction, PassengerUser, SLAPolicy, StaffUser
from app.schemas import AICorrectionIn, AssignmentUpdate, AuditLogOut, ChatRequest, ComplaintAICorrectionOut, ComplaintAnalysisOut, ComplaintAttachmentOut, ComplaintOut, ComplaintResolutionOut, ComplaintStatusHistoryOut, ComplaintTrackingOut, FeedbackIn, InAppNotificationOut, IncidentGroupSummaryOut, JourneyLookupOut, JourneyLookupRequest, MaintenanceActionIn, MaintenanceActionOut, PassengerLogin, PassengerRegister, PassengerReopenIn, ResolutionConfirmationIn, ResolutionEstimateOut, SLAPolicyOut, SLAPolicyUpdate, StaffLogin, StaffUserCreate, StaffUserOut, StaffUserUpdate, StatusUpdate
from app.security import SESSION_COOKIE, SESSION_SECONDS, authenticate_passenger_user, authenticate_staff_user, bootstrap_admin, create_session, current_identity, enforce_rate_limit, get_auth_readiness, hash_password, require_passenger, require_roles, staff_auth_configured, verify_login, verify_passenger_login
from app.services.ai_pipeline import analyse_evidence, get_ai_runtime_status
from app.services.analytics import dashboard_metrics, sentiment_of
from app.services.chatbot import process_chat_turn, reply_to_passenger
from app.services.classifier import CATEGORY_RULES, Classification
from app.services.duplicates import (
    build_incident_group_summary,
    confirm_duplicate_suggestion,
    detect_and_store_duplicate_suggestions,
    list_suggestions_for_complaint,
    reject_duplicate_suggestion,
    sync_incident_group_on_status_change,
)
from app.services.estimation import (
    EstimationContext,
    estimate_complaint_resolution,
    get_estimation_context,
    invalidate_estimation_cache,
)
from app.services.maintenance import build_maintenance_intelligence, record_maintenance_recommendation_action
from app.services.routing import ROUTING_CONTACTS, route_complaint
from app.services.sla import SLA_DISCLAIMER, calculate_sla_deadline, compute_sla_fields, get_sla_policy, run_sla_escalations, update_sla_policy
from app.services.assignment import choose_staff
from app.services.notifications import add_notification, notify_staff_of_escalation
from app.services.uploads import (
    ALLOWED_EXTENSIONS,
    MAX_ATTACHMENTS,
    build_content_disposition,
    cleanup_private_blobs,
    fetch_private_blob,
    iter_file_range,
    parse_range_header,
    resolve_local_attachment_path,
    validate_blob_pathname,
    validate_stored_bytes,
    validate_stored_local_file,
    validate_upload,
)
from app.services.journey import get_journey_provider, is_valid_pnr, mask_pnr

settings = get_settings()
auth_logger = logging.getLogger("rail_madad.auth")

STATUS_TRANSITIONS = {
    "Submitted": {"Under Review", "Assigned", "Escalated"},
    "Assigned": {"Under Review", "In Progress", "Escalated"},
    "Under Review": {"Assigned", "In Progress", "Resolved", "Escalated"},
    "In Progress": {"Under Review", "Resolved", "Escalated"},
    "Escalated": {"Under Review", "Assigned", "In Progress", "Resolved"},
    "Resolved": {"In Progress", "Closed"},
    "Closed": set(),
}
STATUS_PROGRESS = {
    "Submitted": 10, "Assigned": 25, "Under Review": 35,
    "Escalated": 50, "In Progress": 65, "Resolved": 90, "Closed": 100,
}
ALLOWED_CATEGORIES = set(CATEGORY_RULES.keys()) | {"Other"}
SEVERITY_PRIORITY = {"Critical": 100, "High": 80, "Medium": 50, "Low": 20}
SENSITIVE_NO_PHOTO_CATEGORIES = {"Medical Assistance", "Security", "Staff Behaviour"}


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        auth_logger.warning("Could not create upload directory at startup: %s", exc.__class__.__name__)

    if engine is None or SessionLocal is None:
        issues = collect_production_config_problems(None)
        app.state.startup_issues = issues
        auth_logger.error(
            "Startup running in degraded unconfigured mode: %s",
            database_config_error or "; ".join(issues),
        )
        yield
        return

    try:
        schema_current = schema_is_current(engine)
        should_migrate = settings.run_migrations_on_startup == "true" or (
            settings.run_migrations_on_startup != "false" and not schema_current
        )
        if should_migrate:
            mig_engine, should_dispose = create_migration_engine()
            try:
                run_schema_migrations(mig_engine)
            finally:
                if should_dispose:
                    mig_engine.dispose()
        elif not schema_current:
            auth_logger.warning(
                "Database schema requires migration, but RUN_MIGRATIONS_ON_STARTUP=false. "
                "Run `python scripts/migrate_db.py` before serving traffic."
            )

        db = SessionLocal()
        try:
            if should_migrate:
                backfill_missing_status_history(db)
            if settings.staff_username and settings.staff_password:
                bootstrap_admin(db)
            if settings.vercel_deployment:
                issues = collect_production_config_problems(db) if schema_current or should_migrate else [
                    "Database schema migrations are pending; run scripts/migrate_db.py"
                ]
                app.state.startup_issues = issues
                if issues:
                    auth_logger.error("Unsafe Vercel configuration: %s", "; ".join(issues))
            elif settings.app_env == "production":
                app.state.startup_issues = []
                validate_production_settings(db)
            else:
                app.state.startup_issues = []
                if schema_current or should_migrate:
                    readiness = get_auth_readiness(db)
                    if not readiness["admin_configured"]:
                        auth_logger.warning(
                            "No enabled administrator account is configured yet. Run scripts/manage_admin.py bootstrap for local setup."
                        )
        finally:
            db.close()
    except SQLAlchemyError as exc:
        if settings.vercel_deployment:
            app.state.startup_issues = [f"Database startup check failed ({exc.__class__.__name__})"]
            auth_logger.error("Vercel database startup check failed: %s", exc.__class__.__name__)
        else:
            raise
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="Prototype AI-assisted passenger grievance classification and routing.",
    lifespan=lifespan,
    docs_url=None if settings.app_env == "production" else "/docs",
    redoc_url=None if settings.app_env == "production" else "/redoc",
    openapi_url=None if settings.app_env == "production" else "/openapi.json",
)
if settings.app_env == "production":
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=settings.allowed_hosts)
app.mount("/static", StaticFiles(directory=Path(__file__).parent / "static"), name="static")


def collect_production_config_problems(db: Session | None) -> list[str]:
    problems = []
    if len(settings.session_secret) < 32:
        problems.append("SESSION_SECRET must contain at least 32 characters")
    if not settings.session_cookie_secure:
        problems.append("SESSION_COOKIE_SECURE must be true behind HTTPS")
    if not settings.enable_hsts:
        problems.append("ENABLE_HSTS must be true behind HTTPS")
    if not settings.allowed_hosts or "*" in settings.allowed_hosts:
        problems.append("ALLOWED_HOSTS must list the exact public hostnames")
    if settings.vercel_deployment and not any(host not in {"localhost", "127.0.0.1"} for host in settings.allowed_hosts):
        problems.append("VERCEL_URL or an explicit ALLOWED_HOSTS value is required for host validation")
    if db is None:
        problems.append(database_config_error or "DATABASE_URL is not configured")
    elif db.query(StaffUser).filter(StaffUser.role == "admin", StaffUser.enabled.is_(True)).count() == 0:
        problems.append("An enabled admin account is required; configure STAFF_USERNAME and STAFF_PASSWORD for initial setup")
    if settings.vercel_deployment and settings.database_url.startswith("sqlite"):
        problems.append("Persistent PostgreSQL DATABASE_URL is required on Vercel deployments")
    if settings.vercel_deployment and not settings.blob_configured:
        problems.append("Private Vercel Blob storage (BLOB_STORE_ID or BLOB_READ_WRITE_TOKEN) is required on Vercel")
    if settings.vercel_deployment and settings.max_upload_mb > 4:
        problems.append("MAX_UPLOAD_MB must be 4 or lower on Vercel due to its function request body limit")
    return problems


def validate_production_settings(db: Session) -> None:
    problems = collect_production_config_problems(db)
    if problems:
        raise RuntimeError("Unsafe production configuration: " + "; ".join(problems))


@app.middleware("http")
async def security_headers(request: Request, call_next):
    if (
        request.method in {"POST", "PUT", "PATCH", "DELETE"}
        and request.cookies.get(SESSION_COOKIE)
        and request.url.path != "/api/cron/sla"
    ):
        origin_header = (request.headers.get("origin") or "").strip()
        if origin_header:
            origin_netloc = urlsplit(origin_header).netloc.lower()
            host_header = request.headers.get("host", "").split(",", 1)[0].strip().lower()
            if not origin_netloc or not host_header or origin_netloc != host_header:
                return JSONResponse({"detail": "Cross-site state-changing request rejected."}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    response.headers["Content-Security-Policy"] = "default-src 'self'; base-uri 'self'; object-src 'none'; frame-ancestors 'none'; form-action 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'"
    if settings.enable_hsts:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/", include_in_schema=False)
def home():
    return FileResponse(Path(__file__).parent / "static" / "index.html")


@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    return Response(status_code=204)


@app.get("/service-worker.js", include_in_schema=False)
def service_worker():
    # Serve from the site root so the worker can cache the app shell.
    return FileResponse(
        Path(__file__).parent / "static" / "service-worker.js",
        media_type="application/javascript",
        headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
    )


def _get_optional_db():
    override = app.dependency_overrides.get(get_db)
    if override is not None:
        gen = override()
        try:
            yield next(gen)
        finally:
            gen.close()
        return
    if SessionLocal is None:
        yield None
        return
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@app.get("/api/health")
def health(response: Response, db: Session | None = Depends(_get_optional_db)):
    if db is None:
        response.status_code = 503
        missing = []
        if database_config_error or settings.database_url.startswith("sqlite"):
            missing.append("DATABASE_URL")
        if len(settings.session_secret) < 32:
            missing.append("SESSION_SECRET")
        if settings.vercel_deployment and not settings.blob_configured:
            missing.append("BLOB_STORE_ID or BLOB_READ_WRITE_TOKEN")
        return {
            "status": "degraded",
            "database": "unconfigured",
            "app": settings.app_name,
            "mode": settings.app_env,
            "missing_configuration": missing,
        }
    try:
        apply_statement_timeout(db, 5000)
        db.execute(text("SELECT 1"))
        config_ready = len(collect_production_config_problems(db)) == 0
    except SQLAlchemyError as exc:
        auth_logger.error("Health check database failure: %s", exc.__class__.__name__)
        response.status_code = 503
        return {"status": "degraded", "database": "unavailable", "app": settings.app_name, "mode": settings.app_env}
    return {
        "status": "ok",
        "database": "ok",
        "app": settings.app_name,
        "mode": settings.app_env,
        "max_upload_mb": settings.max_upload_mb,
        "configuration_ready": config_ready,
    }


@app.get("/api/auth/status")
def auth_status(response: Response, db: Session | None = Depends(_get_optional_db)):
    if db is None:
        response.status_code = 503
        return {
            "status": "unavailable",
            "database": "unavailable",
            "auth_configured": False,
            "staff_auth_configured": False,
            "admin_configured": False,
            "detail": "Authentication service is temporarily unavailable.",
        }
    readiness = get_auth_readiness(db)
    if not readiness["database_ok"]:
        response.status_code = 503
        return {
            "status": "unavailable",
            "database": "unavailable",
            "auth_configured": False,
            "staff_auth_configured": False,
            "admin_configured": False,
            "detail": "Authentication service is temporarily unavailable.",
        }
    return {
        "status": "ok" if readiness["staff_auth_configured"] else "degraded",
        "database": "ok",
        "auth_configured": readiness["auth_configured"],
        "staff_auth_configured": readiness["staff_auth_configured"],
        "admin_configured": readiness["admin_configured"],
    }


@app.post("/api/staff/login")
def staff_login(request: Request, payload: StaffLogin, response: Response, db: Session = Depends(get_db)):
    enforce_rate_limit(request, "staff_login", 20)
    try:
        readiness = get_auth_readiness(db)
    except SQLAlchemyError as exc:
        auth_logger.error("Staff login aborted due to database error: %s", exc.__class__.__name__)
        raise HTTPException(503, "Authentication service is temporarily unavailable. Please try again shortly.")
    if not readiness["database_ok"]:
        raise HTTPException(503, "Authentication service is temporarily unavailable. Please try again shortly.")
    if not readiness["staff_auth_configured"]:
        raise HTTPException(503, "Staff sign-in is temporarily unavailable. Please contact your administrator.")
    try:
        user, auth_state = authenticate_staff_user(db, payload.username, payload.password)
    except SQLAlchemyError as exc:
        auth_logger.error("Staff credential check failed due to database error: %s", exc.__class__.__name__)
        raise HTTPException(503, "Authentication service is temporarily unavailable. Please try again shortly.")
    if auth_state == "account_disabled":
        raise HTTPException(403, "This account is disabled. Please contact your administrator.")
    if user is None:
        raise HTTPException(401, "Invalid username or password")
    response.set_cookie(SESSION_COOKIE, create_session(user), httponly=True, secure=settings.session_cookie_secure, samesite="strict", max_age=SESSION_SECONDS, path="/")
    return {"username": user.username, "role": user.role}


@app.post("/api/passenger/register", status_code=201)
def passenger_register(request: Request, payload: PassengerRegister, response: Response, db: Session = Depends(get_db)):
    enforce_rate_limit(request, "passenger_register", 10)
    try:
        readiness = get_auth_readiness(db)
    except SQLAlchemyError as exc:
        auth_logger.error("Passenger registration failed readiness check: %s", exc.__class__.__name__)
        raise HTTPException(503, "Registration service is temporarily unavailable. Please try again shortly.")
    if not readiness["database_ok"] or not readiness["auth_configured"]:
        raise HTTPException(503, "Registration is temporarily unavailable. Please contact your administrator.")
    email = payload.email.strip().lower()
    try:
        if db.query(PassengerUser).filter(PassengerUser.email == email).first():
            raise HTTPException(409, "An account with that email already exists")
        user = PassengerUser(email=email, password_hash=hash_password(payload.password))
        db.add(user)
        db.commit()
        db.refresh(user)
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        auth_logger.error("Passenger registration database error: %s", exc.__class__.__name__)
        raise HTTPException(503, "Registration service is temporarily unavailable. Please try again shortly.")
    response.set_cookie(SESSION_COOKIE, create_session(user, "passenger"), httponly=True, secure=settings.session_cookie_secure, samesite="strict", max_age=SESSION_SECONDS, path="/")
    return {"email": user.email, "role": "passenger"}


@app.post("/api/passenger/login")
def passenger_login(request: Request, payload: PassengerLogin, response: Response, db: Session = Depends(get_db)):
    enforce_rate_limit(request, "passenger_login", 20)
    try:
        readiness = get_auth_readiness(db)
    except SQLAlchemyError as exc:
        auth_logger.error("Passenger login failed readiness check: %s", exc.__class__.__name__)
        raise HTTPException(503, "Authentication service is temporarily unavailable. Please try again shortly.")
    if not readiness["database_ok"] or not readiness["auth_configured"]:
        raise HTTPException(503, "Sign-in is temporarily unavailable. Please contact your administrator.")
    try:
        user, auth_state = authenticate_passenger_user(db, payload.email.strip().lower(), payload.password)
    except SQLAlchemyError as exc:
        auth_logger.error("Passenger credential check database error: %s", exc.__class__.__name__)
        raise HTTPException(503, "Authentication service is temporarily unavailable. Please try again shortly.")
    if auth_state == "account_disabled":
        raise HTTPException(403, "This account is disabled. Please contact support.")
    if user is None:
        raise HTTPException(401, "Invalid email or password")
    response.set_cookie(SESSION_COOKIE, create_session(user, "passenger"), httponly=True, secure=settings.session_cookie_secure, samesite="strict", max_age=SESSION_SECONDS, path="/")
    return {"email": user.email, "role": "passenger"}


@app.get("/api/auth/session")
def auth_session(request: Request, db: Session = Depends(get_db)):
    user_type, user = current_identity(request, db)
    if user_type == "staff":
        return {"type": "staff", "username": user.username, "role": user.role}
    return {"type": "passenger", "email": user.email, "role": "passenger"}


@app.post("/api/auth/logout")
@app.post("/api/staff/logout")
def auth_logout(response: Response):
    response.delete_cookie(SESSION_COOKIE, path="/", samesite="strict", secure=settings.session_cookie_secure, httponly=True)
    return {"ok": True}


@app.get("/api/staff/session")
def staff_session(request: Request, db: Session = Depends(get_db)):
    user = require_roles(request, db, "admin", "staff", "viewer")
    return {"type": "staff", "username": user.username, "role": user.role}


@app.get("/api/staff/users", response_model=list[StaffUserOut])
def list_staff_users(request: Request, db: Session = Depends(get_db)):
    require_roles(request, db, "admin")
    return db.query(StaffUser).order_by(StaffUser.username.asc()).all()


@app.post("/api/staff/users", response_model=StaffUserOut, status_code=201)
def create_staff_user(payload: StaffUserCreate, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin")
    username = payload.username.strip()
    if db.query(StaffUser).filter(StaffUser.username == username).first():
        raise HTTPException(409, "That username already exists")
    user = StaffUser(username=username, password_hash=hash_password(payload.password), role=payload.role, department=payload.department, available=payload.available)
    db.add(user)
    db.add(AuditLog(actor=actor.username, action="staff_user_created", details=json.dumps({"username": username, "role": payload.role})))
    db.commit()
    invalidate_estimation_cache()
    db.refresh(user)
    return user


@app.patch("/api/staff/users/{username}", response_model=StaffUserOut)
def update_staff_user(username: str, payload: StaffUserUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin")
    user = db.query(StaffUser).filter(StaffUser.username == username).first()
    if user is None:
        raise HTTPException(404, "Staff user not found")
    if user.username == actor.username and ((payload.role is not None and payload.role != "admin") or payload.enabled is False):
        raise HTTPException(400, "An administrator cannot demote or disable their own account")
    changing_admin_to_nonadmin = user.role == "admin" and ((payload.role is not None and payload.role != "admin") or payload.enabled is False)
    if changing_admin_to_nonadmin:
        active_admins = db.query(StaffUser).filter(StaffUser.role == "admin", StaffUser.enabled.is_(True)).count()
        if active_admins <= 1:
            raise HTTPException(400, "The last active administrator cannot be disabled or demoted")
    changes = {}
    if payload.role is not None:
        user.role = payload.role
        changes["role"] = payload.role
    if payload.enabled is not None:
        user.enabled = payload.enabled
        changes["enabled"] = payload.enabled
    if payload.password is not None:
        user.password_hash = hash_password(payload.password)
        changes["password_changed"] = True
    if "department" in payload.model_fields_set:
        user.department = payload.department
        changes["department"] = payload.department
    if payload.available is not None:
        user.available = payload.available
        changes["available"] = payload.available
    if payload.password is not None or payload.enabled is not None or payload.role is not None:
        user.auth_version += 1
    db.add(AuditLog(actor=actor.username, action="staff_user_updated", details=json.dumps({"username": username, **changes})))
    db.commit()
    invalidate_estimation_cache()
    db.refresh(user)
    return user


@app.post("/api/journey/lookup", response_model=JourneyLookupOut)
def lookup_journey(payload: JourneyLookupRequest, request: Request, db: Session = Depends(get_db)):
    require_passenger(request, db)
    if not is_valid_pnr(payload.pnr):
        raise HTTPException(422, "PNR must contain exactly 10 digits.")
    masked = mask_pnr(payload.pnr)
    provider = get_journey_provider(settings.journey_provider)
    if provider is None:
        return JourneyLookupOut(
            pnr_masked=masked,
            available=False,
            provider="disabled",
            is_mock=False,
            message="Journey verification is unavailable. Enter journey details manually.",
        )
    try:
        details = provider.lookup(payload.pnr)
    except Exception:
        return JourneyLookupOut(
            pnr_masked=masked,
            available=False,
            provider=provider.provider_id,
            is_mock=provider.is_mock,
            message="Journey verification failed. Enter journey details manually.",
        )
    if details is None:
        return JourneyLookupOut(
            pnr_masked=masked,
            available=False,
            provider=provider.provider_id,
            is_mock=provider.is_mock,
            message="No journey details were available. Enter them manually.",
        )
    return JourneyLookupOut(
        pnr_masked=masked,
        available=True,
        provider=provider.provider_id,
        is_mock=provider.is_mock,
        message="DEMO DATA — not railway records. Review and replace any values before submitting." if provider.is_mock else "Journey details retrieved.",
        train_number=details.train_number,
        train_name=details.train_name,
        journey_date=details.journey_date,
        coach_number=details.coach_number,
        seat_number=details.seat_number,
        journey_from=details.journey_from,
        journey_to=details.journey_to,
    )


@app.post("/api/complaints/analyse", response_model=ComplaintAnalysisOut)
async def preview_complaint_analysis(
    request: Request,
    description: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    db: Session = Depends(get_db),
):
    require_passenger(request, db)
    enforce_rate_limit(request, "complaint_analysis", 20)
    uploads = [item for item in (files or []) if item.filename]
    if file and file.filename:
        uploads.append(file)
    if len(uploads) > MAX_ATTACHMENTS:
        raise HTTPException(400, f"Choose no more than {MAX_ATTACHMENTS} attachments.")
    clean_description = (description or "").strip()
    if not clean_description and not uploads:
        raise HTTPException(422, "Enter a complaint description or attach at least one file.")
    max_total_bytes = settings.max_upload_mb * 1024 * 1024
    total_bytes = 0
    staged: list[tuple[Path, str]] = []
    try:
        for upload in uploads:
            remaining = max_total_bytes - total_bytes
            content = await upload.read(remaining + 1)
            if len(content) > remaining:
                raise HTTPException(413, f"Combined attachment size exceeds the {settings.max_upload_mb} MB upload limit.")
            media_type, _ = validate_upload(upload.filename, content, max_total_bytes)
            temporary = settings.upload_dir / f"{uuid4().hex}{Path(upload.filename).suffix.lower()}"
            temporary.write_bytes(content)
            staged.append((temporary, media_type))
            total_bytes += len(content)
        result = analyse_evidence(
            clean_description,
            staged,
            max_video_frames=settings.max_video_frames,
            max_text_chars=settings.max_ai_text_chars,
            review_threshold=settings.ai_review_threshold,
        )
        return result
    except OSError as exc:
        raise HTTPException(500, "The evidence could not be prepared for analysis. Please try again.") from exc
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


def _register_complaint_in_db(
    db: Session,
    passenger: PassengerUser,
    *,
    clean_description: str,
    result: dict[str, Any],
    classification_override: Classification | None = None,
    passenger_name: str | None = None,
    passenger_contact: str | None = None,
    train_number: str | None = None,
    train_name: str | None = None,
    coach_number: str | None = None,
    seat_number: str | None = None,
    parsed_journey_date: date | None = None,
    journey_from: str | None = None,
    journey_to: str | None = None,
    clean_key: str | None = None,
    complaint_id: str | None = None,
    validated_uploads: list[dict[str, Any]] | None = None,
    stored_paths: list[str] | None = None,
    saved_paths: list[Path] | None = None,
) -> tuple[Complaint, bool, datetime]:
    """Persist a validated complaint using shared routing, SLA, assignment, and idempotency logic."""
    if clean_key:
        existing = db.query(Complaint).filter(Complaint.idempotency_key == clean_key).first()
        if existing is not None:
            if existing.passenger_user_id != passenger.id:
                raise HTTPException(409, "This idempotency key belongs to a different passenger account.")
            return existing, True, existing.created_at

    uploads_list = validated_uploads or []
    paths_list = stored_paths or []
    local_saved = saved_paths or []
    final_complaint_id = complaint_id or ("RM-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + uuid4().hex[:16].upper())
    media_type = uploads_list[0]["media_type"] if uploads_list else "text"
    original_filename = uploads_list[0]["filename"] if uploads_list else None
    primary_media_path = paths_list[0] if paths_list else None
    classification = classification_override or result["classification"]
    routing = route_complaint(classification.category, classification.department)
    assignee = choose_staff(db, routing["department"])
    summary = result["summary"]
    if train_number:
        summary += f" Train: {train_number}."
    if coach_number:
        summary += f" Coach: {coach_number}."
    if result.get("processing_notes"):
        summary += " Processing: " + ", ".join(result["processing_notes"]) + "."

    now = datetime.now(timezone.utc)
    sla_policy = get_sla_policy(db)
    sla_deadline = calculate_sla_deadline(now, classification.severity, sla_policy)

    complaint = Complaint(
        complaint_id=final_complaint_id,
        idempotency_key=clean_key,
        passenger_user_id=passenger.id,
        passenger_name=passenger_name or passenger.email,
        passenger_contact=passenger_contact,
        train_number=train_number,
        train_name=train_name,
        coach_number=coach_number,
        seat_number=seat_number,
        journey_date=parsed_journey_date,
        journey_from=journey_from,
        journey_to=journey_to,
        description=clean_description or None,
        media_type=media_type,
        media_filename=original_filename,
        media_path=primary_media_path,
        transcript=result.get("transcript", ""),
        ocr_text=result.get("ocr_text", ""),
        extracted_metadata=json.dumps({
            **result.get("metadata", {}),
            "evidence_statuses": result.get("evidence_statuses", []),
            "vision_labels": result.get("vision_labels", []),
            "model_scores": result.get("confidence_info", {}).get("model_scores", {}),
        }, ensure_ascii=False, default=str),
        category=classification.category,
        subcategory=classification.subcategory,
        severity=classification.severity,
        priority_score=classification.priority_score,
        department=routing["department"],
        ai_predicted_category=classification.category,
        ai_predicted_subcategory=classification.subcategory,
        ai_predicted_severity=classification.severity,
        ai_predicted_department=routing["department"],
        ai_confidence=classification.confidence,
        ai_evidence_sources=json.dumps(result.get("evidence_sources", ["text"])),
        ai_confidence_info=json.dumps(result.get("confidence_info", {}), ensure_ascii=False),
        manual_review_required=bool(result.get("manual_review_required", False)),
        ai_method=result.get("ai_method", "keyword_baseline"),
        ai_summary=summary,
        status="Assigned" if assignee else "Submitted",
        human_reviewed=False,
        sla_deadline=sla_deadline,
        created_at=now,
        updated_at=now,
    )
    complaint.assigned_to = assignee.username if assignee else None
    for item, storage_path in zip(uploads_list, paths_list):
        complaint.attachments.append(ComplaintAttachment(
            filename=item["filename"],
            media_type=item["media_type"],
            content_type=item["content_type"],
            size_bytes=len(item["content"]),
            storage_path=storage_path,
        ))
    db.add(complaint)
    try:
        db.flush()
        db.add(ComplaintAssignmentHistory(
            complaint_pk=complaint.id,
            from_username=None,
            to_username=complaint.assigned_to,
            department=complaint.department,
            actor_username="system",
            action="auto_assigned" if assignee else "queued_unassigned",
        ))
        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id, from_status=None, to_status=complaint.status,
            actor_username="system", note="Complaint submitted.",
        ))
        if assignee:
            message = f"Complaint {complaint.complaint_id} was assigned to {assignee.username}."
            add_notification(db, complaint, "assigned", "Complaint assigned", message, passenger=True, staff_username=assignee.username)
        detect_and_store_duplicate_suggestions(db, complaint, now=now)
        db.commit()
        invalidate_estimation_cache()
    except IntegrityError as exc:
        db.rollback()
        if not settings.vercel_deployment:
            for path in local_saved:
                path.unlink(missing_ok=True)
        if clean_key:
            existing = db.query(Complaint).filter(Complaint.idempotency_key == clean_key).first()
            if existing is not None:
                if existing.passenger_user_id != passenger.id:
                    raise HTTPException(409, "This idempotency key belongs to a different passenger account.") from exc
                return existing, True, existing.created_at
        raise HTTPException(500, "The complaint could not be saved. Please retry your submission.") from exc
    except Exception as exc:
        db.rollback()
        if not settings.vercel_deployment:
            for path in local_saved:
                path.unlink(missing_ok=True)
        raise HTTPException(500, "The complaint could not be saved. Please retry your submission.") from exc
    db.refresh(complaint)
    return complaint, False, now


@app.post("/api/complaints", response_model=ComplaintOut)
async def create_complaint(
    request: Request,
    response: Response,
    passenger_name: str | None = Form(default=None),
    passenger_contact: str | None = Form(default=None),
    train_number: str | None = Form(default=None),
    train_name: str | None = Form(default=None),
    coach_number: str | None = Form(default=None),
    seat_number: str | None = Form(default=None),
    journey_date: str | None = Form(default=None),
    journey_from: str | None = Form(default=None),
    journey_to: str | None = Form(default=None),
    description: str | None = Form(default=None),
    idempotency_key: str | None = Form(default=None),
    expected_passenger_email: str | None = Form(default=None),
    file: UploadFile | None = File(default=None),
    files: list[UploadFile] | None = File(default=None),
    db: Session = Depends(get_db),
):
    passenger = require_passenger(request, db)
    enforce_rate_limit(request, "complaint_submit", 20)

    header_key = (request.headers.get("idempotency-key") or "").strip()
    form_key = (idempotency_key or "").strip()
    if header_key and form_key and header_key != form_key:
        raise HTTPException(422, "Conflicting idempotency key values.")
    clean_key = header_key or form_key or None
    if clean_key is not None and not re.fullmatch(r"[A-Za-z0-9._:-]{8,80}", clean_key):
        raise HTTPException(422, "Idempotency key must be 8 to 80 URL-safe characters.")

    header_email = (request.headers.get("x-expected-passenger-email") or "").strip().lower()
    form_email = (expected_passenger_email or "").strip().lower()
    if header_email and form_email and header_email != form_email:
        raise HTTPException(422, "Conflicting expected passenger email values.")
    expected_email = header_email or form_email or None
    if expected_email and expected_email != passenger.email.strip().lower():
        raise HTTPException(
            409,
            "This queued complaint belongs to a different passenger account. Sign in with the original account to submit.",
        )

    if clean_key:
        existing = db.query(Complaint).filter(Complaint.idempotency_key == clean_key).first()
        if existing is not None:
            if existing.passenger_user_id != passenger.id:
                raise HTTPException(409, "This idempotency key belongs to a different passenger account.")
            response.headers["X-Idempotency-Replayed"] = "true"
            return _serialize_complaint_out(existing, db=db, include_staff_group_details=False)
    uploads = [item for item in (files or []) if item.filename]
    if file and file.filename:
        uploads.append(file)
    if len(uploads) > MAX_ATTACHMENTS:
        raise HTTPException(400, f"Choose no more than {MAX_ATTACHMENTS} attachments.")
    clean_description = (description or "").strip()
    if not clean_description and not uploads:
        raise HTTPException(422, "Enter a complaint description or attach at least one file.")
    try:
        parsed_journey_date = date.fromisoformat(journey_date.strip()) if journey_date and journey_date.strip() else None
    except ValueError as exc:
        raise HTTPException(422, "Journey date must use YYYY-MM-DD.") from exc
    if journey_date and parsed_journey_date and parsed_journey_date.isoformat() != journey_date.strip():
        raise HTTPException(422, "Journey date must use YYYY-MM-DD.")

    max_total_bytes = settings.max_upload_mb * 1024 * 1024
    total_bytes = 0
    validated_uploads: list[dict[str, Any]] = []
    for upload in uploads:
        remaining = max_total_bytes - total_bytes
        content = await upload.read(remaining + 1)
        if len(content) > remaining:
            raise HTTPException(413, f"Combined attachment size exceeds the {settings.max_upload_mb} MB upload limit.")
        media_type, content_type = validate_upload(upload.filename, content, max_total_bytes)
        filename = Path(upload.filename.replace("\\", "/")).name[:255]
        validated_uploads.append({
            "filename": filename,
            "media_type": media_type,
            "content_type": content_type,
            "content": content,
        })
        total_bytes += len(content)

    if settings.vercel_deployment and validated_uploads and not settings.blob_configured:
        raise HTTPException(503, "Persistent media storage is not configured for this deployment")

    saved_paths: list[Path] = []
    if validated_uploads:
        settings.upload_dir.mkdir(parents=True, exist_ok=True)
    for item in validated_uploads:
        safe_name = f"{uuid4().hex}{Path(item['filename']).suffix.lower()}"
        saved_paths.append(settings.upload_dir / safe_name)
    try:
        for path, item in zip(saved_paths, validated_uploads):
            path.write_bytes(item["content"])
        result = analyse_evidence(
            clean_description,
            list(zip(saved_paths, [item["media_type"] for item in validated_uploads])),
            max_video_frames=settings.max_video_frames,
            max_text_chars=settings.max_ai_text_chars,
            review_threshold=settings.ai_review_threshold,
        )
    except OSError as exc:
        for path in saved_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(500, "The attachment could not be stored. Please try again.") from exc
    except Exception:
        if not settings.vercel_deployment:
            for path in saved_paths:
                path.unlink(missing_ok=True)
        raise
    finally:
        if settings.vercel_deployment:
            for path in saved_paths:
                path.unlink(missing_ok=True)

    complaint_id = "RM-" + datetime.now(timezone.utc).strftime("%Y%m%d") + "-" + uuid4().hex[:16].upper()
    stored_paths: list[str] = [str(path) for path in saved_paths]
    if settings.vercel_deployment and validated_uploads:
        stored_paths = []
        try:
            from vercel import blob
            for path, item in zip(saved_paths, validated_uploads):
                blob_result = await blob.put_blob(
                    f"complaints/{complaint_id}/{uuid4().hex}{path.suffix}",
                    item["content"],
                    access="private",
                    content_type=item["content_type"],
                )
                stored_paths.append("vercel-blob:" + blob_result.pathname)
        except Exception as exc:
            await cleanup_private_blobs(stored_paths)
            raise HTTPException(502, f"Private media storage failed ({type(exc).__name__}). Complaint was not saved.") from exc

    try:
        complaint, replayed, now = _register_complaint_in_db(
            db,
            passenger,
            clean_description=clean_description,
            result=result,
            passenger_name=passenger_name,
            passenger_contact=passenger_contact,
            train_number=train_number,
            train_name=train_name,
            coach_number=coach_number,
            seat_number=seat_number,
            parsed_journey_date=parsed_journey_date,
            journey_from=journey_from,
            journey_to=journey_to,
            clean_key=clean_key,
            complaint_id=complaint_id,
            validated_uploads=validated_uploads,
            stored_paths=stored_paths,
            saved_paths=saved_paths,
        )
    except Exception:
        if settings.vercel_deployment:
            await cleanup_private_blobs(stored_paths)
        raise
    if replayed and settings.vercel_deployment:
        await cleanup_private_blobs(stored_paths)
    if replayed:
        response.headers["X-Idempotency-Replayed"] = "true"
        return _serialize_complaint_out(complaint, db=db, include_staff_group_details=False)
    return _serialize_complaint_out(complaint, db=db, now=now, include_staff_group_details=False)


def _get_authorized_complaint(complaint_id: str, request: Request, db: Session) -> Complaint:
    identity_type, identity = current_identity(request, db)
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if identity_type == "passenger":
        if complaint.passenger_user_id != identity.id:
            raise HTTPException(404, "Complaint not found")
    elif identity.role not in {"admin", "staff", "viewer"}:
        raise HTTPException(status_code=403, detail="Your staff role does not allow this action")
    elif identity.role == "staff" and complaint.assigned_to != identity.username:
        raise HTTPException(404, "Complaint not found")
    return complaint


def _serialize_complaint_attachments(complaint: Complaint) -> list[ComplaintAttachmentOut]:
    if complaint.attachments:
        return [ComplaintAttachmentOut.model_validate(item) for item in complaint.attachments]
    if not complaint.media_path:
        return []
    filename = complaint.media_filename or Path(complaint.media_path.replace("\\", "/")).name or "attachment"
    ext = Path(filename.replace("\\", "/")).suffix.lower()
    media_type, content_type = ALLOWED_EXTENSIONS.get(ext, (complaint.media_type or "text", "application/octet-stream"))
    size_bytes = 0
    if not complaint.media_path.startswith("vercel-blob:"):
        try:
            local_path = resolve_local_attachment_path(complaint.media_path, settings.upload_dir)
            if local_path.is_file():
                size_bytes = local_path.stat().st_size
        except (HTTPException, OSError):
            size_bytes = 0
    return [ComplaintAttachmentOut(id=0, filename=filename, media_type=media_type, content_type=content_type, size_bytes=size_bytes)]


def _resolution_history_for(db: Session, complaint_pk: int) -> list[ComplaintResolutionRecord]:
    return db.query(ComplaintResolutionRecord).filter(
        ComplaintResolutionRecord.complaint_pk == complaint_pk,
    ).order_by(ComplaintResolutionRecord.cycle.asc(), ComplaintResolutionRecord.id.asc()).all()


def _serialize_complaint_out(
    complaint: Complaint,
    *,
    db: Session | None = None,
    now: datetime | None = None,
    include_staff_group_details: bool = False,
    estimation_ctx: EstimationContext | None = None,
) -> ComplaintOut:
    out = ComplaintOut.model_validate(complaint)
    if not out.attachments and complaint.media_path:
        out.attachments = _serialize_complaint_attachments(complaint)
    if out.ai_predicted_category is None:
        out.ai_predicted_category = complaint.category
    if out.ai_predicted_subcategory is None:
        out.ai_predicted_subcategory = complaint.subcategory
    if out.ai_predicted_severity is None:
        out.ai_predicted_severity = complaint.severity
    if out.ai_predicted_department is None:
        out.ai_predicted_department = complaint.department
    sla_info = compute_sla_fields(complaint, now=now)
    for key, value in sla_info.items():
        setattr(out, key, value)
    if db is not None:
        out.resolution_history = [
            ComplaintResolutionOut.model_validate(item)
            for item in _resolution_history_for(db, complaint.id)
        ]
    if complaint.category in SENSITIVE_NO_PHOTO_CATEGORIES:
        out.resolution_evidence_optional_reason = (
            "Visual proof is optional and never required for sensitive categories "
            "(Medical Assistance, Security, Staff Behaviour)."
        )
    if db is not None and complaint.incident_group_id is not None:
        group_summary = build_incident_group_summary(
            db,
            complaint.incident_group_id,
            include_complaint_ids=include_staff_group_details,
        )
        out.incident_group = (
            IncidentGroupSummaryOut.model_validate(group_summary)
            if group_summary is not None
            else None
        )
    if db is not None and include_staff_group_details:
        out.pending_duplicate_count = db.query(ComplaintDuplicateSuggestion).filter(
            ComplaintDuplicateSuggestion.status == "pending",
            or_(
                ComplaintDuplicateSuggestion.complaint_pk == complaint.id,
                ComplaintDuplicateSuggestion.candidate_complaint_pk == complaint.id,
            ),
        ).count()
    out.resolution_estimate = ResolutionEstimateOut.model_validate(
        estimate_complaint_resolution(complaint, db=db, ctx=estimation_ctx, now=now)
    )
    return out


def _build_tracking_out(complaint: Complaint, db: Session, *, include_complaint_ids: bool = False) -> dict[str, Any]:
    history = db.query(ComplaintStatusHistory).filter(
        ComplaintStatusHistory.complaint_pk == complaint.id,
    ).order_by(ComplaintStatusHistory.created_at.asc(), ComplaintStatusHistory.id.asc()).all()
    return {
        "complaint_id": complaint.complaint_id,
        "category": complaint.category,
        "severity": complaint.severity,
        "department": complaint.department,
        "status": complaint.status,
        "assigned_to": complaint.assigned_to,
        "progress_percent": STATUS_PROGRESS.get(complaint.status, 0),
        "status_history": history,
        "attachments": _serialize_complaint_attachments(complaint),
        **compute_sla_fields(complaint),
        "incident_group": build_incident_group_summary(
            db,
            complaint.incident_group_id,
            include_complaint_ids=include_complaint_ids,
        ),
        "resolution_note": complaint.resolution_note,
        "resolved_by": complaint.resolved_by,
        "resolved_at": complaint.resolved_at,
        "resolution_cycle": complaint.resolution_cycle or 0,
        "passenger_confirmation_status": complaint.passenger_confirmation_status,
        "passenger_confirmed_at": complaint.passenger_confirmed_at,
        "passenger_rejection_reason": complaint.passenger_rejection_reason,
        "reopen_count": complaint.reopen_count or 0,
        "resolution_history": _resolution_history_for(db, complaint.id),
        "feedback": complaint.passenger_feedback,
        "feedback_sentiment": complaint.feedback_sentiment,
        "resolution_estimate": estimate_complaint_resolution(complaint, db=db),
        "created_at": complaint.created_at,
        "updated_at": complaint.updated_at,
    }


async def _save_staff_resolution_uploads(
    complaint: Complaint,
    files: list[UploadFile] | None,
) -> list[dict[str, Any]]:
    uploads = [item for item in (files or []) if item and item.filename]
    if not uploads:
        return []
    if len(uploads) > MAX_ATTACHMENTS:
        raise HTTPException(400, f"Choose no more than {MAX_ATTACHMENTS} resolution attachments.")
    if settings.vercel_deployment and not settings.blob_configured:
        raise HTTPException(503, "Persistent media storage is not configured for this deployment")

    max_total_bytes = settings.max_upload_mb * 1024 * 1024
    total_bytes = 0
    validated: list[dict[str, Any]] = []
    for upload in uploads:
        remaining = max_total_bytes - total_bytes
        content = await upload.read(remaining + 1)
        if len(content) > remaining:
            raise HTTPException(413, f"Combined attachment size exceeds the {settings.max_upload_mb} MB upload limit.")
        media_type, content_type = validate_upload(upload.filename, content, max_total_bytes)
        filename = Path(upload.filename.replace("\\", "/")).name[:255]
        validated.append({
            "filename": filename,
            "media_type": media_type,
            "content_type": content_type,
            "size_bytes": len(content),
            "content": content,
        })
        total_bytes += len(content)

    saved: list[dict[str, Any]] = []
    if settings.vercel_deployment:
        try:
            from vercel import blob
            for item in validated:
                ext = Path(item["filename"]).suffix.lower()
                blob_result = await blob.put_blob(
                    f"complaints/{complaint.complaint_id}/resolution/{uuid4().hex}{ext}",
                    item["content"],
                    access="private",
                    content_type=item["content_type"],
                )
                saved.append({
                    "filename": item["filename"],
                    "media_type": item["media_type"],
                    "content_type": item["content_type"],
                    "size_bytes": item["size_bytes"],
                    "storage_path": "vercel-blob:" + blob_result.pathname,
                })
        except Exception as exc:
            await cleanup_private_blobs([entry["storage_path"] for entry in saved])
            raise HTTPException(502, f"Private media storage failed ({type(exc).__name__}). Resolution was not saved.") from exc
        return saved

    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    written_paths: list[Path] = []
    try:
        for item in validated:
            ext = Path(item["filename"]).suffix.lower()
            target_path = settings.upload_dir / f"res-{uuid4().hex}{ext}"
            target_path.write_bytes(item["content"])
            written_paths.append(target_path)
            saved.append({
                "filename": item["filename"],
                "media_type": item["media_type"],
                "content_type": item["content_type"],
                "size_bytes": item["size_bytes"],
                "storage_path": str(target_path),
            })
    except OSError as exc:
        for path in written_paths:
            path.unlink(missing_ok=True)
        raise HTTPException(500, "Resolution attachment could not be stored. Please try again.") from exc
    return saved


def _apply_verified_resolution(
    db: Session,
    complaint: Complaint,
    actor_username: str,
    resolution_note: str,
    *,
    human_reviewed: bool = True,
    propagate_to_incident: bool = True,
    saved_attachments: list[dict[str, Any]] | None = None,
    now: datetime | None = None,
) -> Complaint:
    as_of = now or datetime.now(timezone.utc)
    previous_status = complaint.status
    next_cycle = (complaint.resolution_cycle or 0) + 1
    clean_note = resolution_note.strip()

    complaint.status = "Resolved"
    complaint.human_reviewed = human_reviewed
    complaint.resolution_note = clean_note
    complaint.resolved_by = actor_username
    complaint.resolved_at = as_of
    complaint.resolution_cycle = next_cycle
    complaint.passenger_confirmation_status = "pending"
    complaint.passenger_confirmed_at = None
    complaint.passenger_rejection_reason = None
    complaint.updated_at = as_of

    db.add(ComplaintResolutionRecord(
        complaint_pk=complaint.id,
        cycle=next_cycle,
        resolved_by=actor_username,
        resolution_note=clean_note,
        resolved_at=as_of,
        confirmation_status="pending",
    ))
    for item in saved_attachments or ():
        db.add(ComplaintAttachment(
            complaint_pk=complaint.id,
            filename=item["filename"],
            media_type=item["media_type"],
            content_type=item["content_type"],
            size_bytes=item["size_bytes"],
            storage_path=item["storage_path"],
            attachment_kind="resolution",
            uploaded_by=actor_username,
            resolution_cycle=next_cycle,
        ))
    db.add(ComplaintStatusHistory(
        complaint_pk=complaint.id,
        from_status=previous_status,
        to_status="Resolved",
        actor_username=actor_username,
        note=clean_note[:240],
        created_at=as_of,
    ))
    db.add(AuditLog(
        actor=actor_username,
        action="complaint_resolved",
        complaint_id=complaint.complaint_id,
        details=json.dumps({
            "from_status": previous_status,
            "resolution_cycle": next_cycle,
            "evidence_count": len(saved_attachments or ()),
            "note": clean_note[:240],
        }),
        created_at=as_of,
    ))
    add_notification(
        db,
        complaint,
        "resolved",
        "Complaint resolved",
        f"Complaint {complaint.complaint_id} was marked Resolved: {clean_note[:160]}. Please accept or reject the resolution.",
        passenger=True,
    )
    sync_incident_group_on_status_change(
        db,
        complaint,
        previous_status,
        "Resolved",
        actor_username,
        propagate=propagate_to_incident,
        now=as_of,
        resolution_note=clean_note,
        shared_resolution_attachments=saved_attachments,
    )
    return complaint


def _redact_pii(text: str | None) -> str:
    value = re.sub(r"\s+", " ", (text or "")).strip()
    if not value:
        return ""
    value = re.sub(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[REDACTED_EMAIL]", value)
    value = re.sub(r"\b(?:\+?\d[\d\s-]{8,13}\d)\b", "[REDACTED_NUMBER]", value)
    return value


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value


@app.get("/api/complaints")
def list_complaints(
    request: Request,
    status: str | None = None,
    severity: str | None = None,
    category: str | None = None,
    department: str | None = None,
    q: str | None = Query(default=None, max_length=120),
    from_date: date | None = None,
    to_date: date | None = None,
    unassigned: bool = False,
    review_queue: str | None = Query(default=None),
    sla_overdue: bool = False,
    reopened: bool = False,
    grouping: str | None = Query(default=None),
    paginated: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
):
    identity_type, identity = current_identity(request, db)
    query = db.query(Complaint)
    if identity_type == "passenger":
        query = query.filter(Complaint.passenger_user_id == identity.id)
    elif identity.role not in {"admin", "staff", "viewer"}:
        raise HTTPException(status_code=403, detail="Your staff role does not allow this action")
    elif identity.role == "staff":
        query = query.filter(Complaint.assigned_to == identity.username)
    if status:
        query = query.filter(Complaint.status == status)
    if severity:
        query = query.filter(Complaint.severity == severity)
    if category:
        query = query.filter(Complaint.category == category)
    if department:
        query = query.filter(Complaint.department == department)
    if from_date:
        query = query.filter(Complaint.created_at >= datetime.combine(from_date, datetime.min.time()))
    if to_date:
        query = query.filter(Complaint.created_at < datetime.combine(to_date + timedelta(days=1), datetime.min.time()))
    if q and q.strip():
        escaped = q.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        query = query.filter(or_(
            Complaint.complaint_id.ilike(pattern, escape="\\"),
            Complaint.description.ilike(pattern, escape="\\"),
            Complaint.category.ilike(pattern, escape="\\"),
            Complaint.subcategory.ilike(pattern, escape="\\"),
            Complaint.train_number.ilike(pattern, escape="\\"),
            Complaint.train_name.ilike(pattern, escape="\\"),
            Complaint.coach_number.ilike(pattern, escape="\\"),
        ))
    if unassigned:
        if identity_type != "staff" or identity.role != "admin":
            raise HTTPException(403, detail="Only administrators can view the unassigned queue")
        query = query.filter(Complaint.assigned_to.is_(None))
    if review_queue:
        if identity_type != "staff" or identity.role != "admin":
            raise HTTPException(403, detail="Only administrators can access the AI review queue")
        low_conf_filter = Complaint.human_reviewed.is_(False) & (
            Complaint.manual_review_required.is_(True) | (Complaint.ai_confidence < settings.ai_review_threshold)
        )
        if review_queue == "low_confidence":
            query = query.filter(low_conf_filter)
        elif review_queue == "corrected":
            query = query.filter(Complaint.ai_corrected.is_(True))
        elif review_queue == "all":
            query = query.filter(or_(low_conf_filter, Complaint.ai_corrected.is_(True)))
        else:
            raise HTTPException(422, detail="review_queue must be one of: all, low_confidence, corrected")
    now_utc = datetime.now(timezone.utc)
    dialect_name = db.bind.dialect.name if db.bind is not None else engine.dialect.name
    now_db = now_utc.replace(tzinfo=None) if dialect_name == "sqlite" else now_utc
    is_active_expr = case((Complaint.status.notin_(("Resolved", "Closed")), 1), else_=0)
    is_sla_overdue_expr = case(
        ((Complaint.status.notin_(("Resolved", "Closed"))) & Complaint.sla_deadline.isnot(None) & (Complaint.sla_deadline <= now_db), 1),
        else_=0,
    )
    deadline_null_last = case((Complaint.sla_deadline.is_(None), 1), else_=0)
    if sla_overdue:
        query = query.filter(
            Complaint.status.notin_(("Resolved", "Closed")),
            Complaint.sla_deadline.isnot(None),
            Complaint.sla_deadline <= now_db,
        )
    if reopened:
        query = query.filter(Complaint.reopen_count > 0)
    if grouping:
        if grouping == "grouped":
            query = query.filter(Complaint.incident_group_id.isnot(None))
        elif grouping == "pending_suggestions":
            if identity_type != "staff":
                raise HTTPException(403, detail="Staff access required to filter duplicate suggestions")
            pending_rows = db.query(
                ComplaintDuplicateSuggestion.complaint_pk,
                ComplaintDuplicateSuggestion.candidate_complaint_pk,
            ).filter(ComplaintDuplicateSuggestion.status == "pending").all()
            pending_ids = {pk for pair in pending_rows for pk in pair}
            query = query.filter(Complaint.id.in_(pending_ids)) if pending_ids else query.filter(Complaint.id == -1)
        else:
            raise HTTPException(422, detail="grouping must be one of: grouped, pending_suggestions")
    query = query.order_by(
        is_active_expr.desc(),
        is_sla_overdue_expr.desc(),
        Complaint.priority_score.desc(),
        deadline_null_last.asc(),
        Complaint.sla_deadline.asc(),
        Complaint.created_at.desc(),
    )
    include_staff_details = identity_type == "staff"
    estimation_ctx = get_estimation_context(db, now=now_utc)
    if paginated:
        total = query.order_by(None).count()
        items = query.offset((page - 1) * page_size).limit(page_size).all()
        return {"items": [_serialize_complaint_out(item, db=db, now=now_utc, include_staff_group_details=include_staff_details, estimation_ctx=estimation_ctx) for item in items], "page": page, "page_size": page_size, "total": total, "pages": max(1, (total + page_size - 1) // page_size)}
    items = query.offset((page - 1) * limit).limit(limit).all()
    return [_serialize_complaint_out(item, db=db, now=now_utc, include_staff_group_details=include_staff_details, estimation_ctx=estimation_ctx) for item in items]


@app.get("/api/complaints/{complaint_id}", response_model=ComplaintTrackingOut)
def get_complaint(complaint_id: str, request: Request, db: Session = Depends(get_db)):
    identity_type, _ = current_identity(request, db)
    complaint = _get_authorized_complaint(complaint_id, request, db)
    return _build_tracking_out(complaint, db, include_complaint_ids=(identity_type == "staff"))


@app.api_route("/api/complaints/{complaint_id}/attachments/{attachment_id}", methods=["GET", "HEAD"])
async def get_complaint_attachment(
    complaint_id: str,
    attachment_id: int,
    request: Request,
    download: bool = False,
    db: Session = Depends(get_db),
):
    complaint = _get_authorized_complaint(complaint_id, request, db)
    enforce_rate_limit(request, "attachment_read", 120)

    if attachment_id == 0 and not complaint.attachments and complaint.media_path:
        storage_path = complaint.media_path
        filename = complaint.media_filename or Path(storage_path.replace("\\", "/")).name or "attachment"
    else:
        attachment = db.query(ComplaintAttachment).filter(
            ComplaintAttachment.id == attachment_id,
            ComplaintAttachment.complaint_pk == complaint.id,
        ).first()
        if attachment is None:
            raise HTTPException(404, "Attachment not found.")
        storage_path = attachment.storage_path
        filename = attachment.filename

    range_header = request.headers.get("range")
    disposition = build_content_disposition(filename, download)

    if storage_path.startswith("vercel-blob:"):
        pathname = validate_blob_pathname(storage_path, complaint.complaint_id)
        content = await fetch_private_blob(
            pathname,
            settings.blob_store_id,
            blob_token=settings.blob_read_write_token,
        )
        _, content_type = validate_stored_bytes(filename, content)
        total_size = len(content)
        byte_range = parse_range_header(range_header, total_size)
        if byte_range is not None:
            start, end = byte_range
            body = content[start:end + 1]
            status_code = 206
            headers = {
                "Accept-Ranges": "bytes",
                "Content-Disposition": disposition,
                "Content-Length": str(len(body)),
                "Content-Range": f"bytes {start}-{end}/{total_size}",
                "Vary": "Cookie",
            }
        else:
            body = content
            status_code = 200
            headers = {
                "Accept-Ranges": "bytes",
                "Content-Disposition": disposition,
                "Content-Length": str(total_size),
                "Vary": "Cookie",
            }
        if request.method == "HEAD":
            return Response(status_code=status_code, media_type=content_type, headers=headers)
        return Response(content=body, status_code=status_code, media_type=content_type, headers=headers)

    local_path = resolve_local_attachment_path(storage_path, settings.upload_dir)
    _, content_type, total_size = validate_stored_local_file(filename, local_path)
    byte_range = parse_range_header(range_header, total_size)
    if byte_range is not None:
        start, end = byte_range
        length = end - start + 1
        status_code = 206
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": disposition,
            "Content-Length": str(length),
            "Content-Range": f"bytes {start}-{end}/{total_size}",
            "Vary": "Cookie",
        }
    else:
        start = 0
        length = total_size
        status_code = 200
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": disposition,
            "Content-Length": str(total_size),
            "Vary": "Cookie",
        }
    if request.method == "HEAD":
        return Response(status_code=status_code, media_type=content_type, headers=headers)
    return StreamingResponse(iter_file_range(local_path, start, length), status_code=status_code, media_type=content_type, headers=headers)


def _validate_resolution_transition(complaint: Complaint, actor: StaffUser, resolution_note: str | None) -> str:
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(403, "Staff can update only complaints assigned to their account")
    if complaint.status == "Resolved":
        raise HTTPException(409, "Complaint is already resolved and awaiting passenger confirmation.")
    if "Resolved" not in STATUS_TRANSITIONS.get(complaint.status, set()):
        allowed = ", ".join(sorted(STATUS_TRANSITIONS.get(complaint.status, set()))) or "no further transitions"
        raise HTTPException(409, f"Cannot resolve complaint from {complaint.status}. Allowed next statuses: {allowed}.")
    clean_note = (resolution_note or "").strip()
    if len(clean_note) < 5:
        raise HTTPException(422, "Provide a meaningful resolution note (at least 5 characters) before resolving.")
    return clean_note


@app.post("/api/complaints/{complaint_id}/resolve", response_model=ComplaintOut)
async def resolve_complaint(
    complaint_id: str,
    request: Request,
    resolution_note: str = Form(default=""),
    propagate_to_incident: bool = Form(default=True),
    files: list[UploadFile] | None = File(default=None),
    db: Session = Depends(get_db),
):
    actor = require_roles(request, db, "admin", "staff")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if not complaint:
        raise HTTPException(404, "Complaint not found")
    clean_note = _validate_resolution_transition(complaint, actor, resolution_note)
    saved_attachments = await _save_staff_resolution_uploads(complaint, files)
    try:
        _apply_verified_resolution(
            db,
            complaint,
            actor.username,
            clean_note,
            human_reviewed=True,
            propagate_to_incident=propagate_to_incident,
            saved_attachments=saved_attachments,
        )
        db.commit()
    except Exception:
        db.rollback()
        if settings.vercel_deployment:
            await cleanup_private_blobs([entry["storage_path"] for entry in saved_attachments])
        else:
            for entry in saved_attachments:
                Path(entry["storage_path"]).unlink(missing_ok=True)
        raise
    invalidate_estimation_cache()
    db.refresh(complaint)
    return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)


@app.patch("/api/complaints/{complaint_id}/status", response_model=ComplaintOut)
def update_status(complaint_id: str, payload: StatusUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff")
    if payload.status not in STATUS_TRANSITIONS:
        raise HTTPException(400, f"Status must be one of: {', '.join(sorted(STATUS_TRANSITIONS))}")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if not complaint:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(403, "Staff can update only complaints assigned to their account")
    previous_status = complaint.status
    if payload.status == "Resolved":
        clean_note = _validate_resolution_transition(complaint, actor, payload.resolution_note)
        _apply_verified_resolution(
            db,
            complaint,
            actor.username,
            clean_note,
            human_reviewed=payload.human_reviewed,
            propagate_to_incident=payload.propagate_to_incident,
        )
        db.commit()
        invalidate_estimation_cache()
        db.refresh(complaint)
        return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)
    if previous_status == "Resolved" and payload.status == "Closed" and complaint.passenger_confirmation_status == "pending":
        raise HTTPException(409, "Passenger confirmation is required before closing this complaint.")
    if payload.status == "Assigned" and payload.status != previous_status and complaint.assigned_to is None:
        raise HTTPException(409, "Assign an eligible staff member before marking this complaint as Assigned.")
    if payload.status != previous_status and payload.status not in STATUS_TRANSITIONS.get(previous_status, set()):
        allowed = ", ".join(sorted(STATUS_TRANSITIONS.get(previous_status, set()))) or "no further transitions"
        raise HTTPException(409, f"Cannot change status from {previous_status} to {payload.status}. Allowed next statuses: {allowed}.")
    complaint.status = payload.status
    complaint.human_reviewed = payload.human_reviewed
    complaint.updated_at = datetime.now(timezone.utc)
    db.add(AuditLog(actor=actor.username, action="complaint_status_updated", complaint_id=complaint_id, details=json.dumps({"status": payload.status, "human_reviewed": payload.human_reviewed})))
    if payload.status != previous_status:
        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id, from_status=previous_status, to_status=payload.status,
            actor_username=actor.username,
        ))
        add_notification(db, complaint, "updated", "Complaint status updated", f"Complaint {complaint.complaint_id} status: {payload.status}.", passenger=True)
        if payload.status == "Escalated":
            notify_staff_of_escalation(db, complaint)
        sync_incident_group_on_status_change(
            db,
            complaint,
            previous_status,
            payload.status,
            actor.username,
            propagate=payload.propagate_to_incident,
        )
    db.commit()
    invalidate_estimation_cache()
    db.refresh(complaint)
    return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)


def _process_passenger_resolution_response(
    db: Session,
    complaint: Complaint,
    passenger_email: str,
    *,
    accepted: bool,
    reason: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    if complaint.status != "Resolved":
        raise HTTPException(409, "Only resolved complaints awaiting confirmation can be confirmed or reopened.")
    if complaint.passenger_confirmation_status in ("accepted", "rejected"):
        raise HTTPException(409, "This resolution has already been responded to by the passenger.")

    as_of = now or datetime.now(timezone.utc)
    latest_record = db.query(ComplaintResolutionRecord).filter(
        ComplaintResolutionRecord.complaint_pk == complaint.id,
        ComplaintResolutionRecord.cycle == (complaint.resolution_cycle or 0),
    ).order_by(ComplaintResolutionRecord.id.desc()).first()
    if latest_record is None:
        latest_record = db.query(ComplaintResolutionRecord).filter(
            ComplaintResolutionRecord.complaint_pk == complaint.id,
        ).order_by(ComplaintResolutionRecord.cycle.desc(), ComplaintResolutionRecord.id.desc()).first()

    if accepted:
        complaint.status = "Closed"
        complaint.passenger_confirmation_status = "accepted"
        complaint.passenger_confirmed_at = as_of
        complaint.passenger_rejection_reason = None
        complaint.updated_at = as_of
        if latest_record is not None:
            latest_record.confirmation_status = "accepted"
            latest_record.confirmed_by = passenger_email
            latest_record.confirmed_at = as_of
        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id,
            from_status="Resolved",
            to_status="Closed",
            actor_username=passenger_email,
            note="Resolution accepted by passenger.",
            created_at=as_of,
        ))
        sync_incident_group_on_status_change(
            db,
            complaint,
            "Resolved",
            "Closed",
            passenger_email,
            propagate=False,
            now=as_of,
        )
        db.add(AuditLog(
            actor=passenger_email,
            action="complaint_resolution_accepted",
            complaint_id=complaint.complaint_id,
            details=json.dumps({"resolution_cycle": complaint.resolution_cycle or 0}),
            created_at=as_of,
        ))
        db.commit()
        invalidate_estimation_cache()
        db.refresh(complaint)
        return _build_tracking_out(complaint, db, include_complaint_ids=False)

    clean_reason = (reason or "").strip()
    if len(clean_reason) < 5:
        raise HTTPException(422, "Provide a short reason (at least 5 characters) when rejecting a resolution.")

    complaint.status = "In Progress"
    complaint.reopen_count = (complaint.reopen_count or 0) + 1
    complaint.manual_review_required = True
    complaint.passenger_confirmation_status = "rejected"
    complaint.passenger_confirmed_at = as_of
    complaint.passenger_rejection_reason = clean_reason
    complaint.updated_at = as_of

    policy = get_sla_policy(db)
    complaint.sla_deadline = calculate_sla_deadline(as_of, complaint.severity, policy)
    complaint.sla_escalated_at = None
    complaint.sla_escalation_reason = None

    if latest_record is not None:
        latest_record.confirmation_status = "rejected"
        latest_record.confirmed_by = passenger_email
        latest_record.confirmed_at = as_of
        latest_record.rejection_reason = clean_reason

    db.add(ComplaintStatusHistory(
        complaint_pk=complaint.id,
        from_status="Resolved",
        to_status="In Progress",
        actor_username=passenger_email,
        note=f"Reopened by passenger: {clean_reason}"[:240],
        created_at=as_of,
    ))
    sync_incident_group_on_status_change(
        db,
        complaint,
        "Resolved",
        "In Progress",
        passenger_email,
        propagate=False,
        now=as_of,
    )
    notify_targets = {row[0] for row in db.query(StaffUser.username).filter(StaffUser.enabled.is_(True), StaffUser.role == "admin").all()}
    if complaint.assigned_to:
        notify_targets.add(complaint.assigned_to)
    for username in sorted(notify_targets):
        add_notification(
            db,
            complaint,
            "reopened",
            "Complaint reopened by passenger",
            f"Complaint {complaint.complaint_id} was rejected and reopened by passenger: {clean_reason[:120]}",
            staff_username=username,
        )
    db.add(AuditLog(
        actor=passenger_email,
        action="complaint_reopened_by_passenger",
        complaint_id=complaint.complaint_id,
        details=json.dumps({
            "reason": clean_reason,
            "resolution_cycle": complaint.resolution_cycle or 0,
            "reopen_count": complaint.reopen_count,
            "sla_deadline": complaint.sla_deadline.isoformat(),
        }),
        created_at=as_of,
    ))
    db.commit()
    invalidate_estimation_cache()
    db.refresh(complaint)
    return _build_tracking_out(complaint, db, include_complaint_ids=False)


@app.post("/api/complaints/{complaint_id}/confirm-resolution", response_model=ComplaintTrackingOut)
def confirm_complaint_resolution(
    complaint_id: str,
    payload: ResolutionConfirmationIn,
    request: Request,
    db: Session = Depends(get_db),
):
    passenger = require_passenger(request, db)
    complaint = db.query(Complaint).filter(
        Complaint.complaint_id == complaint_id,
        Complaint.passenger_user_id == passenger.id,
    ).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    return _process_passenger_resolution_response(
        db,
        complaint,
        passenger.email,
        accepted=payload.accepted,
        reason=payload.reason,
    )


@app.post("/api/complaints/{complaint_id}/reopen", response_model=ComplaintTrackingOut)
def reopen_complaint(complaint_id: str, payload: PassengerReopenIn, request: Request, db: Session = Depends(get_db)):
    passenger = require_passenger(request, db)
    complaint = db.query(Complaint).filter(
        Complaint.complaint_id == complaint_id,
        Complaint.passenger_user_id == passenger.id,
    ).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    return _process_passenger_resolution_response(
        db,
        complaint,
        passenger.email,
        accepted=False,
        reason=payload.reason,
    )


@app.get("/api/complaints/{complaint_id}/duplicates")
def get_complaint_duplicates(complaint_id: str, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(404, "Complaint not found")
    return {
        "complaint_id": complaint.complaint_id,
        "incident_group": build_incident_group_summary(db, complaint.incident_group_id, include_complaint_ids=True),
        "suggestions": list_suggestions_for_complaint(db, complaint),
    }


@app.post("/api/complaints/{complaint_id}/duplicates/{suggestion_id}/confirm", response_model=ComplaintOut)
def confirm_complaint_duplicate(complaint_id: str, suggestion_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(403, "Staff can confirm grouping only on complaints assigned to their account")
    confirm_duplicate_suggestion(db, complaint, suggestion_id, actor.username)
    db.refresh(complaint)
    return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)


@app.post("/api/complaints/{complaint_id}/duplicates/{suggestion_id}/reject")
def reject_complaint_duplicate(complaint_id: str, suggestion_id: int, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(403, "Staff can reject grouping only on complaints assigned to their account")
    suggestion = reject_duplicate_suggestion(db, complaint, suggestion_id, actor.username)
    return {"id": suggestion.id, "status": suggestion.status}


@app.patch("/api/complaints/{complaint_id}/assignment", response_model=ComplaintOut)
def update_assignment(complaint_id: str, payload: AssignmentUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if complaint.status == "Closed":
        raise HTTPException(409, "Closed complaints cannot be reassigned.")
    if payload.department not in ROUTING_CONTACTS:
        raise HTTPException(422, "Selected department is not a recognized routing department.")
    target = None
    if payload.assigned_to is not None:
        target = db.query(StaffUser).filter(
            StaffUser.username == payload.assigned_to,
            StaffUser.role == "staff",
            StaffUser.enabled.is_(True),
            StaffUser.available.is_(True),
            StaffUser.department == payload.department,
        ).first()
        if target is None:
            raise HTTPException(422, "Assignee must be enabled, available staff in the selected department")
    previous_user, previous_department = complaint.assigned_to, complaint.department
    previous_status = complaint.status
    complaint.assigned_to, complaint.department = payload.assigned_to, payload.department
    complaint.updated_at = datetime.now(timezone.utc)
    if payload.assigned_to is not None and previous_status == "Submitted":
        complaint.status = "Assigned"
        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id,
            from_status="Submitted",
            to_status="Assigned",
            actor_username=actor.username,
            note=f"Assigned to {payload.assigned_to}",
        ))
    elif payload.assigned_to is None and previous_status == "Assigned":
        complaint.status = "Submitted"
        db.add(ComplaintStatusHistory(
            complaint_pk=complaint.id,
            from_status="Assigned",
            to_status="Submitted",
            actor_username=actor.username,
            note="Unassigned by administrator",
        ))
    action = "reassigned" if previous_user and payload.assigned_to != previous_user else "assigned"
    db.add(ComplaintAssignmentHistory(
        complaint_pk=complaint.id, from_username=previous_user, to_username=payload.assigned_to,
        department=payload.department, actor_username=actor.username, action=action,
    ))
    db.add(AuditLog(actor=actor.username, action="complaint_" + action, complaint_id=complaint_id,
                    details=json.dumps({"from": previous_user, "to": payload.assigned_to, "from_department": previous_department, "department": payload.department})))
    if payload.assigned_to != previous_user and payload.assigned_to is not None:
        message = f"Complaint {complaint.complaint_id} was assigned to {payload.assigned_to}."
        add_notification(db, complaint, "assigned", "Complaint assigned", message, passenger=True, staff_username=payload.assigned_to)
    db.commit()
    invalidate_estimation_cache()
    db.refresh(complaint)
    return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)


@app.get("/api/complaints/{complaint_id}/assignment-history")
def assignment_history(complaint_id: str, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(404, "Complaint not found")
    return db.query(ComplaintAssignmentHistory).filter(ComplaintAssignmentHistory.complaint_pk == complaint.id).order_by(ComplaintAssignmentHistory.created_at.asc()).all()


@app.patch("/api/complaints/{complaint_id}/correction", response_model=ComplaintOut)
def correct_ai_prediction(complaint_id: str, payload: AICorrectionIn, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(403, "Staff can correct only complaints assigned to their account")
    if complaint.status == "Closed":
        raise HTTPException(409, "Closed complaints cannot be modified.")

    category = payload.category.strip()
    subcategory = payload.subcategory.strip()
    severity = payload.severity.strip()
    department = payload.department.strip()
    reason = payload.reason.strip()
    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(422, f"Category must be one of: {', '.join(sorted(ALLOWED_CATEGORIES))}")
    if len(subcategory) < 2 or len(subcategory) > 100:
        raise HTTPException(422, "Subcategory must be between 2 and 100 characters.")
    if severity not in SEVERITY_PRIORITY:
        raise HTTPException(422, "Severity must be one of: Critical, High, Medium, Low.")
    if department not in ROUTING_CONTACTS:
        raise HTTPException(422, "Selected department is not a recognized routing department.")
    if len(reason) < 5 or len(reason) > 500:
        raise HTTPException(422, "Correction reason must be between 5 and 500 characters.")

    if complaint.ai_predicted_category is None:
        complaint.ai_predicted_category = complaint.category
        complaint.ai_predicted_subcategory = complaint.subcategory
        complaint.ai_predicted_severity = complaint.severity
        complaint.ai_predicted_department = complaint.department

    was_critical = (complaint.severity == "Critical") or (complaint.ai_predicted_severity == "Critical")
    if was_critical and severity != "Critical":
        if actor.role != "admin":
            raise HTTPException(403, "Only administrators can downgrade a Critical complaint after safety verification.")
        if not payload.confirm_critical_downgrade:
            raise HTTPException(409, "Critical complaints cannot be downgraded without explicit safety verification confirmation (confirm_critical_downgrade=true).")

    prev_cat = complaint.category
    prev_sub = complaint.subcategory
    prev_sev = complaint.severity
    prev_dept = complaint.department
    prev_assignee = complaint.assigned_to

    complaint.category = category
    complaint.subcategory = subcategory
    complaint.severity = severity
    complaint.priority_score = SEVERITY_PRIORITY[severity]
    complaint.department = department
    now = datetime.now(timezone.utc)
    if severity != prev_sev and complaint.status not in ("Resolved", "Closed"):
        complaint.sla_deadline = calculate_sla_deadline(complaint.created_at or now, severity, get_sla_policy(db))

    if department != prev_dept and complaint.status not in ("Resolved", "Closed"):
        still_eligible = False
        if prev_assignee:
            still_eligible = db.query(StaffUser).filter(
                StaffUser.username == prev_assignee,
                StaffUser.role == "staff",
                StaffUser.enabled.is_(True),
                StaffUser.available.is_(True),
                StaffUser.department == department,
            ).first() is not None
        if not still_eligible:
            new_staff = choose_staff(db, department)
            new_assignee = new_staff.username if new_staff else None
            if new_assignee != prev_assignee:
                complaint.assigned_to = new_assignee
                db.add(ComplaintAssignmentHistory(
                    complaint_pk=complaint.id,
                    from_username=prev_assignee,
                    to_username=new_assignee,
                    department=department,
                    actor_username=actor.username,
                    action="reassigned" if prev_assignee else "assigned",
                ))
                if new_assignee is not None:
                    add_notification(
                        db,
                        complaint,
                        "assigned",
                        "Complaint reassigned",
                        f"Complaint {complaint.complaint_id} was routed to {department} and assigned to {new_assignee}.",
                        passenger=True,
                        staff_username=new_assignee,
                    )

    now = complaint.updated_at or datetime.now(timezone.utc)
    complaint.human_reviewed = True
    complaint.manual_review_required = False
    complaint.ai_corrected = (
        category,
        subcategory,
        severity,
        department,
    ) != (
        complaint.ai_predicted_category,
        complaint.ai_predicted_subcategory,
        complaint.ai_predicted_severity,
        complaint.ai_predicted_department,
    )
    complaint.corrected_by = actor.username
    complaint.corrected_at = now
    complaint.correction_reason = reason
    complaint.updated_at = now

    db.add(ComplaintAICorrection(
        complaint_pk=complaint.id,
        original_category=complaint.ai_predicted_category,
        original_subcategory=complaint.ai_predicted_subcategory,
        original_severity=complaint.ai_predicted_severity,
        original_department=complaint.ai_predicted_department,
        previous_category=prev_cat,
        previous_subcategory=prev_sub,
        previous_severity=prev_sev,
        previous_department=prev_dept,
        corrected_category=category,
        corrected_subcategory=subcategory,
        corrected_severity=severity,
        corrected_department=department,
        reason=reason,
        reviewer_username=actor.username,
        reviewer_role=actor.role,
        created_at=now,
    ))
    db.add(AuditLog(
        actor=actor.username,
        action="complaint_ai_corrected",
        complaint_id=complaint.complaint_id,
        details=json.dumps({
            "from": {"category": prev_cat, "subcategory": prev_sub, "severity": prev_sev, "department": prev_dept},
            "to": {"category": category, "subcategory": subcategory, "severity": severity, "department": department},
            "reason": reason,
            "assigned_to": complaint.assigned_to,
            "critical_downgrade_confirmed": bool(was_critical and severity != "Critical"),
        }),
    ))
    db.commit()
    invalidate_estimation_cache()
    db.refresh(complaint)
    return _serialize_complaint_out(complaint, db=db, include_staff_group_details=True)


@app.get("/api/complaints/{complaint_id}/corrections", response_model=list[ComplaintAICorrectionOut])
def correction_history(complaint_id: str, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id).first()
    if complaint is None:
        raise HTTPException(404, "Complaint not found")
    if actor.role == "staff" and complaint.assigned_to != actor.username:
        raise HTTPException(404, "Complaint not found")
    return db.query(ComplaintAICorrection).filter(
        ComplaintAICorrection.complaint_pk == complaint.id
    ).order_by(ComplaintAICorrection.created_at.asc(), ComplaintAICorrection.id.asc()).all()


@app.get("/api/admin/reviewed-export")
def export_reviewed_data(
    request: Request,
    format: str = Query(default="json"),
    db: Session = Depends(get_db),
):
    actor = require_roles(request, db, "admin")
    fmt = format.strip().lower()
    if fmt not in {"json", "csv"}:
        raise HTTPException(422, "format must be json or csv")

    complaints = db.query(Complaint).filter(
        or_(Complaint.human_reviewed.is_(True), Complaint.ai_corrected.is_(True))
    ).order_by(Complaint.id.asc()).all()

    rows = []
    for item in complaints:
        rows.append({
            "complaint_id": item.complaint_id,
            "media_type": item.media_type,
            "complaint_text_redacted": _redact_pii(item.description),
            "ai_predicted_category": item.ai_predicted_category or item.category,
            "ai_predicted_subcategory": item.ai_predicted_subcategory or item.subcategory,
            "ai_predicted_severity": item.ai_predicted_severity or item.severity,
            "ai_predicted_department": item.ai_predicted_department or item.department,
            "ai_confidence": item.ai_confidence,
            "ai_method": item.ai_method,
            "reviewed_category": item.category,
            "reviewed_subcategory": item.subcategory,
            "reviewed_severity": item.severity,
            "reviewed_department": item.department,
            "ai_corrected": bool(item.ai_corrected),
            "correction_reason": item.correction_reason or "",
            "reviewed_by": item.corrected_by or "",
            "reviewed_at": item.corrected_at.isoformat() if item.corrected_at else "",
            "status": item.status,
        })

    db.add(AuditLog(
        actor=actor.username,
        action="reviewed_data_exported",
        details=json.dumps({"format": fmt, "count": len(rows)}),
    ))
    db.commit()

    if fmt == "csv":
        fieldnames = [
            "complaint_id", "media_type", "complaint_text_redacted",
            "ai_predicted_category", "ai_predicted_subcategory", "ai_predicted_severity", "ai_predicted_department",
            "ai_confidence", "ai_method",
            "reviewed_category", "reviewed_subcategory", "reviewed_severity", "reviewed_department",
            "ai_corrected", "correction_reason", "reviewed_by", "reviewed_at", "status",
        ]
        buffer = io.StringIO()
        writer = csv.DictWriter(buffer, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: _csv_safe(v) for k, v in row.items()})
        return Response(
            content=buffer.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="rail_madad_reviewed_data.csv"'},
        )

    return JSONResponse(
        content={
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "count": len(rows),
            "pii_excluded": True,
            "media_excluded": True,
            "items": rows,
        },
        headers={"Content-Disposition": 'attachment; filename="rail_madad_reviewed_data.json"'},
    )


@app.get("/api/notifications", response_model=list[InAppNotificationOut])
def list_notifications(request: Request, unread_only: bool = False, limit: int = 50, db: Session = Depends(get_db)):
    identity_type, identity = current_identity(request, db)
    query = db.query(InAppNotification)
    if identity_type == "passenger":
        query = query.filter(InAppNotification.recipient_type == "passenger", InAppNotification.passenger_user_id == identity.id)
    else:
        query = query.filter(InAppNotification.recipient_type == "staff", InAppNotification.staff_username == identity.username)
    if unread_only:
        query = query.filter(InAppNotification.is_read.is_(False))
    return query.order_by(InAppNotification.created_at.desc(), InAppNotification.id.desc()).limit(min(max(limit, 1), 100)).all()


@app.patch("/api/notifications/{notification_id}/read", response_model=InAppNotificationOut)
def mark_notification_read(notification_id: int, request: Request, db: Session = Depends(get_db)):
    identity_type, identity = current_identity(request, db)
    query = db.query(InAppNotification).filter(InAppNotification.id == notification_id)
    if identity_type == "passenger":
        query = query.filter(InAppNotification.recipient_type == "passenger", InAppNotification.passenger_user_id == identity.id)
    else:
        query = query.filter(InAppNotification.recipient_type == "staff", InAppNotification.staff_username == identity.username)
    notification = query.first()
    if notification is None:
        raise HTTPException(404, "Notification not found")
    notification.is_read = True
    db.commit()
    db.refresh(notification)
    return notification


@app.post("/api/complaints/{complaint_id}/feedback")
def submit_feedback(complaint_id: str, payload: FeedbackIn, request: Request, db: Session = Depends(get_db)):
    passenger = require_passenger(request, db)
    enforce_rate_limit(request, "feedback", 30)
    complaint = db.query(Complaint).filter(Complaint.complaint_id == complaint_id, Complaint.passenger_user_id == passenger.id).first()
    if not complaint:
        raise HTTPException(404, "Complaint not found")
    if complaint.status != "Closed":
        raise HTTPException(409, "Accept and close the resolved complaint before submitting feedback.")
    complaint.passenger_feedback = payload.feedback
    complaint.feedback_sentiment = sentiment_of(payload.feedback)
    complaint.updated_at = datetime.now(timezone.utc)
    db.commit()
    return {
        "complaint_id": complaint_id,
        "sentiment": complaint.feedback_sentiment,
        "feedback": complaint.passenger_feedback,
        "message": "Feedback saved",
    }


@app.get("/api/analytics")
def analytics(request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    return dashboard_metrics(db, staff_username=actor.username if actor.role == "staff" else None)


@app.get("/api/maintenance/recommendations")
def maintenance_recommendations(
    request: Request,
    window_days: int = Query(default=settings.maintenance_window_days, ge=1, le=365),
    include_dismissed: bool = Query(default=True),
    db: Session = Depends(get_db),
):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    return build_maintenance_intelligence(
        db,
        staff_username=actor.username if actor.role == "staff" else None,
        window_days=window_days,
        include_dismissed=include_dismissed,
    )


@app.post("/api/admin/maintenance/recommendations/action", response_model=MaintenanceActionOut)
def maintenance_recommendation_action(
    payload: MaintenanceActionIn,
    request: Request,
    db: Session = Depends(get_db),
):
    actor = require_roles(request, db, "admin")
    return record_maintenance_recommendation_action(
        db,
        recommendation_key=payload.recommendation_key,
        status=payload.status,
        reason=payload.reason,
        actor_username=actor.username,
        window_days=payload.window_days,
    )


@app.get("/api/audit", response_model=list[AuditLogOut])
def audit_log(request: Request, limit: int = 100, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin", "staff", "viewer")
    query = db.query(AuditLog)
    if actor.role == "staff":
        assigned_cids = [
            cid
            for (cid,) in db.query(Complaint.complaint_id).filter(Complaint.assigned_to == actor.username).all()
            if cid
        ]
        if assigned_cids:
            query = query.filter(or_(AuditLog.actor == actor.username, AuditLog.complaint_id.in_(assigned_cids)))
        else:
            query = query.filter(AuditLog.actor == actor.username)
    return query.order_by(AuditLog.created_at.desc()).limit(min(max(limit, 1), 500)).all()


@app.post("/api/chatbot")
def chatbot(payload: ChatRequest, request: Request, db: Session = Depends(get_db)):
    passenger = require_passenger(request, db)
    enforce_rate_limit(request, "chatbot", 30)
    if (not payload.action or payload.action == "message") and not (payload.message or "").strip():
        raise HTTPException(422, "Enter a message to send to the assistant.")

    def _submit_from_chat(conv: ChatbotConversation) -> Complaint:
        desc = (conv.original_description or "").strip()
        analysis = analyse_evidence(
            desc,
            [],
            max_video_frames=settings.max_video_frames,
            max_text_chars=settings.max_ai_text_chars,
            review_threshold=settings.ai_review_threshold,
        )
        base_cls = analysis["classification"]
        cls_override = Classification(
            category=conv.category or base_cls.category,
            subcategory=conv.subcategory or base_cls.subcategory,
            severity=conv.severity or base_cls.severity,
            priority_score=conv.priority_score or base_cls.priority_score,
            department=conv.department or base_cls.department,
            confidence=base_cls.confidence,
            summary=f"{conv.subcategory or base_cls.subcategory} reported under {conv.category or base_cls.category}.",
            matched_terms=base_cls.matched_terms,
        )
        complaint, _, _ = _register_complaint_in_db(
            db,
            passenger,
            clean_description=desc,
            result=analysis,
            classification_override=cls_override,
            train_number=conv.train_number,
            coach_number=conv.coach_number,
            seat_number=conv.seat_number,
            parsed_journey_date=conv.journey_date,
            clean_key=conv.conversation_id,
        )
        return complaint

    return process_chat_turn(
        db,
        passenger,
        message=payload.message,
        conversation_id=payload.conversation_id,
        action=payload.action,
        train_number=payload.train_number,
        coach_number=payload.coach_number,
        seat_number=payload.seat_number,
        journey_date=payload.journey_date,
        pnr=payload.pnr,
        submit_callback=_submit_from_chat,
    )


@app.get("/api/sla/policy", response_model=SLAPolicyOut)
def get_sla_targets(request: Request, db: Session = Depends(get_db)):
    current_identity(request, db)
    return {"deadlines_minutes": get_sla_policy(db), "is_prototype_target": True, "disclaimer": SLA_DISCLAIMER}


@app.put("/api/admin/sla-policy", response_model=SLAPolicyOut)
def save_sla_targets(payload: SLAPolicyUpdate, request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin")
    updated = update_sla_policy(db, payload.model_dump(), actor.username)
    invalidate_estimation_cache()
    return {"deadlines_minutes": updated, "is_prototype_target": True, "disclaimer": SLA_DISCLAIMER}


@app.post("/api/admin/sla/run")
def run_sla_check_admin(request: Request, db: Session = Depends(get_db)):
    actor = require_roles(request, db, "admin")
    res = run_sla_escalations(db, actor=actor.username)
    invalidate_estimation_cache()
    return res


@app.api_route("/api/cron/sla", methods=["GET", "POST"])
def run_sla_check_cron(request: Request, db: Session = Depends(get_db)):
    if len(settings.cron_secret) < 16:
        raise HTTPException(503, "CRON_SECRET is not configured for scheduled SLA execution.")
    auth_header = request.headers.get("authorization", "")
    prefix = "Bearer "
    token = auth_header[len(prefix):] if auth_header.startswith(prefix) else ""
    if not token or not hmac.compare_digest(token, settings.cron_secret):
        raise HTTPException(401, "Invalid cron authorization token.")
    res = run_sla_escalations(db, actor="sla_cron")
    invalidate_estimation_cache()
    return res


@app.get("/api/config")
def public_config(db: Session = Depends(get_db)):
    readiness = get_auth_readiness(db)
    if not readiness["database_ok"]:
        raise HTTPException(503, "Service configuration is temporarily unavailable due to a database connection error.")
    return {
        "max_upload_mb": settings.max_upload_mb,
        "auth_configured": readiness["auth_configured"],
        "staff_auth_configured": readiness["staff_auth_configured"],
        "admin_configured": readiness["admin_configured"],
        "supported_formats": list(ALLOWED_EXTENSIONS.keys()),
        "categories": sorted(ALLOWED_CATEGORIES, key=lambda c: (c == "Other", c)),
        "departments": list(ROUTING_CONTACTS),
        "sla_targets_minutes": get_sla_policy(db),
        "sla_disclaimer": SLA_DISCLAIMER,
        "optional_capabilities": {
            "clip_image_model_enabled": settings.enable_clip,
            "whisper_audio_transcription_enabled": settings.enable_whisper,
            "ocr_enabled": settings.enable_ocr,
            "video_frame_analysis_enabled": settings.enable_video_analysis,
            "runtime_available": get_ai_runtime_status(),
        },
        "notice": "Prototype only. AI suggestions require human review; not connected to production Rail Madad APIs.",
    }
