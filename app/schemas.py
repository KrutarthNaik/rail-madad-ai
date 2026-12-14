from datetime import date, datetime
import json
from typing import Any
from pydantic import BaseModel, ConfigDict, Field, field_validator


class ComplaintAttachmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    filename: str
    media_type: str
    content_type: str
    size_bytes: int
    attachment_kind: str = "complaint"
    uploaded_by: str | None = None
    resolution_cycle: int | None = None


class ComplaintResolutionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    cycle: int
    resolved_by: str
    resolution_note: str
    resolved_at: datetime
    confirmation_status: str
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    rejection_reason: str | None = None
    via_incident_id: str | None = None


class IncidentGroupSummaryOut(BaseModel):
    incident_id: str
    title: str
    status: str
    category: str
    department: str
    affected_passengers_count: int
    related_complaints_count: int
    related_complaint_ids: list[str] = Field(default_factory=list)


class DuplicateSuggestionOut(BaseModel):
    id: int
    complaint_id: str
    candidate_complaint_id: str
    other_complaint_id: str
    other_status: str
    other_train_number: str | None = None
    other_coach_number: str | None = None
    other_category: str
    other_subcategory: str
    similarity_score: float
    text_similarity: float
    match_reasons: list[str] = Field(default_factory=list)
    status: str
    reviewed_by: str | None = None
    reviewed_at: datetime | None = None


class ResolutionEstimateOut(BaseModel):
    status_state: str
    source: str
    source_label: str
    estimated_min_minutes: int | None = None
    estimated_median_minutes: int | None = None
    estimated_max_minutes: int | None = None
    estimated_range_display: str
    sample_count: int = 0
    min_samples_required: int = 3
    historical_p25_minutes: int | None = None
    historical_median_minutes: int | None = None
    historical_p75_minutes: int | None = None
    sla_target_minutes: int | None = None
    workload_active_count: int = 0
    workload_factor: float = 1.0
    workload_summary: str | None = None
    requires_immediate_assistance: bool = False
    immediate_assistance_guidance: str | None = None
    is_guaranteed: bool = False
    disclaimer: str


class ComplaintOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    complaint_id: str
    idempotency_key: str | None = None
    attachments: list[ComplaintAttachmentOut] = Field(default_factory=list)
    passenger_name: str | None
    train_number: str | None
    train_name: str | None
    coach_number: str | None
    seat_number: str | None
    journey_date: date | None
    journey_from: str | None
    journey_to: str | None
    description: str | None
    media_type: str
    media_filename: str | None
    transcript: str | None
    ocr_text: str | None
    extracted_metadata: str | None
    category: str
    subcategory: str
    severity: str
    priority_score: int
    department: str
    ai_predicted_category: str | None = None
    ai_predicted_subcategory: str | None = None
    ai_predicted_severity: str | None = None
    ai_predicted_department: str | None = None
    ai_confidence: float
    ai_evidence_sources: list[str] = Field(default_factory=list)
    ai_confidence_info: dict[str, Any] = Field(default_factory=dict)
    manual_review_required: bool
    ai_method: str
    ai_summary: str | None
    passenger_feedback: str | None
    feedback_sentiment: str | None
    status: str
    assigned_to: str | None
    human_reviewed: bool
    ai_corrected: bool = False
    corrected_by: str | None = None
    corrected_at: datetime | None = None
    correction_reason: str | None = None
    sla_deadline: datetime | None = None
    sla_remaining_seconds: int | None = None
    sla_overdue: bool = False
    sla_status: str = "not_set"
    sla_escalated_at: datetime | None = None
    sla_escalation_reason: str | None = None
    incident_group: IncidentGroupSummaryOut | None = None
    pending_duplicate_count: int = 0
    resolution_note: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    resolution_cycle: int = 0
    passenger_confirmation_status: str | None = None
    passenger_confirmed_at: datetime | None = None
    passenger_rejection_reason: str | None = None
    reopen_count: int = 0
    resolution_history: list[ComplaintResolutionOut] = Field(default_factory=list)
    resolution_evidence_optional_reason: str | None = None
    resolution_estimate: ResolutionEstimateOut | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("ai_evidence_sources", mode="before")
    @classmethod
    def parse_evidence_sources(cls, value):
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return []
        return value

    @field_validator("ai_confidence_info", mode="before")
    @classmethod
    def parse_confidence_info(cls, value):
        if isinstance(value, str):
            try:
                return json.loads(value)
            except json.JSONDecodeError:
                return {}
        return value


class ComplaintAnalysisOut(BaseModel):
    category: str
    subcategory: str
    severity: str
    priority_score: int
    department: str
    summary: str
    confidence: float
    confidence_info: dict[str, Any]
    evidence_sources: list[str]
    manual_review_required: bool
    transcript: str
    ocr_text: str
    vision_labels: list[str]
    processing_notes: list[str]
    ai_method: str


class ComplaintStatusHistoryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    from_status: str | None
    to_status: str
    actor_username: str
    note: str | None
    created_at: datetime


