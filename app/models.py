from datetime import date, datetime, timezone
from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now():
    return datetime.now(timezone.utc)


class Complaint(Base):
    __tablename__ = "complaints"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True, index=True)
    passenger_user_id: Mapped[int | None] = mapped_column(ForeignKey("passenger_users.id"), nullable=True, index=True)
    passenger_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    passenger_contact: Mapped[str | None] = mapped_column(String(40), nullable=True)
    train_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    train_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    coach_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    seat_number: Mapped[str | None] = mapped_column(String(20), nullable=True)
    journey_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    journey_from: Mapped[str | None] = mapped_column(String(120), nullable=True)
    journey_to: Mapped[str | None] = mapped_column(String(120), nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str] = mapped_column(String(20), default="text")
    media_filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    media_path: Mapped[str | None] = mapped_column(String(500), nullable=True)
    transcript: Mapped[str | None] = mapped_column(Text, nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    extracted_metadata: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(80), default="Other")
    subcategory: Mapped[str] = mapped_column(String(100), default="General")
    severity: Mapped[str] = mapped_column(String(20), default="Medium")
    priority_score: Mapped[int] = mapped_column(Integer, default=50)
    department: Mapped[str] = mapped_column(String(100), default="General Helpdesk")
    ai_predicted_category: Mapped[str | None] = mapped_column(String(80), nullable=True)
    ai_predicted_subcategory: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ai_predicted_severity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    ai_predicted_department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    ai_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    ai_evidence_sources: Mapped[str] = mapped_column(Text, default="[]")
    ai_confidence_info: Mapped[str] = mapped_column(Text, default="{}")
    manual_review_required: Mapped[bool] = mapped_column(Boolean, default=True)
    ai_method: Mapped[str] = mapped_column(String(120), default="rules")
    ai_summary: Mapped[str] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="Submitted")
    assigned_to: Mapped[str | None] = mapped_column(String(120), nullable=True)
    passenger_feedback: Mapped[str | None] = mapped_column(Text, nullable=True)
    feedback_sentiment: Mapped[str | None] = mapped_column(String(20), nullable=True)
    human_reviewed: Mapped[bool] = mapped_column(Boolean, default=False)
    ai_corrected: Mapped[bool] = mapped_column(Boolean, default=False)
    corrected_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    correction_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    sla_deadline: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)
    sla_escalated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    sla_escalation_reason: Mapped[str | None] = mapped_column(String(240), nullable=True)
    incident_group_id: Mapped[int | None] = mapped_column(ForeignKey("incident_groups.id"), nullable=True, index=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_cycle: Mapped[int] = mapped_column(Integer, default=0)
    passenger_confirmation_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    passenger_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    passenger_rejection_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    attachments: Mapped[list["ComplaintAttachment"]] = relationship(back_populates="complaint", cascade="all, delete-orphan")
    resolutions: Mapped[list["ComplaintResolutionRecord"]] = relationship(
        back_populates="complaint", cascade="all, delete-orphan"
    )


class IncidentGroup(Base):
    __tablename__ = "incident_groups"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    incident_id: Mapped[str] = mapped_column(String(40), unique=True, index=True)
    primary_complaint_id: Mapped[str] = mapped_column(String(40), index=True)
    train_number_norm: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    coach_number_norm: Mapped[str | None] = mapped_column(String(30), nullable=True, index=True)
    journey_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    category: Mapped[str] = mapped_column(String(80))
    subcategory: Mapped[str] = mapped_column(String(100))
    department: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(40), default="Open")
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ComplaintDuplicateSuggestion(Base):
    __tablename__ = "complaint_duplicate_suggestions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    candidate_complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    similarity_score: Mapped[float] = mapped_column(Float)
    text_similarity: Mapped[float] = mapped_column(Float)
    match_reasons: Mapped[str] = mapped_column(Text, default="[]")
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    reviewed_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class SLAPolicy(Base):
    __tablename__ = "sla_policies"

    severity: Mapped[str] = mapped_column(String(20), primary_key=True)
    deadline_minutes: Mapped[int] = mapped_column(Integer)
    updated_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class ComplaintAICorrection(Base):
    __tablename__ = "complaint_ai_corrections"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    original_category: Mapped[str] = mapped_column(String(80))
    original_subcategory: Mapped[str] = mapped_column(String(100))
    original_severity: Mapped[str] = mapped_column(String(20))
    original_department: Mapped[str] = mapped_column(String(100))
    previous_category: Mapped[str] = mapped_column(String(80))
    previous_subcategory: Mapped[str] = mapped_column(String(100))
    previous_severity: Mapped[str] = mapped_column(String(20))
    previous_department: Mapped[str] = mapped_column(String(100))
    corrected_category: Mapped[str] = mapped_column(String(80))
    corrected_subcategory: Mapped[str] = mapped_column(String(100))
    corrected_severity: Mapped[str] = mapped_column(String(20))
    corrected_department: Mapped[str] = mapped_column(String(100))
    reason: Mapped[str] = mapped_column(String(500))
    reviewer_username: Mapped[str] = mapped_column(String(120))
    reviewer_role: Mapped[str] = mapped_column(String(20))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ComplaintAttachment(Base):
    __tablename__ = "complaint_attachments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    filename: Mapped[str] = mapped_column(String(255))
    media_type: Mapped[str] = mapped_column(String(20))
    content_type: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_path: Mapped[str] = mapped_column(String(500))
    attachment_kind: Mapped[str] = mapped_column(String(30), default="complaint")
    uploaded_by: Mapped[str | None] = mapped_column(String(120), nullable=True)
    resolution_cycle: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)

    complaint: Mapped[Complaint] = relationship(back_populates="attachments")


