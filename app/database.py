from datetime import datetime, timedelta, timezone
import os

from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import get_settings

settings = get_settings()
database_url = settings.database_url
if os.getenv("VERCEL") == "1":
    if not database_url.startswith(("postgresql://", "postgres://", "postgresql+psycopg://")):
        raise RuntimeError("Vercel deployment requires a persistent PostgreSQL DATABASE_URL; SQLite is not durable in serverless functions.")
    if database_url.startswith("postgres://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgres://")
    elif database_url.startswith("postgresql://"):
        database_url = "postgresql+psycopg://" + database_url.removeprefix("postgresql://")
    engine = create_engine(database_url, pool_size=1, max_overflow=0, pool_pre_ping=True, future=True)
else:
    connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
    engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True, future=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def migrate_auth_schema() -> None:
    """Add passenger ownership without rebuilding or deleting existing complaints."""
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    if "passenger_user_id" not in columns:
        with engine.begin() as connection:
            connection.execute(text(
                "ALTER TABLE complaints ADD COLUMN passenger_user_id INTEGER "
                "REFERENCES passenger_users(id)"
            ))
    indexes = {index["name"] for index in inspect(engine).get_indexes("complaints")}
    if "ix_complaints_passenger_user_id" not in indexes:
        with engine.begin() as connection:
            connection.execute(text(
                "CREATE INDEX ix_complaints_passenger_user_id "
                "ON complaints (passenger_user_id)"
            ))


def migrate_journey_schema() -> None:
    """Add optional journey date to existing complaint records without rebuilding them."""
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    if "journey_date" not in columns:
        with engine.begin() as connection:
            connection.execute(text("ALTER TABLE complaints ADD COLUMN journey_date DATE"))


def migrate_assignment_schema() -> None:
    """Add staff routing attributes while preserving existing accounts."""
    columns = {column["name"] for column in inspect(engine).get_columns("staff_users")}
    with engine.begin() as connection:
        if "department" not in columns:
            connection.execute(text("ALTER TABLE staff_users ADD COLUMN department VARCHAR(100)"))
        if "available" not in columns:
            connection.execute(text("ALTER TABLE staff_users ADD COLUMN available BOOLEAN NOT NULL DEFAULT TRUE"))


def migrate_ai_prediction_schema() -> None:
    """Add prediction provenance fields without replacing existing complaints."""
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    additions = {
        "ai_evidence_sources": "TEXT NOT NULL DEFAULT '[]'",
        "ai_confidence_info": "TEXT NOT NULL DEFAULT '{}'",
        "manual_review_required": "BOOLEAN NOT NULL DEFAULT TRUE",
    }
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE complaints ADD COLUMN {name} {definition}"))


def migrate_hitl_correction_schema() -> None:
    """Add human-in-the-loop correction columns and backfill original predictions."""
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    timestamp_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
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
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE complaints ADD COLUMN {name} {definition}"))
        connection.execute(text(
            "UPDATE complaints "
            "SET ai_predicted_category = category, "
            "ai_predicted_subcategory = subcategory, "
            "ai_predicted_severity = severity, "
            "ai_predicted_department = department "
            "WHERE ai_predicted_category IS NULL"
        ))


