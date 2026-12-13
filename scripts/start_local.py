"""Start Rail Madad AI locally from the repository root with readiness checks."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import uvicorn

from app.config import PROJECT_ROOT, ensure_local_session_secret, get_settings
from app.database import Base, SessionLocal, engine
from app.security import bootstrap_admin, get_auth_readiness


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate local auth readiness and start Rail Madad AI.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--reload", action="store_true")
    args = parser.parse_args()

    settings = get_settings()
    if settings.app_env != "production" and not settings.vercel_deployment:
        ensure_local_session_secret(PROJECT_ROOT / ".env")

    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        bootstrap_admin(db)
        readiness = get_auth_readiness(db)
    finally:
        db.close()

    if not readiness["admin_configured"]:
        print(
            "Warning: No enabled admin account found. Run `.venv\\Scripts\\python scripts\\manage_admin.py bootstrap` "
            "to create a local administrator account.",
            file=sys.stderr,
        )

    uvicorn.run(
        "app.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        app_dir=str(PROJECT_ROOT),
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