class ComplaintResolutionRecord(Base):
    __tablename__ = "complaint_resolution_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    cycle: Mapped[int] = mapped_column(Integer)
    resolved_by: Mapped[str] = mapped_column(String(120))
    resolution_note: Mapped[str] = mapped_column(Text)
    resolved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    confirmation_status: Mapped[str] = mapped_column(String(30), default="pending")
    confirmed_by: Mapped[str | None] = mapped_column(String(254), nullable=True)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    rejection_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    via_incident_id: Mapped[str | None] = mapped_column(String(40), nullable=True)

    complaint: Mapped[Complaint] = relationship(back_populates="resolutions")


class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    actor: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(80))
    complaint_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    details: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ComplaintAssignmentHistory(Base):
    __tablename__ = "complaint_assignment_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    from_username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    to_username: Mapped[str | None] = mapped_column(String(120), nullable=True)
    department: Mapped[str] = mapped_column(String(100))
    actor_username: Mapped[str] = mapped_column(String(120))
    action: Mapped[str] = mapped_column(String(40))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class ComplaintStatusHistory(Base):
    __tablename__ = "complaint_status_history"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    from_status: Mapped[str | None] = mapped_column(String(40), nullable=True)
    to_status: Mapped[str] = mapped_column(String(40))
    actor_username: Mapped[str] = mapped_column(String(120))
    note: Mapped[str | None] = mapped_column(String(240), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class InAppNotification(Base):
    __tablename__ = "in_app_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    recipient_type: Mapped[str] = mapped_column(String(20), index=True)
    passenger_user_id: Mapped[int | None] = mapped_column(ForeignKey("passenger_users.id", ondelete="CASCADE"), nullable=True, index=True)
    staff_username: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    complaint_pk: Mapped[int] = mapped_column(ForeignKey("complaints.id", ondelete="CASCADE"), index=True)
    complaint_id: Mapped[str] = mapped_column(String(40))
    event: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(120))
    message: Mapped[str] = mapped_column(String(300))
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)


class StaffUser(Base):
    __tablename__ = "staff_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    username: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    role: Mapped[str] = mapped_column(String(20), default="staff")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    department: Mapped[str | None] = mapped_column(String(100), nullable=True)
    available: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class PassengerUser(Base):
    __tablename__ = "passenger_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    email: Mapped[str] = mapped_column(String(254), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(300))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    auth_version: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)


class MaintenanceRecommendationAction(Base):
    __tablename__ = "maintenance_recommendation_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    recommendation_key: Mapped[str] = mapped_column(String(160), unique=True, index=True)
    train_number: Mapped[str] = mapped_column(String(40), index=True)
    coach_number: Mapped[str] = mapped_column(String(40), index=True)
    category: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(20), index=True)
    reason: Mapped[str] = mapped_column(String(500))
    acted_by: Mapped[str] = mapped_column(String(120))
    acted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    incident_count_at_action: Mapped[int] = mapped_column(Integer, default=0)


class ChatbotConversation(Base):
    __tablename__ = "chatbot_conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True)
    conversation_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    passenger_user_id: Mapped[int] = mapped_column(Integer, ForeignKey("passenger_users.id"), index=True)
    original_description: Mapped[str | None] = mapped_column(Text, nullable=True)
    category: Mapped[str] = mapped_column(String(80), default="Other")
    subcategory: Mapped[str] = mapped_column(String(100), default="General complaint")
    severity: Mapped[str] = mapped_column(String(20), default="Medium")
    priority_score: Mapped[int] = mapped_column(Integer, default=50)
    department: Mapped[str] = mapped_column(String(100), default="General Helpdesk")
    train_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    coach_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    seat_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    pnr_masked: Mapped[str | None] = mapped_column(String(20), nullable=True)
    journey_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    stage: Mapped[str] = mapped_column(String(40), default="collect_description")
    submission_status: Mapped[str] = mapped_column(String(30), default="draft")
    submitted_complaint_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    current_intent: Mapped[str | None] = mapped_column(String(50), nullable=True, default="greeting")
    referenced_complaint_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    recent_messages_json: Mapped[str] = mapped_column(Text, default="[]")
    missing_fields_json: Mapped[str] = mapped_column(Text, default="[]")
    invalid_fields_json: Mapped[str] = mapped_column(Text, default="{}")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
