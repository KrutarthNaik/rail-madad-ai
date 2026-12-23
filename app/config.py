from functools import lru_cache
import logging
import os
from pathlib import Path
import secrets
import tempfile

from dotenv import load_dotenv

logger = logging.getLogger("rail_madad.config")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENV_PATH = PROJECT_ROOT / ".env"


def normalize_database_url(raw_url: str | None) -> str:
    """Anchor default relative SQLite DB path to PROJECT_ROOT regardless of CWD."""
    cleaned = (raw_url or "").strip()
    if not cleaned or cleaned == "sqlite:///./rail_madad.db":
        return f"sqlite:///{(PROJECT_ROOT / 'rail_madad.db').resolve().as_posix()}"
    return cleaned


def _normalize_host(raw: str | None) -> str:
    value = (raw or "").strip()
    if not value:
        return ""
    if "://" in value:
        value = value.split("://", 1)[1]
    return value.split("/", 1)[0].strip().lower()


def _read_env_value(env_path: Path, key: str) -> str:
    if not env_path.exists():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        k, val = stripped.split("=", 1)
        if k.strip() == key:
            return val.strip().strip('"').strip("'")
    return ""


def ensure_local_session_secret(env_path: Path = DEFAULT_ENV_PATH) -> str:
    """Persist a cryptographically random SESSION_SECRET in local .env if missing."""
    existing = os.getenv("SESSION_SECRET", "").strip()
    if len(existing) >= 32:
        return existing

    file_secret = _read_env_value(env_path, "SESSION_SECRET")
    if len(file_secret) >= 32:
        os.environ["SESSION_SECRET"] = file_secret
        return file_secret

    generated = secrets.token_urlsafe(48)
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.exists() else []
    updated = False
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped and stripped.split("=", 1)[0].strip() == "SESSION_SECRET":
            new_lines.append(f"SESSION_SECRET={generated}")
            updated = True
        else:
            new_lines.append(line)
    if not updated:
        new_lines.append(f"SESSION_SECRET={generated}")
    env_path.parent.mkdir(parents=True, exist_ok=True)
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.environ["SESSION_SECRET"] = generated
    logger.info("Generated and persisted a new local SESSION_SECRET in %s", env_path.name)
    return generated