class ComplaintTrackingOut(BaseModel):
    """Minimum fields needed for passenger tracking; excludes complaint contents."""
    complaint_id: str
    category: str
    severity: str
    department: str
    status: str
    assigned_to: str | None
    progress_percent: int
    status_history: list[ComplaintStatusHistoryOut] = Field(default_factory=list)
    attachments: list[ComplaintAttachmentOut] = Field(default_factory=list)
    sla_deadline: datetime | None = None
    sla_remaining_seconds: int | None = None
    sla_overdue: bool = False
    sla_status: str = "not_set"
    sla_escalated_at: datetime | None = None
    sla_escalation_reason: str | None = None
    incident_group: IncidentGroupSummaryOut | None = None
    resolution_note: str | None = None
    resolved_by: str | None = None
    resolved_at: datetime | None = None
    resolution_cycle: int = 0
    passenger_confirmation_status: str | None = None
    passenger_confirmed_at: datetime | None = None
    passenger_rejection_reason: str | None = None
    reopen_count: int = 0
    resolution_history: list[ComplaintResolutionOut] = Field(default_factory=list)
    feedback: str | None = None
    feedback_sentiment: str | None = None
    resolution_estimate: ResolutionEstimateOut | None = None
    created_at: datetime
    updated_at: datetime


class InAppNotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    complaint_id: str
    event: str
    title: str
    message: str
    is_read: bool
    created_at: datetime


class StatusUpdate(BaseModel):
    status: str = Field(min_length=2, max_length=40)
    human_reviewed: bool = True
    propagate_to_incident: bool = True
    resolution_note: str | None = Field(default=None, max_length=2000)


class ResolutionConfirmationIn(BaseModel):
    accepted: bool
    reason: str | None = Field(default=None, max_length=500)


class PassengerReopenIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class SLAPolicyUpdate(BaseModel):
    Critical: int = Field(ge=1, le=43200)
    High: int = Field(ge=1, le=43200)
    Medium: int = Field(ge=1, le=43200)
    Low: int = Field(ge=1, le=43200)


class SLAPolicyOut(BaseModel):
    deadlines_minutes: dict[str, int]
    is_prototype_target: bool = True
    disclaimer: str


class AICorrectionIn(BaseModel):
    category: str = Field(min_length=2, max_length=80)
    subcategory: str = Field(min_length=2, max_length=100)
    severity: str = Field(pattern=r"^(Critical|High|Medium|Low)$")
    department: str = Field(min_length=2, max_length=100)
    reason: str = Field(min_length=5, max_length=500)
    confirm_critical_downgrade: bool = False


class ComplaintAICorrectionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    original_category: str
    original_subcategory: str
    original_severity: str
    original_department: str
    previous_category: str
    previous_subcategory: str
    previous_severity: str
    previous_department: str
    corrected_category: str
    corrected_subcategory: str
    corrected_severity: str
    corrected_department: str
    reason: str
    reviewer_username: str
    reviewer_role: str
    created_at: datetime


class AssignmentUpdate(BaseModel):
    assigned_to: str | None = Field(default=None, max_length=120)
    department: str = Field(min_length=2, max_length=100)


class FeedbackIn(BaseModel):
    feedback: str = Field(min_length=2, max_length=2000)


class JourneyLookupRequest(BaseModel):
    pnr: str = Field(min_length=1, max_length=32)


class JourneyLookupOut(BaseModel):
    pnr_masked: str
    available: bool
    provider: str
    is_mock: bool
    message: str
    train_number: str | None = None
    train_name: str | None = None
    journey_date: date | None = None
    coach_number: str | None = None
    seat_number: str | None = None
    journey_from: str | None = None
    journey_to: str | None = None


class ChatRequest(BaseModel):
    message: str = Field(default="", max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=64)
    action: str | None = Field(default=None, pattern=r"^(message|confirm|edit|new_complaint|cancel)$")
    train_number: str | None = None
    coach_number: str | None = None
    seat_number: str | None = None
    journey_date: str | None = None
    pnr: str | None = None
    category: str | None = None


class StaffLogin(BaseModel):
    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=300)


class PassengerRegister(BaseModel):
    email: str = Field(min_length=5, max_length=254, pattern=r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
    password: str = Field(min_length=12, max_length=300)


class PassengerLogin(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=1, max_length=300)


class StaffUserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=120, pattern=r"^[A-Za-z0-9_.@-]+$")
    password: str = Field(min_length=12, max_length=300)
    role: str = Field(default="staff", pattern=r"^(admin|staff|viewer)$")
    department: str | None = Field(default=None, max_length=100)
    available: bool = True


class StaffUserUpdate(BaseModel):
    enabled: bool | None = None
    role: str | None = Field(default=None, pattern=r"^(admin|staff|viewer)$")
    password: str | None = Field(default=None, min_length=12, max_length=300)
    department: str | None = Field(default=None, max_length=100)
    available: bool | None = None


class StaffUserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    username: str
    role: str
    enabled: bool
    department: str | None
    available: bool
    created_at: datetime


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    actor: str
    action: str
    complaint_id: str | None
    details: str
    created_at: datetime


class MaintenanceActionIn(BaseModel):
    recommendation_key: str = Field(min_length=3, max_length=160)
    status: str = Field(pattern=r"^(acknowledged|dismissed)$")
    reason: str = Field(min_length=5, max_length=500)
    window_days: int | None = Field(default=None, ge=1, le=365)


class MaintenanceActionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    recommendation_key: str
    train_number: str
    coach_number: str
    category: str
    status: str
    reason: str
    acted_by: str
    acted_at: datetime
    incident_count_at_action: int
