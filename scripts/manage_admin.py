"""Idempotent local administrator bootstrap, status check, and password-reset CLI."""
from __future__ import annotations

import argparse
import getpass
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy.orm import Session

from app.config import PROJECT_ROOT, ensure_local_session_secret, get_settings
from app.database import Base, SessionLocal, engine
from app.models import AuditLog, StaffUser
from app.security import get_auth_readiness, hash_password, is_placeholder_password


def _prompt_password(confirm: bool = True) -> str:
    pw = getpass.getpass("Enter password (min 12 characters): ")
    if confirm:
        pw2 = getpass.getpass("Confirm password: ")
        if pw != pw2:
            raise ValueError("Passwords do not match.")
    return pw


def _validate_password(password: str) -> str:
    if len(password) < 12:
        raise ValueError("Password must be at least 12 characters long.")
    if is_placeholder_password(password):
        raise ValueError("Refusing insecure placeholder password.")
    return password


def bootstrap_admin_account(
    db: Session,
    username: str,
    password: str,
    *,
    actor: str = "cli_bootstrap",
) -> tuple[StaffUser, bool]:
    """Create an enabled admin account idempotently without altering existing users."""
    clean_user = (username or "").strip()
    if len(clean_user) < 3:
        raise ValueError("Username must be at least 3 characters long.")
    _validate_password(password)

    existing_same = db.query(StaffUser).filter(StaffUser.username == clean_user).first()
    if existing_same is not None:
        return existing_same, False

    enabled_admin = db.query(StaffUser).filter(StaffUser.role == "admin", StaffUser.enabled.is_(True)).first()
    if enabled_admin is not None:
        return enabled_admin, False

    user = StaffUser(
        username=clean_user,
        password_hash=hash_password(password),
        role="admin",
        enabled=True,
        available=True,
    )
    db.add(user)
    db.add(AuditLog(actor=actor, action="admin_bootstrapped_cli", details=json.dumps({"username": clean_user})))
    db.commit()
    db.refresh(user)
    return user, True


def reset_staff_password(
    db: Session,
    username: str,
    new_password: str,
    *,
    enable: bool = False,
    actor: str = "cli_reset",
) -> StaffUser:
    """Securely update an existing staff/admin password and revoke existing sessions."""
    clean_user = (username or "").strip()
    _validate_password(new_password)
    user = db.query(StaffUser).filter(StaffUser.username == clean_user).first()
    if user is None:
        raise LookupError(f"Staff/admin account '{clean_user}' not found.")

    user.password_hash = hash_password(new_password)
    user.auth_version += 1
    if enable:
        user.enabled = True
    db.add(
        AuditLog(
            actor=actor,
            action="staff_password_reset_cli",
            details=json.dumps({"username": clean_user, "enabled": user.enabled}),
        )
    )
    db.commit()
    db.refresh(user)
    return user


def cmd_status(db: Session) -> int:
    settings = get_settings()
    readiness = get_auth_readiness(db)
    users = db.query(StaffUser).order_by(StaffUser.id.asc()).all()
    print(f"Database URL: {settings.database_url}")
    print(f"Environment:  {settings.app_env}")
    print(f"Readiness:    {json.dumps(readiness)}")
    print("Configured staff/admin accounts:")
    if not users:
        print("  (none)")
    for u in users:
        print(f"  - id={u.id} username={u.username} role={u.role} enabled={u.enabled} department={u.department or '-'}")
    return 0 if readiness["staff_auth_configured"] else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Manage local Rail Madad AI administrator accounts.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Show authentication readiness and configured staff/admin accounts.")

    p_boot = sub.add_parser("bootstrap", help="Idempotently create an initial local administrator account.")
    p_boot.add_argument("--username", help="Admin username (defaults to STAFF_USERNAME or interactive prompt).")
    p_boot.add_argument("--password-stdin", action="store_true", help="Read password securely from stdin instead of prompt.")

    p_reset = sub.add_parser("reset-password", help="Reset password for an existing staff or admin account.")
    p_reset.add_argument("--username", required=True, help="Existing staff/admin username.")
    p_reset.add_argument("--enable", action="store_true", help="Explicitly re-enable the account while resetting password.")
    p_reset.add_argument("--password-stdin", action="store_true", help="Read password securely from stdin instead of prompt.")

    args = parser.parse_args(argv)
    settings = get_settings()
    if settings.app_env != "production" and not settings.vercel_deployment:
        ensure_local_session_secret(PROJECT_ROOT / ".env")
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        if args.command == "status":
            return cmd_status(db)
        if args.command == "bootstrap":
            username = (args.username or os.getenv("STAFF_USERNAME") or "").strip()
            if not username:
                username = input("Enter new admin username: ").strip()
            if args.password_stdin:
                password = sys.stdin.readline().rstrip("\r\n")
            else:
                password = os.getenv("STAFF_PASSWORD") or _prompt_password(confirm=True)
            user, created = bootstrap_admin_account(db, username, password)
            if created:
                print(f"Created enabled admin account '{user.username}'.")
            else:
                print(f"Skipped bootstrap: existing account '{user.username}' (role={user.role}, enabled={user.enabled}) preserved.")
            return 0
        if args.command == "reset-password":
            password = sys.stdin.readline().rstrip("\r\n") if args.password_stdin else _prompt_password(confirm=True)
            user = reset_staff_password(db, args.username, password, enable=args.enable)
            print(f"Updated password for '{user.username}' (enabled={user.enabled}); existing sessions revoked.")
            return 0
    except (ValueError, LookupError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
