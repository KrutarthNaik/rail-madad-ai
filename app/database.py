from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import logging
import os

from fastapi import HTTPException
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
from sqlalchemy.pool import NullPool

from app.config import get_settings

logger = logging.getLogger("rail_madad.database")

settings = get_settings()
database_url = settings.database_url
database_config_error: str | None = None

_POSTGRES_PREFIXES = ("postgresql://", "postgres://", "postgresql+psycopg://")


def _normalize_pg_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgres://")
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned.removeprefix("postgresql://")
    return cleaned


if os.getenv("VERCEL") == "1":
    if not database_url.startswith(_POSTGRES_PREFIXES):
        # Do not raise at module import time on Vercel (causes 500 could not import "app/main.py")
        # and never fall back to ephemeral SQLite. DB-backed routes fail closed with HTTP 503.
        database_config_error = (
            "Vercel deployment requires a persistent PostgreSQL DATABASE_URL (or POSTGRES_URL); "
            "SQLite is not durable in serverless functions."
        )
        logger.error(database_config_error)
        engine = None
        SessionLocal = None
    else:
        database_url = _normalize_pg_url(database_url)
        engine = create_engine(
            database_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": settings.db_connect_timeout},
            pool_pre_ping=True,
            future=True,
        )
        SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
else:
    if database_url.startswith(_POSTGRES_PREFIXES):
        database_url = _normalize_pg_url(database_url)
        engine = create_engine(
            database_url,
            connect_args={"connect_timeout": settings.db_connect_timeout},
            pool_timeout=settings.db_pool_timeout,
            pool_recycle=300,
            pool_pre_ping=True,
            future=True,
        )
    else:
        connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
        engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True, future=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

Base = declarative_base()

_MIGRATION_LOCK_KEY = 72451001

_EXPECTED_TABLES = {
    "complaints",
    "complaint_attachments",
    "complaint_status_history",
    "complaint_resolution_records",
    "complaint_ai_corrections",
    "complaint_assignment_history",
    "incident_groups",
    "complaint_duplicate_suggestions",
    "sla_policies",
    "maintenance_recommendation_actions",
    "chatbot_conversations",
    "staff_users",
    "passenger_users",
    "in_app_notifications",
    "audit_logs",
}

_EXPECTED_COLUMNS: dict[str, set[str]] = {
    "complaints": {
        "passenger_user_id",
        "journey_date",
        "ai_evidence_sources",
        "ai_confidence_info",
        "manual_review_required",
        "ai_predicted_category",
        "ai_corrected",
        "sla_deadline",
        "incident_group_id",
        "resolution_note",
        "reopen_count",
        "idempotency_key",
    },
    "staff_users": {"department", "available"},
    "complaint_attachments": {"attachment_kind", "uploaded_by", "resolution_cycle"},
    "chatbot_conversations": {"current_intent", "referenced_complaint_id", "recent_messages_json"},
}


def create_migration_engine():
    """Return (engine, should_dispose) preferring DIRECT_DATABASE_URL for PostgreSQL DDL migrations."""
    direct_raw = (settings.direct_database_url or "").strip()
    if direct_raw.startswith(_POSTGRES_PREFIXES):
        direct_url = _normalize_pg_url(direct_raw)
        direct_engine = create_engine(
            direct_url,
            poolclass=NullPool,
            connect_args={"connect_timeout": settings.db_connect_timeout},
            pool_pre_ping=True,
            future=True,
        )
        return direct_engine, True
    if engine is None:
        raise RuntimeError(database_config_error or "Database engine is not configured.")
    return engine, False


def _apply_pg_migration_timeouts(conn) -> None:
    if conn.dialect.name != "postgresql":
        return
    lock_ms = max(1000, int(settings.db_lock_timeout_ms))
    stmt_ms = max(30000, int(settings.db_statement_timeout_ms))
    conn.execute(text("SELECT set_config('lock_timeout', :val, true)"), {"val": f"{lock_ms}ms"})
    conn.execute(text("SELECT set_config('statement_timeout', :val, true)"), {"val": f"{stmt_ms}ms"})


def apply_statement_timeout(db, timeout_ms: int | None = None) -> None:
    """Apply a transaction-local statement_timeout on PostgreSQL (no-op on SQLite)."""
    if db is None:
        return
    try:
        bind = db.get_bind()
    except Exception:
        return
    if bind is None or getattr(getattr(bind, "dialect", None), "name", None) != "postgresql":
        return
    effective_ms = max(1000, int(timeout_ms if timeout_ms is not None else settings.db_statement_timeout_ms))
    db.execute(text("SELECT set_config('statement_timeout', :val, true)"), {"val": f"{effective_ms}ms"})


