"""Standalone idempotent database migration and initial admin setup CLI."""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.orm import sessionmaker

from app.config import get_settings
from app.database import (
    backfill_missing_status_history,
    create_migration_engine,
    database_config_error,
    run_schema_migrations,
    schema_is_current,
)
from app.security import bootstrap_admin


def _target_label(db_url: str) -> str:
    if db_url.startswith("sqlite"):
        return "sqlite"
    if "postgres" in db_url:
        return "postgresql"
    return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run idempotent additive Rail Madad AI schema migrations safely outside serverless requests."
    )
    parser.add_argument(
        "--check-only",
        action="store_true",
        help="Check whether the database schema is current without applying changes.",
    )
    parser.add_argument(
        "--skip-backfill",
        action="store_true",
        help="Skip legacy status history snapshot backfill.",
    )
    parser.add_argument(
        "--skip-admin-bootstrap",
        action="store_true",
        help="Skip STAFF_USERNAME / STAFF_PASSWORD initial admin check.",
    )
    args = parser.parse_args(argv)

    settings = get_settings()
    if database_config_error:
        print(f"Error: {database_config_error}", file=sys.stderr)
        return 1

    mig_engine, should_dispose = create_migration_engine()
    try:
        kind = _target_label(str(mig_engine.url))
        via_direct = "direct" if should_dispose else "default"
        if args.check_only:
            current = schema_is_current(mig_engine)
            print(f"Schema check ({kind}, {via_direct}): {'current' if current else 'migrations_needed'}")
            return 0 if current else 2

        was_current = schema_is_current(mig_engine)
        run_schema_migrations(mig_engine)
        print(
            f"Migrations complete ({kind}, {via_direct}); "
            f"prior_state={'current' if was_current else 'updated'}."
        )

        if not args.skip_backfill or (not args.skip_admin_bootstrap and settings.staff_username and settings.staff_password):
            MigSession = sessionmaker(bind=mig_engine, autoflush=False, autocommit=False, future=True)
            db = MigSession()
            try:
                if not args.skip_backfill:
                    added = backfill_missing_status_history(db)
                    print(f"Status history backfill: added={added}.")
                if not args.skip_admin_bootstrap and settings.staff_username and settings.staff_password:
                    bootstrap_admin(db)
                    print("Admin bootstrap check: complete.")
            finally:
                db.close()
        return 0
    except Exception as exc:
        print(f"Migration failed: {exc.__class__.__name__}", file=sys.stderr)
        return 1
    finally:
        if should_dispose:
            mig_engine.dispose()


if __name__ == "__main__":
    raise SystemExit(main())