def migrate_sla_schema() -> None:
    """Add SLA deadline/escalation fields and backfill existing complaints without replacing records."""
    from app.models import SLAPolicy

    SLAPolicy.__table__.create(bind=engine, checkfirst=True)
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    timestamp_type = "TIMESTAMP WITH TIME ZONE" if engine.dialect.name == "postgresql" else "DATETIME"
    additions = {
        "sla_deadline": timestamp_type,
        "sla_escalated_at": timestamp_type,
        "sla_escalation_reason": "VARCHAR(240)",
    }
    with engine.begin() as connection:
        for name, definition in additions.items():
            if name not in columns:
                connection.execute(text(f"ALTER TABLE complaints ADD COLUMN {name} {definition}"))
        indexes = {index["name"] for index in inspect(connection).get_indexes("complaints")}
        if "ix_complaints_sla_deadline" not in indexes:
            connection.execute(text("CREATE INDEX ix_complaints_sla_deadline ON complaints (sla_deadline)"))
        if "created_at" in columns and "severity" in columns:
            defaults = {
                "Critical": settings.sla_critical_minutes,
                "High": settings.sla_high_minutes,
                "Medium": settings.sla_medium_minutes,
                "Low": settings.sla_low_minutes,
            }
            rows = connection.execute(text(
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
                if engine.dialect.name == "sqlite":
                    deadline_val: datetime | str = deadline_dt.replace(tzinfo=None).isoformat(sep=" ")
                else:
                    deadline_val = deadline_dt
                connection.execute(
                    text("UPDATE complaints SET sla_deadline = :deadline WHERE id = :row_id"),
                    {"deadline": deadline_val, "row_id": row_id},
                )


def migrate_incident_grouping_schema() -> None:
    """Add incident grouping tables and complaint foreign key without modifying existing rows."""
    from app.models import ComplaintDuplicateSuggestion, IncidentGroup

    IncidentGroup.__table__.create(bind=engine, checkfirst=True)
    ComplaintDuplicateSuggestion.__table__.create(bind=engine, checkfirst=True)
    columns = {column["name"] for column in inspect(engine).get_columns("complaints")}
    with engine.begin() as connection:
        if "incident_group_id" not in columns:
            connection.execute(text(
                "ALTER TABLE complaints ADD COLUMN incident_group_id INTEGER "
                "REFERENCES incident_groups(id)"
            ))
        indexes = {index["name"] for index in inspect(connection).get_indexes("complaints")}
        if "ix_complaints_incident_group_id" not in indexes:
            connection.execute(text("CREATE INDEX ix_complaints_incident_group_id ON complaints (incident_group_id)"))


def migrate_verified_resolution_schema() -> None:
    """Add verified resolution columns and history table without touching existing records."""
    from app.models import ComplaintResolutionRecord

    ComplaintResolutionRecord.__table__.create(bind=engine, checkfirst=True)
    inspector = inspect(engine)
    complaint_columns = {column["name"] for column in inspector.get_columns("complaints")}
    attachment_columns = {column["name"] for column in inspector.get_columns("complaint_attachments")}
    with engine.begin() as connection:
        for col_name, ddl in (
            ("resolution_note", "TEXT"),
            ("resolved_by", "VARCHAR(120)"),
            ("resolved_at", "TIMESTAMP"),
            ("resolution_cycle", "INTEGER NOT NULL DEFAULT 0"),
            ("passenger_confirmation_status", "VARCHAR(30)"),
            ("passenger_confirmed_at", "TIMESTAMP"),
            ("passenger_rejection_reason", "VARCHAR(500)"),
            ("reopen_count", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if col_name not in complaint_columns:
                connection.execute(text(f"ALTER TABLE complaints ADD COLUMN {col_name} {ddl}"))
        for col_name, ddl in (
            ("attachment_kind", "VARCHAR(30) NOT NULL DEFAULT 'complaint'"),
            ("uploaded_by", "VARCHAR(120)"),
            ("resolution_cycle", "INTEGER"),
        ):
            if col_name not in attachment_columns:
                connection.execute(text(f"ALTER TABLE complaint_attachments ADD COLUMN {col_name} {ddl}"))


def migrate_maintenance_schema() -> None:
    """Create proactive maintenance action tracking table without altering existing records."""
    from app.models import MaintenanceRecommendationAction

    MaintenanceRecommendationAction.__table__.create(bind=engine, checkfirst=True)


def migrate_offline_idempotency_schema() -> None:
    """Add idempotency_key column and unique index without touching existing complaint rows."""
    inspector = inspect(engine)
    complaint_columns = {column["name"] for column in inspector.get_columns("complaints")}
    with engine.begin() as connection:
        if "idempotency_key" not in complaint_columns:
            connection.execute(text("ALTER TABLE complaints ADD COLUMN idempotency_key VARCHAR(80)"))
        indexes = {index["name"] for index in inspect(connection).get_indexes("complaints")}
        if "ux_complaints_idempotency_key" not in indexes and "ix_complaints_idempotency_key" not in indexes:
            connection.execute(text("CREATE UNIQUE INDEX ux_complaints_idempotency_key ON complaints (idempotency_key)"))


def migrate_chatbot_schema() -> None:
    """Create or extend persistent passenger chatbot conversation table without modifying existing records."""
    from app.models import ChatbotConversation

    ChatbotConversation.__table__.create(bind=engine, checkfirst=True)
    columns = {column["name"] for column in inspect(engine).get_columns("chatbot_conversations")}
    with engine.begin() as connection:
        for col_name, ddl in (
            ("current_intent", "VARCHAR(50)"),
            ("referenced_complaint_id", "VARCHAR(40)"),
            ("recent_messages_json", "TEXT NOT NULL DEFAULT '[]'"),
        ):
            if col_name not in columns:
                connection.execute(text(f"ALTER TABLE chatbot_conversations ADD COLUMN {col_name} {ddl}"))
