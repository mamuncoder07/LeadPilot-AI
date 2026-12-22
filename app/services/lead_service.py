"""CRM lead ingestion, idempotency, deduplication, and query service."""

from datetime import datetime, timedelta, timezone
import hashlib
import json
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models import (
    Activity,
    AuditLog,
    BookingRequest,
    Conversation,
    ErrorQueue,
    HumanReview,
    Lead,
    WebhookEvent,
    utc_now,
)
from app.schemas import NormalizedLeadInput, WebhookIngestResponse
from app.services.actions import escalate_to_human_review
from app.services.deduplication import (
    extract_identity_candidates,
    inspect_matching_leads,
    register_lead_identities,
)
from app.services.status import LeadStatus


def _hash_payload(payload: dict[str, Any]) -> str:
    """Compute deterministic SHA-256 hash of a JSON-serializable payload."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _merge_lead_fields(lead: Lead, incoming: NormalizedLeadInput) -> list[str]:
    """Enrich an existing lead with newly provided non-null fields without overwriting valid ones."""
    updated_fields: list[str] = []

    if incoming.source not in lead.source_history:
        lead.source_history = [*lead.source_history, incoming.source]
        updated_fields.append("source_history")

    fill_if_missing_attrs = (
        "name",
        "email",
        "normalized_email",
        "phone",
        "normalized_phone",
        "instagram_username",
        "instagram_user_id",
        "company",
        "location",
        "country_code",
        "budget",
        "currency",
        "timeline",
        "is_decision_maker",
        "decision_maker_info",
    )
    for attr in fill_if_missing_attrs:
        current_val = getattr(lead, attr)
        incoming_val = getattr(incoming, attr)
        if current_val is None and incoming_val is not None:
            setattr(lead, attr, incoming_val)
            updated_fields.append(attr)

    return updated_fields


def ingest_normalized_lead(db: Session, normalized: NormalizedLeadInput) -> WebhookIngestResponse:
    """Ingest a normalized webhook payload with idempotency and cross-channel deduplication."""
    existing_event = db.scalar(
        select(WebhookEvent).where(
            WebhookEvent.source == normalized.source,
            WebhookEvent.event_id == normalized.event_id,
        )
    )
    if existing_event is not None and existing_event.lead_id is not None:
        existing_lead = db.get(Lead, existing_event.lead_id)
        if existing_lead is not None:
            return WebhookIngestResponse(
                status="duplicate_event",
                idempotent_replay=True,
                deduplicated=True,
                event_id=normalized.event_id,
                source=normalized.source,
                lead=existing_lead,
            )

    payload_hash = _hash_payload(normalized.raw_payload)
    webhook_event = WebhookEvent(
        source=normalized.source,
        event_id=normalized.event_id,
        payload_hash=payload_hash,
        raw_payload=normalized.raw_payload,
        processing_status="PROCESSING",
    )

    try:
        db.add(webhook_event)
        db.flush()
    except IntegrityError:
        db.rollback()
        existing_event = db.scalar(
            select(WebhookEvent).where(
                WebhookEvent.source == normalized.source,
                WebhookEvent.event_id == normalized.event_id,
            )
        )
        if existing_event is not None and existing_event.lead_id is not None:
            existing_lead = db.get(Lead, existing_event.lead_id)
            if existing_lead is not None:
                return WebhookIngestResponse(
                    status="duplicate_event",
                    idempotent_replay=True,
                    deduplicated=True,
                    event_id=normalized.event_id,
                    source=normalized.source,
                    lead=existing_lead,
                )
        raise

    candidates = extract_identity_candidates(normalized)
    match_result = inspect_matching_leads(db, candidates)
    identity_conflict = False

    if match_result.primary_lead is None:
        lead = Lead(
            source=normalized.source,
            source_history=[normalized.source],
            name=normalized.name,
            email=normalized.email,
            normalized_email=normalized.normalized_email,
            phone=normalized.phone,
            normalized_phone=normalized.normalized_phone,
            instagram_username=normalized.instagram_username,
            instagram_user_id=normalized.instagram_user_id,
            company=normalized.company,
            location=normalized.location,
            country_code=normalized.country_code,
            budget=normalized.budget,
            currency=normalized.currency,
            timeline=normalized.timeline,
            is_decision_maker=normalized.is_decision_maker,
            decision_maker_info=normalized.decision_maker_info,
            status=LeadStatus.NEW.value,
            opted_out=False,
        )
        db.add(lead)
        db.flush()

        register_lead_identities(db, lead, candidates, normalized.source)

        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="LEAD_CAPTURED",
                source=normalized.source,
                summary=f"New lead captured from {normalized.source} ({normalized.channel}).",
                details={"event_id": normalized.event_id, "channel": normalized.channel},
                actor="system",
            )
        )
        result_status = "created"
        deduplicated = False
    elif match_result.has_conflict:
        lead = match_result.primary_lead
        conflict_ids = [other.id for other in match_result.conflicting_leads]
        conflict_pairs = [
            {"identity_type": itype, "lead_id": lid}
            for itype, _, lid in match_result.matched_by
        ]
        escalate_to_human_review(
            db,
            lead,
            reason="Conflicting verified identities across existing leads",
            priority="high",
            notes=f"Event '{normalized.event_id}' matched multiple distinct leads: {[lead.id, *conflict_ids]}. Not auto-merged.",
            context_snapshot={
                "event_id": normalized.event_id,
                "source": normalized.source,
                "primary_lead_id": lead.id,
                "conflicting_lead_ids": conflict_ids,
                "matched_identities": conflict_pairs,
            },
        )
        for other_lead in match_result.conflicting_leads:
            db.add(
                Activity(
                    lead_id=other_lead.id,
                    activity_type="IDENTITY_CONFLICT_DETECTED",
                    source=normalized.source,
                    summary=f"Inbound event '{normalized.event_id}' matched both this lead and '{lead.id}'. Held for human review.",
                    details={"primary_lead_id": lead.id, "conflicting_lead_ids": conflict_ids},
                    actor="system",
                )
            )
        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="IDENTITY_CONFLICT_DETECTED",
                source=normalized.source,
                summary=f"Conflicting verified identities matched leads {[lead.id, *conflict_ids]}; auto-merge blocked.",
                details={"conflicting_lead_ids": conflict_ids, "event_id": normalized.event_id},
                actor="system",
            )
        )
        result_status = "conflict_flagged"
        deduplicated = True
        identity_conflict = True
    else:
        lead = match_result.primary_lead
        updated_fields = _merge_lead_fields(lead, normalized)
        register_lead_identities(db, lead, candidates, normalized.source)

        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="LEAD_MERGED",
                source=normalized.source,
                summary=f"Matched existing lead from {normalized.source} ({normalized.channel}).",
                details={
                    "event_id": normalized.event_id,
                    "channel": normalized.channel,
                    "updated_fields": updated_fields,
                },
                actor="system",
            )
        )
        result_status = "merged"
        deduplicated = True

    db.add(
        Conversation(
            lead_id=lead.id,
            channel=normalized.channel,
            direction="inbound",
            message_text=normalized.message_text,
            external_message_id=normalized.external_message_id,
            metadata_json={"source": normalized.source},
        )
    )

    webhook_event.lead_id = lead.id
    webhook_event.processing_status = "PROCESSED"

    db.commit()
    db.refresh(lead)

    return WebhookIngestResponse(
        status=result_status,
        idempotent_replay=False,
        deduplicated=deduplicated,
        identity_conflict=identity_conflict,
        event_id=normalized.event_id,
        source=normalized.source,
        lead=lead,
    )


def list_leads(
    db: Session,
    *,
    status: Optional[str] = None,
    source: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[Lead]:
    """Return CRM leads ordered by most recently updated."""
    stmt = select(Lead).order_by(Lead.updated_at.desc(), Lead.created_at.desc())
    if status:
        stmt = stmt.where(Lead.status == status)
    if source:
        stmt = stmt.where(Lead.source == source)
    stmt = stmt.offset(offset).limit(limit)
    return list(db.scalars(stmt).all())


def get_lead_by_id(db: Session, lead_id: str, include_activities: bool = False) -> Optional[Lead]:
    """Fetch a single lead by UUID, optionally eager-loading activities."""
    stmt = select(Lead).where(Lead.id == lead_id)
    if include_activities:
        stmt = stmt.options(selectinload(Lead.activities))
    return db.scalar(stmt)


def list_lead_activities(db: Session, lead_id: str) -> Optional[list[Activity]]:
    """Return chronological activities for a lead, or None if the lead does not exist."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        return None
    stmt = (
        select(Activity)
        .where(Activity.lead_id == lead_id)
        .order_by(Activity.created_at.asc(), Activity.id.asc())
    )
    return list(db.scalars(stmt).all())