class Settings:
    def __init__(self, env_path: Path | None = None, auto_generate_secret: bool | None = None) -> None:
        target_env = env_path or DEFAULT_ENV_PATH
        load_dotenv(dotenv_path=target_env, override=False)

        self.vercel_deployment: bool = os.getenv("VERCEL", "").lower() == "1"
        self.app_env: str = os.getenv("APP_ENV", "production" if self.vercel_deployment else "development").lower()

        should_autogen = auto_generate_secret if auto_generate_secret is not None else (not os.getenv("PYTEST_CURRENT_TEST"))
        if should_autogen and self.app_env != "production" and not self.vercel_deployment:
            ensure_local_session_secret(target_env)

        self.app_name: str = os.getenv("APP_NAME", "Rail Madad AI Complaint Management")
        raw_db_url = os.getenv("DATABASE_URL", "")
        if self.vercel_deployment and not raw_db_url.strip():
            raw_db_url = os.getenv("POSTGRES_URL", "")
        self.database_url: str = normalize_database_url(raw_db_url)
        raw_direct_url = (
            os.getenv("DIRECT_DATABASE_URL", "").strip()
            or os.getenv("DATABASE_URL_UNPOOLED", "").strip()
            or os.getenv("POSTGRES_URL_NON_POOLING", "").strip()
        )
        self.direct_database_url: str = raw_direct_url
        raw_run_mig = os.getenv("RUN_MIGRATIONS_ON_STARTUP", "auto").strip().lower()
        self.run_migrations_on_startup: str = raw_run_mig if raw_run_mig in {"auto", "true", "false"} else "auto"
        self.db_connect_timeout: int = max(1, int(os.getenv("DB_CONNECT_TIMEOUT", "10")))
        self.db_pool_timeout: int = max(1, int(os.getenv("DB_POOL_TIMEOUT", "10")))
        self.db_statement_timeout_ms: int = max(1000, int(os.getenv("DB_STATEMENT_TIMEOUT_MS", "15000")))
        self.db_lock_timeout_ms: int = max(1000, int(os.getenv("DB_LOCK_TIMEOUT_MS", "10000")))
        raw_upload_dir = os.getenv("UPLOAD_DIR", "").strip()
        if self.vercel_deployment and (not raw_upload_dir or raw_upload_dir == "./uploads"):
            self.upload_dir: Path = (Path(tempfile.gettempdir()) / "rail-madad-uploads").resolve()
        elif not raw_upload_dir or raw_upload_dir == "./uploads":
            self.upload_dir = (PROJECT_ROOT / "uploads").resolve()
        else:
            self.upload_dir = Path(raw_upload_dir).resolve()

        self.max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "4" if self.vercel_deployment else "25"))
        self.enable_clip: bool = os.getenv("ENABLE_CLIP", "false").lower() == "true"
        self.clip_model_id: str = os.getenv("CLIP_MODEL_ID", "openai/clip-vit-base-patch32")
        self.enable_whisper: bool = os.getenv("ENABLE_WHISPER", "false").lower() == "true"
        self.whisper_model_size: str = os.getenv("WHISPER_MODEL_SIZE", "base")
        self.enable_ocr: bool = os.getenv("ENABLE_OCR", "true").lower() == "true"
        self.tesseract_cmd: str = os.getenv("TESSERACT_CMD", "").strip()
        self.enable_video_analysis: bool = os.getenv("ENABLE_VIDEO_ANALYSIS", "true").lower() == "true"
        self.ai_local_files_only: bool = os.getenv("AI_LOCAL_FILES_ONLY", "true").lower() == "true"
        self.max_video_frames: int = int(os.getenv("MAX_VIDEO_FRAMES", "6"))
        self.max_ai_text_chars: int = int(os.getenv("MAX_AI_TEXT_CHARS", "12000"))
        self.ai_review_threshold: float = float(os.getenv("AI_REVIEW_THRESHOLD", "0.65"))
        self.staff_username: str = os.getenv("STAFF_USERNAME", "").strip()
        self.staff_password: str = os.getenv("STAFF_PASSWORD", "")
        self.session_secret: str = os.getenv("SESSION_SECRET", "").strip()
        self.session_cookie_secure: bool = os.getenv(
            "SESSION_COOKIE_SECURE",
            "true" if (self.vercel_deployment or self.app_env == "production") else "false",
        ).lower() == "true"
        raw_allowed = os.getenv("ALLOWED_HOSTS", "")
        parsed_hosts: list[str] = []
        for candidate in raw_allowed.split(","):
            norm = _normalize_host(candidate)
            if norm and norm not in parsed_hosts:
                parsed_hosts.append(norm)
        if self.vercel_deployment:
            for vercel_var in ("VERCEL_URL", "VERCEL_BRANCH_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
                norm = _normalize_host(os.getenv(vercel_var, ""))
                if norm and norm not in parsed_hosts:
                    parsed_hosts.append(norm)
        elif not parsed_hosts:
            parsed_hosts = ["localhost", "127.0.0.1"]
        self.allowed_hosts: list[str] = parsed_hosts
        self.enable_hsts: bool = os.getenv(
            "ENABLE_HSTS",
            "true" if (self.vercel_deployment or self.app_env == "production") else "false",
        ).lower() == "true"
        self.blob_store_id: str = os.getenv("BLOB_STORE_ID", "").strip()
        self.blob_read_write_token: str = os.getenv("BLOB_READ_WRITE_TOKEN", "").strip()
        self.journey_provider: str = os.getenv("JOURNEY_PROVIDER", "disabled").strip().lower()
        self.sla_critical_minutes: int = int(os.getenv("SLA_CRITICAL_MINUTES", "15"))
        self.sla_high_minutes: int = int(os.getenv("SLA_HIGH_MINUTES", "60"))
        self.sla_medium_minutes: int = int(os.getenv("SLA_MEDIUM_MINUTES", "240"))
        self.sla_low_minutes: int = int(os.getenv("SLA_LOW_MINUTES", "1440"))
        self.cron_secret: str = os.getenv("CRON_SECRET", "").strip()
        self.duplicate_window_hours: int = int(os.getenv("DUPLICATE_WINDOW_HOURS", "24"))
        self.duplicate_similarity_threshold: float = float(os.getenv("DUPLICATE_SIMILARITY_THRESHOLD", "0.55"))
        self.duplicate_max_candidates: int = int(os.getenv("DUPLICATE_MAX_CANDIDATES", "50"))
        self.eta_min_samples: int = int(os.getenv("ETA_MIN_SAMPLES", "3"))
        self.eta_min_duration_minutes: float = float(os.getenv("ETA_MIN_DURATION_MINUTES", "1.0"))
        self.eta_max_duration_days: int = int(os.getenv("ETA_MAX_DURATION_DAYS", "30"))
        self.maintenance_window_days: int = int(os.getenv("MAINTENANCE_WINDOW_DAYS", "30"))
        self.maintenance_min_incidents: int = int(os.getenv("MAINTENANCE_MIN_INCIDENTS", "2"))
        self.maintenance_coach_flag_incidents: int = int(os.getenv("MAINTENANCE_COACH_FLAG_INCIDENTS", "3"))

    @property
    def blob_configured(self) -> bool:
        """Return True when private Vercel Blob storage credentials or store bindings exist."""
        return bool(self.blob_store_id or self.blob_read_write_token)


@lru_cache
def get_settings() -> Settings:
    return Settings()
