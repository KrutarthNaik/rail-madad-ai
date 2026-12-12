from functools import lru_cache
from pathlib import Path
import os

from dotenv import load_dotenv

load_dotenv()


class Settings:
    app_name: str = os.getenv("APP_NAME", "Rail Madad AI Complaint Management")
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./rail_madad.db")
    upload_dir: Path = Path(os.getenv("UPLOAD_DIR", "/tmp/rail-madad-uploads" if os.getenv("VERCEL") == "1" else "./uploads")).resolve()
    max_upload_mb: int = int(os.getenv("MAX_UPLOAD_MB", "4" if os.getenv("VERCEL") == "1" else "25"))
    enable_clip: bool = os.getenv("ENABLE_CLIP", "false").lower() == "true"
    clip_model_id: str = os.getenv("CLIP_MODEL_ID", "openai/clip-vit-base-patch32")
    enable_whisper: bool = os.getenv("ENABLE_WHISPER", "false").lower() == "true"
    whisper_model_size: str = os.getenv("WHISPER_MODEL_SIZE", "base")
    enable_ocr: bool = os.getenv("ENABLE_OCR", "true").lower() == "true"
    tesseract_cmd: str = os.getenv("TESSERACT_CMD", "").strip()
    enable_video_analysis: bool = os.getenv("ENABLE_VIDEO_ANALYSIS", "true").lower() == "true"
    ai_local_files_only: bool = os.getenv("AI_LOCAL_FILES_ONLY", "true").lower() == "true"
    max_video_frames: int = int(os.getenv("MAX_VIDEO_FRAMES", "6"))
    max_ai_text_chars: int = int(os.getenv("MAX_AI_TEXT_CHARS", "12000"))
    ai_review_threshold: float = float(os.getenv("AI_REVIEW_THRESHOLD", "0.65"))
    staff_username: str = os.getenv("STAFF_USERNAME", "")
    staff_password: str = os.getenv("STAFF_PASSWORD", "")
    session_secret: str = os.getenv("SESSION_SECRET", "")
    session_cookie_secure: bool = os.getenv("SESSION_COOKIE_SECURE", "true" if os.getenv("VERCEL") == "1" else "false").lower() == "true"
    app_env: str = os.getenv("APP_ENV", "production" if os.getenv("VERCEL") == "1" else "development").lower()
    allowed_hosts: list[str] = [host.strip() for host in os.getenv("ALLOWED_HOSTS", ",".join(filter(None, [os.getenv("VERCEL_URL", ""), os.getenv("VERCEL_PROJECT_PRODUCTION_URL", "")])) or "localhost,127.0.0.1").split(",") if host.strip()]
    enable_hsts: bool = os.getenv("ENABLE_HSTS", "true" if os.getenv("VERCEL") == "1" else "false").lower() == "true"
    vercel_deployment: bool = os.getenv("VERCEL", "").lower() == "1"
    blob_store_id: str = os.getenv("BLOB_STORE_ID", "")
    journey_provider: str = os.getenv("JOURNEY_PROVIDER", "disabled").strip().lower()
    sla_critical_minutes: int = int(os.getenv("SLA_CRITICAL_MINUTES", "15"))
    sla_high_minutes: int = int(os.getenv("SLA_HIGH_MINUTES", "60"))
    sla_medium_minutes: int = int(os.getenv("SLA_MEDIUM_MINUTES", "240"))
    sla_low_minutes: int = int(os.getenv("SLA_LOW_MINUTES", "1440"))
    cron_secret: str = os.getenv("CRON_SECRET", "").strip()
    duplicate_window_hours: int = int(os.getenv("DUPLICATE_WINDOW_HOURS", "24"))
    duplicate_similarity_threshold: float = float(os.getenv("DUPLICATE_SIMILARITY_THRESHOLD", "0.55"))
    duplicate_max_candidates: int = int(os.getenv("DUPLICATE_MAX_CANDIDATES", "50"))
    eta_min_samples: int = int(os.getenv("ETA_MIN_SAMPLES", "3"))
    eta_min_duration_minutes: float = float(os.getenv("ETA_MIN_DURATION_MINUTES", "1.0"))
    eta_max_duration_days: int = int(os.getenv("ETA_MAX_DURATION_DAYS", "30"))
    maintenance_window_days: int = int(os.getenv("MAINTENANCE_WINDOW_DAYS", "30"))
    maintenance_min_incidents: int = int(os.getenv("MAINTENANCE_MIN_INCIDENTS", "2"))
    maintenance_coach_flag_incidents: int = int(os.getenv("MAINTENANCE_COACH_FLAG_INCIDENTS", "3"))


@lru_cache

def get_settings() -> Settings:
    settings = Settings()
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    return settings
