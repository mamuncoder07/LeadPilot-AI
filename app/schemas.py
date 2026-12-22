"""Pydantic schemas for inbound webhooks, AI qualification, scoring, booking, and API responses."""

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _strip_empty_to_none(value: Optional[str]) -> Optional[str]:
    """Convert blank or whitespace-only strings to None."""
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


class InstagramWebhookPayload(BaseModel):
    """Inbound payload simulating an Instagram DM, comment, or lead form event."""

    event_id: str = Field(..., min_length=1, max_length=128)
    event_type: Literal["dm", "comment", "lead_form"] = "dm"
    sender_id: Optional[str] = Field(default=None, max_length=128)
    username: str = Field(..., min_length=1, max_length=128)
    full_name: Optional[str] = Field(default=None, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, max_length=64)
    country_code: Optional[str] = Field(default=None, max_length=8)
    company: Optional[str] = Field(default=None, max_length=255)
    location: Optional[str] = Field(default=None, max_length=255)
    message: str = Field(..., min_length=1)
    budget: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = Field(default=None, max_length=16)
    timeline: Optional[str] = Field(default=None, max_length=255)
    is_decision_maker: Optional[bool] = None
    decision_maker_info: Optional[str] = Field(default=None, max_length=255)
    timestamp: Optional[datetime] = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("event_id", "username", "message", mode="before")
    @classmethod
    def _require_non_blank(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Field must not be blank.")
            return stripped
        return value

    @field_validator(
        "sender_id",
        "full_name",
        "email",
        "phone",
        "country_code",
        "company",
        "location",
        "currency",
        "timeline",
        "decision_maker_info",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            return _strip_empty_to_none(value)
        return value


class WebsiteWebhookPayload(BaseModel):
    """Inbound payload simulating a website contact or quote request form submission."""

    event_id: str = Field(..., min_length=1, max_length=128)
    form_id: Optional[str] = Field(default=None, max_length=128)
    page_url: Optional[str] = Field(default=None, max_length=512)
    name: Optional[str] = Field(default=None, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, max_length=64)
    country_code: Optional[str] = Field(default=None, max_length=8)
    instagram_username: Optional[str] = Field(default=None, max_length=128)
    company: Optional[str] = Field(default=None, max_length=255)
    location: Optional[str] = Field(default=None, max_length=255)
    message: str = Field(..., min_length=1)
    budget: Optional[float] = Field(default=None, ge=0)
    currency: Optional[str] = Field(default=None, max_length=16)
    timeline: Optional[str] = Field(default=None, max_length=255)
    is_decision_maker: Optional[bool] = None
    decision_maker_info: Optional[str] = Field(default=None, max_length=255)
    submitted_at: Optional[datetime] = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("event_id", "message", mode="before")
    @classmethod
    def _require_non_blank(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Field must not be blank.")
            return stripped
        return value

    @field_validator(
        "form_id",
        "page_url",
        "name",
        "email",
        "phone",
        "country_code",
        "instagram_username",
        "company",
        "location",
        "currency",
        "timeline",
        "decision_maker_info",
        mode="before",
    )
    @classmethod
    def _blank_to_none(cls, value: Any) -> Any:
        if isinstance(value, str):
            return _strip_empty_to_none(value)
        return value


class NormalizedLeadInput(BaseModel):
    """Canonical lead representation normalized across capture channels."""

    source: Literal["instagram", "website"]
    event_id: str
    raw_payload: dict[str, Any]

    name: Optional[str] = None
    email: Optional[str] = None
    normalized_email: Optional[str] = None
    phone: Optional[str] = None
    normalized_phone: Optional[str] = None
    instagram_username: Optional[str] = None
    instagram_user_id: Optional[str] = None

    company: Optional[str] = None
    location: Optional[str] = None
    country_code: Optional[str] = None
    business_requirement: Optional[str] = None
    budget: Optional[float] = None
    currency: Optional[str] = None
    timeline: Optional[str] = None
    is_decision_maker: Optional[bool] = None
    decision_maker_info: Optional[str] = None

    message_text: str
    channel: str
    external_message_id: Optional[str] = None
    received_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# Phase 2: Qualification & Scoring Schemas
# ---------------------------------------------------------------------------

CriticalField = Literal[
    "business_requirement",
    "budget",
    "timeline",
    "decision_maker",
    "contact_info",
]

SensitiveIndicator = Literal[
    "complaint",
    "legal_threat",
    "abusive_language",
    "human_requested",
    "privacy_or_gdpr_request",
    "prompt_injection_attempt",
    "opt_out_request",
]


class FieldEvidence(BaseModel):
    """Verbatim evidence quote supporting an extracted qualification field."""

    field: str = Field(..., min_length=1, max_length=64)
    quote: str = Field(..., min_length=1, max_length=500)
    note: Optional[str] = Field(default=None, max_length=255)


class QualificationExtraction(BaseModel):
    """Strict schema validated against every LLM qualification response."""

    customer_name: Optional[str] = Field(default=None, max_length=255)
    company_name: Optional[str] = Field(default=None, max_length=255)
    location: Optional[str] = Field(default=None, max_length=255)
    email: Optional[EmailStr] = None
    phone: Optional[str] = Field(default=None, max_length=64)

    business_requirement: Optional[str] = Field(default=None, max_length=1000)
    service_relevance: Literal["high", "medium", "low", "out_of_scope", "spam", "unknown"] = (
        "unknown"
    )
    budget_amount: Optional[float] = Field(default=None, ge=0)
    budget_currency: Optional[str] = Field(default=None, max_length=16)
    budget_clarity: Literal["explicit", "range_or_approximate", "mentioned_vague", "unknown"] = (
        "unknown"
    )
    timeline: Optional[str] = Field(default=None, max_length=255)
    timeline_urgency: Literal["immediate", "near_term", "exploratory", "none_or_unknown"] = (
        "none_or_unknown"
    )
    is_decision_maker: Optional[bool] = None
    decision_maker_role: Optional[str] = Field(default=None, max_length=255)
    purchase_intent: Literal["high", "medium", "low", "none", "unknown"] = "unknown"

    missing_critical_info: list[CriticalField] = Field(default_factory=list)
    clarifying_questions: list[str] = Field(default_factory=list, max_length=2)
    sensitive_indicators: list[SensitiveIndicator] = Field(default_factory=list)
    evidence: list[FieldEvidence] = Field(default_factory=list)
    extraction_notes: Optional[str] = Field(default=None, max_length=500)

    @field_validator(
        "customer_name",
        "company_name",
        "location",
        "email",
        "phone",
        "business_requirement",
        "budget_currency",
        "timeline",
        "decision_maker_role",
        "extraction_notes",
        mode="before",
    )
    @classmethod
    def _clean_optional_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return _strip_empty_to_none(value)
        return value

    @field_validator("clarifying_questions", mode="after")
    @classmethod
    def _cap_questions(cls, questions: list[str]) -> list[str]:
        cleaned = [q.strip() for q in questions if q and q.strip()]
        return cleaned[:2]


class ScoreSignalDetail(BaseModel):
    """Per-rubric-signal breakdown for explainable lead scoring."""

    signal: str
    points: float
    max_points: float
    rationale: str


class LeadScoringResult(BaseModel):
    """Deterministic scoring output produced from validated qualification data."""

    numeric_score: float = Field(..., ge=0, le=100)
    category: Literal["Hot", "Warm", "Cold"]
    reason: str
    confidence: float = Field(..., ge=0.0, le=1.0)
    signals: list[ScoreSignalDetail]
    evidence: list[FieldEvidence] = Field(default_factory=list)
    requires_human_review: bool = False


# ---------------------------------------------------------------------------
# API Request & Response Schemas
# ---------------------------------------------------------------------------


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    app_name: str
    version: str
    environment: str
    database: str


class ActivityResponse(BaseModel):
    """Serialized CRM activity event."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: str
    activity_type: str
    source: Optional[str] = None
    summary: str
    details: Optional[dict[str, Any]] = None
    actor: str
    created_at: datetime


class ConversationResponse(BaseModel):
    """Serialized conversation message."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: str
    channel: str
    direction: str
    message_text: str
    external_message_id: Optional[str] = None
    metadata_json: Optional[dict[str, Any]] = None
    created_at: datetime


class HumanReviewResponse(BaseModel):
    """Serialized human review escalation item."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: str
    reason: str
    priority: str
    status: str
    assigned_to: Optional[str] = None
    context_snapshot: Optional[dict[str, Any]] = None
    notes: Optional[str] = None
    created_at: datetime
    resolved_at: Optional[datetime] = None


class HumanReviewResolveRequest(BaseModel):
    """Request payload to resolve a human review ticket."""

    assigned_to: Optional[str] = Field(default=None, max_length=128)
    resolution_notes: str = Field(..., min_length=1, max_length=1000)
    target_lead_status: Optional[str] = Field(default=None, max_length=32)


class AuditLogResponse(BaseModel):
    """Serialized audit log record with masked PII."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: Optional[str] = None
    event_id: Optional[str] = None
    stage: str
    input_snapshot: Optional[dict[str, Any]] = None
    model_output: Optional[dict[str, Any]] = None
    scoring_evidence: Optional[dict[str, Any]] = None
    decision: Optional[str] = None
    action_taken: Optional[str] = None
    model_name: Optional[str] = None
    prompt_version: Optional[str] = None
    duration_ms: Optional[float] = None
    token_usage: Optional[dict[str, Any]] = None
    error_info: Optional[dict[str, Any]] = None
    created_at: datetime


class ErrorQueueResponse(BaseModel):
    """Serialized persistent error-queue work item."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: Optional[str] = None
    stage: str
    error_type: str
    error_message: str
    retry_count: int
    max_retries: int
    next_retry_at: Optional[datetime] = None
    is_retryable: bool
    status: str
    created_at: datetime
    updated_at: datetime


class BookingSlotInfo(BaseModel):
    """Predefined simulated consultation time slot."""

    slot_id: str
    label: str
    start_iso: str
    timezone: str


class BookingRequestResponse(BaseModel):
    """Serialized simulated Google Meet consultation booking request."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    lead_id: str
    provider: str
    is_simulated: bool
    offered_slots: list[dict[str, Any]]
    requested_slot_id: Optional[str] = None
    confirmed_slot_id: Optional[str] = None
    confirmed_slot_label: Optional[str] = None
    timezone: str
    status: str
    booking_notes: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class LeadResponse(BaseModel):
    """Serialized CRM lead record."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    source: str
    source_history: list[str]
    name: Optional[str] = None
    email: Optional[str] = None
    phone: Optional[str] = None
    instagram_username: Optional[str] = None
    company: Optional[str] = None
    location: Optional[str] = None
    country_code: Optional[str] = None
    business_requirement: Optional[str] = None
    budget: Optional[float] = None
    currency: Optional[str] = None
    timeline: Optional[str] = None
    is_decision_maker: Optional[bool] = None
    decision_maker_info: Optional[str] = None
    qualification_data: Optional[dict[str, Any]] = None
    clarification_requested_at: Optional[datetime] = None
    clarification_attempts: int = 0
    lead_score: Optional[float] = None
    lead_category: Optional[str] = None
    score_reason: Optional[str] = None
    score_signals: Optional[list[Any]] = None
    confidence: Optional[float] = None
    status: str
    owner: Optional[str] = None
    opted_out: bool
    opted_out_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class LeadDetailResponse(LeadResponse):
    """Detailed lead record including activity timeline."""

    activities: list[ActivityResponse] = Field(default_factory=list)


class WorkflowExecutionSummary(BaseModel):
    """Summary of the LangGraph workflow outcome for a lead."""

    lead_id: str
    route_taken: str
    final_status: str
    lead_score: Optional[float] = None
    lead_category: Optional[str] = None
    confidence: Optional[float] = None
    action_taken: Optional[str] = None
    model_used: Optional[str] = None
    prompt_version: Optional[str] = None
    is_mocked_llm: bool = False
    human_review_created: bool = False
    booking_request_id: Optional[int] = None


class WebhookIngestResponse(BaseModel):
    """Response returned after ingesting a channel webhook."""

    status: Literal["created", "merged", "duplicate_event", "conflict_flagged"]
    idempotent_replay: bool
    deduplicated: bool
    identity_conflict: bool = False
    event_id: str
    source: str
    lead: LeadResponse
    workflow: Optional[WorkflowExecutionSummary] = None


class CustomerReplyRequest(BaseModel):
    """Inbound customer reply to a qualification or booking thread."""

    message: str = Field(..., min_length=1)
    channel: Optional[str] = Field(default=None, max_length=32)
    external_message_id: Optional[str] = Field(default=None, max_length=128)
    requested_slot_id: Optional[str] = Field(default=None, max_length=64)

    @field_validator("message", mode="before")
    @classmethod
    def _require_non_blank(cls, value: Any) -> Any:
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                raise ValueError("Reply message must not be blank.")
            return stripped
        return value


class ClarificationTimeoutRequest(BaseModel):
    """Request to simulate or run unanswered clarification timeout scoring."""

    as_of: Optional[datetime] = None
    timeout_hours: Optional[int] = Field(default=None, ge=1, le=720)


class BookingSlotConfirmRequest(BaseModel):
    """Explicit request to verify and confirm a preferred consultation slot."""

    slot_id: str = Field(..., min_length=1, max_length=64)
    customer_note: Optional[str] = Field(default=None, max_length=500)


class QualificationViewResponse(BaseModel):
    """Structured qualification and scoring view for a lead."""

    lead_id: str
    status: str
    lead_score: Optional[float] = None
    lead_category: Optional[str] = None
    score_reason: Optional[str] = None
    confidence: Optional[float] = None
    score_signals: Optional[list[Any]] = None
    qualification_data: Optional[dict[str, Any]] = None
    clarification_attempts: int
    clarification_requested_at: Optional[datetime] = None