def schema_is_current(target_engine=None) -> bool:
    """Fast read-only check verifying required tables and additive columns exist."""
    active_engine = target_engine or engine
    if active_engine is None:
        return False
    with active_engine.connect() as conn:
        inspector = inspect(conn)
        existing_tables = set(inspector.get_table_names())
        if not _EXPECTED_TABLES.issubset(existing_tables):
            return False
        for table_name, required_cols in _EXPECTED_COLUMNS.items():
            existing_cols = {col["name"] for col in inspector.get_columns(table_name)}
            if not required_cols.issubset(existing_cols):
                return False
    return True


@contextmanager
def migration_lock(connection=None):
    """Serialize DDL migrations on a single transaction-scoped PostgreSQL lock with timeouts."""
    if connection is not None:
        if connection.dialect.name == "postgresql":
            _apply_pg_migration_timeouts(connection)
            connection.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _MIGRATION_LOCK_KEY})
        yield connection
        return
    if engine is None:
        raise RuntimeError(database_config_error or "Database engine is not configured.")
    with engine.begin() as conn:
        if conn.dialect.name == "postgresql":
            _apply_pg_migration_timeouts(conn)
            conn.execute(text("SELECT pg_advisory_xact_lock(:lock_id)"), {"lock_id": _MIGRATION_LOCK_KEY})
        yield conn


@contextmanager
def _conn_ctx(connection=None):
    if connection is not None:
        yield connection
        return
    if engine is None:
        raise RuntimeError(database_config_error or "Database engine is not configured.")
    with engine.begin() as conn:
        yield conn


def _add_column_ddl(connection, table: str, column: str, definition: str) -> None:
    if connection.dialect.name == "postgresql":
        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {column} {definition}"))
    else:
        connection.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {definition}"))


def _create_index_ddl(connection, index_name: str, table: str, column: str, *, unique: bool = False) -> None:
    kind = "UNIQUE INDEX" if unique else "INDEX"
    if connection.dialect.name == "postgresql":
        connection.execute(text(f"CREATE {kind} IF NOT EXISTS {index_name} ON {table} ({column})"))
    else:
        connection.execute(text(f"CREATE {kind} {index_name} ON {table} ({column})"))


def get_db():
    if SessionLocal is None:
        raise HTTPException(
            status_code=503,
            detail="Database is not configured for this deployment.",
        )
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate_auth_schema(connection=None) -> None:
    """Add passenger ownership without rebuilding or deleting existing complaints."""
    with _conn_ctx(connection) as conn:
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        if "passenger_user_id" not in columns:
            _add_column_ddl(
                conn,
                "complaints",
                "passenger_user_id",
                "INTEGER REFERENCES passenger_users(id)",
            )
        indexes = {index["name"] for index in inspect(conn).get_indexes("complaints")}
        if "ix_complaints_passenger_user_id" not in indexes:
            _create_index_ddl(conn, "ix_complaints_passenger_user_id", "complaints", "passenger_user_id")


def migrate_journey_schema(connection=None) -> None:
    """Add optional journey date to existing complaint records without rebuilding them."""
    with _conn_ctx(connection) as conn:
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        if "journey_date" not in columns:
            _add_column_ddl(conn, "complaints", "journey_date", "DATE")


def migrate_assignment_schema(connection=None) -> None:
    """Add staff routing attributes while preserving existing accounts."""
    with _conn_ctx(connection) as conn:
        columns = {column["name"] for column in inspect(conn).get_columns("staff_users")}
        if "department" not in columns:
            _add_column_ddl(conn, "staff_users", "department", "VARCHAR(100)")
        if "available" not in columns:
            _add_column_ddl(conn, "staff_users", "available", "BOOLEAN NOT NULL DEFAULT TRUE")


def migrate_ai_prediction_schema(connection=None) -> None:
    """Add prediction provenance fields without replacing existing complaints."""
    with _conn_ctx(connection) as conn:
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        additions = {
            "ai_evidence_sources": "TEXT NOT NULL DEFAULT '[]'",
            "ai_confidence_info": "TEXT NOT NULL DEFAULT '{}'",
            "manual_review_required": "BOOLEAN NOT NULL DEFAULT TRUE",
        }
        for name, definition in additions.items():
            if name not in columns:
                _add_column_ddl(conn, "complaints", name, definition)


