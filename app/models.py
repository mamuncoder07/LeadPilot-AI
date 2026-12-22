"""SQLAlchemy ORM models for the LeadPilot AI CRM and operations store."""

from datetime import datetime, timezone
from typing import Any, Optional
import uuid

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def generate_uuid() -> str:
    """Return a string UUID4 identifier."""
    return str(uuid.uuid4())


class Lead(Base):
    """Primary CRM lead record."""

    __tablename__ = "leads"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=generate_uuid)
    source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    source_history: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)

    name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    email: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    normalized_email: Mapped[Optional[str]] = mapped_column(String(320), nullable=True, index=True)
    phone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    normalized_phone: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    instagram_username: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    instagram_user_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)

    company: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    location: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    country_code: Mapped[Optional[str]] = mapped_column(String(8), nullable=True)

    business_requirement: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    budget: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    currency: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    timeline: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_decision_maker: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    decision_maker_info: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    qualification_data: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    clarification_requested_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    clarification_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    lead_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    lead_category: Mapped[Optional[str]] = mapped_column(String(16), nullable=True, index=True)
    score_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    score_signals: Mapped[Optional[list[Any]]] = mapped_column(JSON, nullable=True)
    confidence: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    status: Mapped[str] = mapped_column(String(32), nullable=False, default="NEW", index=True)
    owner: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    opted_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    identities: Mapped[list["LeadIdentity"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    webhook_events: Mapped[list["WebhookEvent"]] = relationship(back_populates="lead")
    activities: Mapped[list["Activity"]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="Activity.created_at.asc(), Activity.id.asc()",
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="Conversation.created_at.asc(), Conversation.id.asc()",
    )
    audit_logs: Mapped[list["AuditLog"]] = relationship(back_populates="lead")
    human_reviews: Mapped[list["HumanReview"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    error_items: Mapped[list["ErrorQueue"]] = relationship(back_populates="lead")
    outbox_messages: Mapped[list["Outbox"]] = relationship(
        back_populates="lead", cascade="all, delete-orphan"
    )
    booking_requests: Mapped[list["BookingRequest"]] = relationship(
        back_populates="lead",
        cascade="all, delete-orphan",
        order_by="BookingRequest.created_at.asc(), BookingRequest.id.asc()",
    )


class LeadIdentity(Base):
    """Canonical identity tokens linked to a lead for deterministic deduplication."""

    __tablename__ = "lead_identities"
    __table_args__ = (
        UniqueConstraint("identity_type", "identity_value", name="uq_lead_identities_type_value"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    identity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    identity_value: Mapped[str] = mapped_column(String(320), nullable=False)
    raw_value: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    lead: Mapped["Lead"] = relationship(back_populates="identities")


class WebhookEvent(Base):
    """Inbound webhook registry enforcing per-source idempotency."""

    __tablename__ = "webhook_events"
    __table_args__ = (
        UniqueConstraint("source", "event_id", name="uq_webhook_events_source_event_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False)
    event_id: Mapped[str] = mapped_column(String(128), nullable=False)
    lead_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    payload_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    raw_payload: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    processing_status: Mapped[str] = mapped_column(String(32), nullable=False, default="PROCESSED")
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    lead: Mapped[Optional["Lead"]] = relationship(back_populates="webhook_events")


class Activity(Base):
    """Chronological CRM activity timeline for each lead."""

    __tablename__ = "activities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    activity_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    lead: Mapped["Lead"] = relationship(back_populates="activities")


class Conversation(Base):
    """Inbound and outbound messages associated with a lead."""

    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), nullable=False)
    message_text: Mapped[str] = mapped_column(Text, nullable=False)
    external_message_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    lead: Mapped["Lead"] = relationship(back_populates="conversations")


class AuditLog(Base):
    """Immutable decision, scoring evidence, and LLM execution audit log."""

    __tablename__ = "audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    event_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True, index=True)
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    input_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    model_output: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    scoring_evidence: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    decision: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    action_taken: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    model_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    prompt_version: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    duration_ms: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    token_usage: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    error_info: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)

    lead: Mapped[Optional["Lead"]] = relationship(back_populates="audit_logs")


class HumanReview(Base):
    """Queue of sensitive, conflicted, or low-confidence leads escalated to humans."""

    __tablename__ = "human_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    reason: Mapped[str] = mapped_column(String(128), nullable=False)
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="normal")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    assigned_to: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    context_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    lead: Mapped["Lead"] = relationship(back_populates="human_reviews")


class ErrorQueue(Base):
    """Persistent retry and dead-letter queue for recoverable and permanent failures."""

    __tablename__ = "error_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="SET NULL"), nullable=True, index=True
    )
    webhook_event_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("webhook_events.id", ondelete="SET NULL"), nullable=True
    )
    stage: Mapped[str] = mapped_column(String(64), nullable=False)
    error_type: Mapped[str] = mapped_column(String(128), nullable=False)
    error_message: Mapped[str] = mapped_column(Text, nullable=False)
    payload_snapshot: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_retryable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="OPEN")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    lead: Mapped[Optional["Lead"]] = relationship(back_populates="error_items")


class Outbox(Base):
    """Transactional outbox supporting PENDING, PROCESSING, SENT, FAILED, and CANCELLED states."""

    __tablename__ = "outbox"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    channel: Mapped[str] = mapped_column(String(32), nullable=False)
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    recipient: Mapped[Optional[str]] = mapped_column(String(320), nullable=True)
    subject: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(128), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="PENDING")
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=3)
    next_retry_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[Optional[dict[str, Any]]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    lead: Mapped["Lead"] = relationship(back_populates="outbox_messages")


class BookingRequest(Base):
    """Simulated Google Meet consultation booking requests for Hot leads."""

    __tablename__ = "booking_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    lead_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("leads.id", ondelete="CASCADE"), nullable=False, index=True
    )
    provider: Mapped[str] = mapped_column(String(64), nullable=False, default="google_meet_simulated")
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    offered_slots: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    requested_slot_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    confirmed_slot_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    confirmed_slot_label: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="SLOTS_OFFERED")
    booking_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    lead: Mapped["Lead"] = relationship(back_populates="booking_requests")