def list_lead_conversations(db: Session, lead_id: str) -> Optional[list[Conversation]]:
    """Return chronological conversation messages for a lead, or None if not found."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        return None
    stmt = (
        select(Conversation)
        .where(Conversation.lead_id == lead_id)
        .order_by(Conversation.created_at.asc(), Conversation.id.asc())
    )
    return list(db.scalars(stmt).all())


def list_human_reviews(
    db: Session,
    *,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[HumanReview]:
    """List human review escalation items ordered newest first."""
    stmt = select(HumanReview).order_by(HumanReview.created_at.desc(), HumanReview.id.desc())
    if status:
        stmt = stmt.where(HumanReview.status == status)
    return list(db.scalars(stmt.offset(offset).limit(limit)).all())


def list_lead_bookings(db: Session, lead_id: str) -> Optional[list[BookingRequest]]:
    """Return simulated booking requests for a lead, or None if lead not found."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        return None
    stmt = (
        select(BookingRequest)
        .where(BookingRequest.lead_id == lead_id)
        .order_by(BookingRequest.created_at.desc(), BookingRequest.id.desc())
    )
    return list(db.scalars(stmt).all())


def list_lead_audit_logs(db: Session, lead_id: str) -> Optional[list[AuditLog]]:
    """Return chronological audit logs for a lead, or None if lead not found."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        return None
    stmt = (
        select(AuditLog)
        .where(AuditLog.lead_id == lead_id)
        .order_by(AuditLog.created_at.asc(), AuditLog.id.asc())
    )
    return list(db.scalars(stmt).all())


def list_error_queue_items(
    db: Session,
    *,
    status: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> list[ErrorQueue]:
    """List error-queue work items ordered newest first."""
    stmt = select(ErrorQueue).order_by(ErrorQueue.created_at.desc(), ErrorQueue.id.desc())
    if status:
        stmt = stmt.where(ErrorQueue.status == status)
    return list(db.scalars(stmt.offset(offset).limit(limit)).all())


def record_customer_reply(
    db: Session,
    lead_id: str,
    *,
    message: str,
    channel: Optional[str] = None,
    external_message_id: Optional[str] = None,
) -> tuple[Lead, Conversation]:
    """Persist an inbound customer reply message and activity on an existing lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"Lead '{lead_id}' not found.")

    resolved_channel = channel or ("instagram_dm" if lead.source == "instagram" else "website_reply")
    convo = Conversation(
        lead_id=lead.id,
        channel=resolved_channel,
        direction="inbound",
        message_text=message,
        external_message_id=external_message_id,
        metadata_json={"source": lead.source, "reply": True},
    )
    db.add(convo)
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="CUSTOMER_REPLIED",
            source=lead.source,
            summary="Received inbound customer reply.",
            details={"channel": resolved_channel},
            actor="customer",
        )
    )
    db.commit()
    db.refresh(lead)
    db.refresh(convo)
    return lead, convo


def is_clarification_timed_out(
    lead: Lead,
    *,
    as_of: Optional[datetime] = None,
    timeout_hours: int = 24,
) -> bool:
    """Return True if a QUALIFYING lead's clarification window has elapsed without reply."""
    if lead.status != LeadStatus.QUALIFYING.value or lead.clarification_requested_at is None:
        return False
    check_time = as_of or utc_now()
    if check_time.tzinfo is None:
        check_time = check_time.replace(tzinfo=timezone.utc)
    requested_at = lead.clarification_requested_at
    if requested_at.tzinfo is None:
        requested_at = requested_at.replace(tzinfo=timezone.utc)
    return (check_time - requested_at) >= timedelta(hours=timeout_hours)