def migrate_hitl_correction_schema(connection=None) -> None:
    """Add human-in-the-loop correction columns and backfill original predictions."""
    with _conn_ctx(connection) as conn:
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        timestamp_type = "TIMESTAMP WITH TIME ZONE" if conn.dialect.name == "postgresql" else "DATETIME"
        additions = {
            "ai_predicted_category": "VARCHAR(80)",
            "ai_predicted_subcategory": "VARCHAR(100)",
            "ai_predicted_severity": "VARCHAR(20)",
            "ai_predicted_department": "VARCHAR(100)",
            "ai_corrected": "BOOLEAN NOT NULL DEFAULT FALSE",
            "corrected_by": "VARCHAR(120)",
            "corrected_at": timestamp_type,
            "correction_reason": "VARCHAR(500)",
        }
        for name, definition in additions.items():
            if name not in columns:
                _add_column_ddl(conn, "complaints", name, definition)
        conn.execute(text(
            "UPDATE complaints "
            "SET ai_predicted_category = category, "
            "ai_predicted_subcategory = subcategory, "
            "ai_predicted_severity = severity, "
            "ai_predicted_department = department "
            "WHERE ai_predicted_category IS NULL"
        ))


def migrate_sla_schema(connection=None) -> None:
    """Add SLA deadline/escalation fields and backfill existing complaints without replacing records."""
    from app.models import SLAPolicy

    with _conn_ctx(connection) as conn:
        SLAPolicy.__table__.create(bind=conn, checkfirst=True)
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        timestamp_type = "TIMESTAMP WITH TIME ZONE" if conn.dialect.name == "postgresql" else "DATETIME"
        additions = {
            "sla_deadline": timestamp_type,
            "sla_escalated_at": timestamp_type,
            "sla_escalation_reason": "VARCHAR(240)",
        }
        for name, definition in additions.items():
            if name not in columns:
                _add_column_ddl(conn, "complaints", name, definition)
        indexes = {index["name"] for index in inspect(conn).get_indexes("complaints")}
        if "ix_complaints_sla_deadline" not in indexes:
            _create_index_ddl(conn, "ix_complaints_sla_deadline", "complaints", "sla_deadline")
        if "created_at" in columns and "severity" in columns:
            defaults = {
                "Critical": settings.sla_critical_minutes,
                "High": settings.sla_high_minutes,
                "Medium": settings.sla_medium_minutes,
                "Low": settings.sla_low_minutes,
            }
            rows = conn.execute(text(
                "SELECT id, severity, created_at FROM complaints WHERE sla_deadline IS NULL AND created_at IS NOT NULL"
            )).fetchall()
            for row_id, severity, raw_created in rows:
                if isinstance(raw_created, str):
                    try:
                        created_dt = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
                    except ValueError:
                        continue
                elif isinstance(raw_created, datetime):
                    created_dt = raw_created
                else:
                    continue
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
                else:
                    created_dt = created_dt.astimezone(timezone.utc)
                deadline_dt = created_dt + timedelta(minutes=int(defaults.get(severity, defaults["Medium"])))
                if conn.dialect.name == "sqlite":
                    deadline_val: datetime | str = deadline_dt.replace(tzinfo=None).isoformat(sep=" ")
                else:
                    deadline_val = deadline_dt
                conn.execute(
                    text("UPDATE complaints SET sla_deadline = :deadline WHERE id = :row_id"),
                    {"deadline": deadline_val, "row_id": row_id},
                )


def migrate_incident_grouping_schema(connection=None) -> None:
    """Add incident grouping tables and complaint foreign key without modifying existing rows."""
    from app.models import ComplaintDuplicateSuggestion, IncidentGroup

    with _conn_ctx(connection) as conn:
        IncidentGroup.__table__.create(bind=conn, checkfirst=True)
        ComplaintDuplicateSuggestion.__table__.create(bind=conn, checkfirst=True)
        columns = {column["name"] for column in inspect(conn).get_columns("complaints")}
        if "incident_group_id" not in columns:
            _add_column_ddl(conn, "complaints", "incident_group_id", "INTEGER REFERENCES incident_groups(id)")
        indexes = {index["name"] for index in inspect(conn).get_indexes("complaints")}
        if "ix_complaints_incident_group_id" not in indexes:
            _create_index_ddl(conn, "ix_complaints_incident_group_id", "complaints", "incident_group_id")


def migrate_verified_resolution_schema(connection=None) -> None:
    """Add verified resolution columns and history table without touching existing records."""
    from app.models import ComplaintResolutionRecord

    with _conn_ctx(connection) as conn:
        ComplaintResolutionRecord.__table__.create(bind=conn, checkfirst=True)
        inspector = inspect(conn)
        complaint_columns = {column["name"] for column in inspector.get_columns("complaints")}
        attachment_columns = {column["name"] for column in inspector.get_columns("complaint_attachments")}
        timestamp_type = "TIMESTAMP WITH TIME ZONE" if conn.dialect.name == "postgresql" else "DATETIME"
        for col_name, ddl in (
            ("resolution_note", "TEXT"),
            ("resolved_by", "VARCHAR(120)"),
            ("resolved_at", timestamp_type),
            ("resolution_cycle", "INTEGER NOT NULL DEFAULT 0"),
            ("passenger_confirmation_status", "VARCHAR(30)"),
            ("passenger_confirmed_at", timestamp_type),
            ("passenger_rejection_reason", "VARCHAR(500)"),
            ("reopen_count", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col_name not in complaint_columns:
                _add_column_ddl(conn, "complaints", col_name, ddl)
        for col_name, ddl in (
            ("attachment_kind", "VARCHAR(30) NOT NULL DEFAULT 'complaint'"),
            ("uploaded_by", "VARCHAR(120)"),
            ("resolution_cycle", "INTEGER"),
        ):
            if col_name not in attachment_columns:
                _add_column_ddl(conn, "complaint_attachments", col_name, ddl)


def migrate_maintenance_schema(connection=None) -> None:
    """Create proactive maintenance action tracking table without altering existing records."""
    from app.models import MaintenanceRecommendationAction

    with _conn_ctx(connection) as conn:
        MaintenanceRecommendationAction.__table__.create(bind=conn, checkfirst=True)


def migrate_offline_idempotency_schema(connection=None) -> None:
    """Add idempotency_key column and unique index without touching existing complaint rows."""
    with _conn_ctx(connection) as conn:
        inspector = inspect(conn)
        complaint_columns = {column["name"] for column in inspector.get_columns("complaints")}
        if "idempotency_key" not in complaint_columns:
            _add_column_ddl(conn, "complaints", "idempotency_key", "VARCHAR(80)")
        indexes = {index["name"] for index in inspect(conn).get_indexes("complaints")}
        if "ux_complaints_idempotency_key" not in indexes and "ix_complaints_idempotency_key" not in indexes:
            _create_index_ddl(conn, "ux_complaints_idempotency_key", "complaints", "idempotency_key", unique=True)


def migrate_chatbot_schema(connection=None) -> None:
    """Create or extend persistent passenger chatbot conversation table without modifying existing records."""
    from app.models import ChatbotConversation

    with _conn_ctx(connection) as conn:
        ChatbotConversation.__table__.create(bind=conn, checkfirst=True)
        columns = {column["name"] for column in inspect(conn).get_columns("chatbot_conversations")}
        for col_name, ddl in (
            ("current_intent", "VARCHAR(50)"),
            ("referenced_complaint_id", "VARCHAR(40)"),
            ("recent_messages_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col_name not in columns:
                _add_column_ddl(conn, "chatbot_conversations", col_name, ddl)


def backfill_missing_status_history(db) -> int:
    """Create initial status snapshots for legacy complaints missing history rows."""
    from app.models import Complaint, ComplaintStatusHistory

    missing_history = (
        db.query(Complaint)
        .outerjoin(ComplaintStatusHistory, Complaint.id == ComplaintStatusHistory.complaint_pk)
        .filter(ComplaintStatusHistory.id.is_(None))
        .all()
    )
    if not missing_history:
        return 0
    for existing in missing_history:
        db.add(ComplaintStatusHistory(
            complaint_pk=existing.id,
            from_status=None,
            to_status=existing.status,
            actor_username="system",
            note="Current status snapshot; earlier history unavailable.",
            created_at=existing.created_at,
        ))
    db.commit()
    return len(missing_history)


def run_schema_migrations(target_engine=None) -> None:
    """Run all additive schema migrations inside one connection/transaction (no pool deadlock)."""
    import app.models  # noqa: F401 - register all ORM models on Base.metadata

    active_engine = target_engine or engine
    if active_engine is None:
        raise RuntimeError(database_config_error or "Database engine is not configured.")
    with active_engine.begin() as conn:
        with migration_lock(conn):
            Base.metadata.create_all(bind=conn)
            migrate_auth_schema(conn)
            migrate_journey_schema(conn)
            migrate_assignment_schema(conn)
            migrate_ai_prediction_schema(conn)
            migrate_hitl_correction_schema(conn)
            migrate_sla_schema(conn)
            migrate_incident_grouping_schema(conn)
            migrate_verified_resolution_schema(conn)
            migrate_maintenance_schema(conn)
            migrate_offline_idempotency_schema(conn)
            migrate_chatbot_schema(conn)
