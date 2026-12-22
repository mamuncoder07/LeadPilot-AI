"""Automated CRM actions: clarification, simulated booking, follow-up, parking, handover, opt-out."""

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import (
    Activity,
    BookingRequest,
    Conversation,
    ErrorQueue,
    HumanReview,
    Lead,
    Outbox,
    utc_now,
)
from app.schemas import QualificationExtraction
from app.services.status import (
    LeadStatus,
    can_send_automated_message,
    transition_lead_status,
)

DEFAULT_DEMO_SLOTS: list[dict[str, str]] = [
    {
        "slot_id": "slot_tue_1000_utc",
        "label": "Tuesday 10:00-10:30 UTC (15:30 IST / 05:00 EST)",
        "start_iso": "2026-12-22T10:00:00Z",
        "timezone": "UTC",
    },
    {
        "slot_id": "slot_wed_1400_utc",
        "label": "Wednesday 14:00-14:30 UTC (19:30 IST / 09:00 EST)",
        "start_iso": "2026-12-23T14:00:00Z",
        "timezone": "UTC",
    },
    {
        "slot_id": "slot_thu_1600_utc",
        "label": "Thursday 16:00-16:30 UTC (21:30 IST / 11:00 EST)",
        "start_iso": "2026-12-24T16:00:00Z",
        "timezone": "UTC",
    },
]


class DeliveryFailureError(RuntimeError):
    """Raised when simulated outbound message delivery fails."""


DeliveryAdapter = Callable[[Outbox], None]


def _default_simulated_delivery(_: Outbox) -> None:
    """Default no-op simulated delivery (marks message ready as simulated send)."""
    return None


def count_automated_messages_last_24h(
    db: Session,
    lead_id: str,
    *,
    now: Optional[datetime] = None,
) -> int:
    """Count outbound automated messages queued, processing, or sent in the last 24 hours."""
    current_time = now or utc_now()
    cutoff = current_time - timedelta(hours=24)
    stmt = (
        select(func.count())
        .select_from(Outbox)
        .where(
            Outbox.lead_id == lead_id,
            Outbox.created_at >= cutoff,
            Outbox.status.in_(["PENDING", "PROCESSING", "SENT"]),
        )
    )
    return int(db.scalar(stmt) or 0)


def _outreach_context(lead: Lead) -> str:
    """Distinguish material changes even when a template omits those fields."""
    fields = (lead.qualification_data or {}).get("extraction") or {}
    values = [
        fields.get("business_requirement", lead.business_requirement),
        fields.get("budget_amount", lead.budget),
        fields.get("budget_currency", lead.currency),
        fields.get("timeline", lead.timeline),
        fields.get("is_decision_maker", lead.is_decision_maker),
    ]
    return hashlib.sha256(json.dumps(values, default=str).encode()).hexdigest()


def _suppress_duplicate(db: Session, lead: Lead, item: Outbox) -> bool:
    """Called under the enqueue write lock or the atomic retry claim."""
    hours = get_settings().duplicate_outreach_window_hours
    if not hours:
        return False
    cutoff = utc_now() - timedelta(hours=hours)
    context = (item.metadata_json or {}).get("outreach_context")
    candidates = select(Outbox).where(
        Outbox.lead_id == lead.id,
        func.lower(Outbox.recipient) == (item.recipient or "").lower(),
        Outbox.body == item.body,
        Outbox.status == "SENT",
        func.coalesce(Outbox.sent_at, Outbox.created_at) > cutoff,
    ).order_by(Outbox.id.desc())
    for previous in db.scalars(candidates):
        prior_context = (previous.metadata_json or {}).get("outreach_context")
        if context and prior_context and context != prior_context:
            continue
        db.add(Activity(
            lead_id=lead.id, source=lead.source, actor="system",
            activity_type="DUPLICATE_OUTREACH_SUPPRESSED",
            summary=f"Identical message already sent to this recipient within {hours} hours.",
            details={"previous_outbox_id": previous.id, "window_hours": hours,
                     "action_type": item.action_type},
        ))
        db.flush()
        return True
    return False


def deliver_outbox_message(
    db: Session,
    outbox_item: Outbox,
    *,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> tuple[bool, str]:
    """Deliver a queued Outbox item after re-checking consent and handover state."""
    db.flush()
    claimed = db.execute(
        update(Outbox)
        .where(
            Outbox.id == outbox_item.id,
            Outbox.status.in_(["PENDING", "FAILED"]),
            Outbox.retry_count < Outbox.max_retries,
        )
        .values(status="PROCESSING")
    )
    if not claimed.rowcount:
        db.refresh(outbox_item)
        if outbox_item.status == "SENT":
            return True, "already_sent"
        return False, outbox_item.status.lower()

    lead = db.get(Lead, outbox_item.lead_id, populate_existing=True)
    if lead is None or not can_send_automated_message(lead):
        outbox_item.status = "CANCELLED"
        outbox_item.last_error = "Cancelled prior to delivery: lead opted out, closed, or handed over."
        db.flush()
        return False, "cancelled_by_consent_or_status"

    # A failed or delayed item may have been superseded by another event.
    if _suppress_duplicate(db, lead, outbox_item):
        outbox_item.status = "CANCELLED"
        outbox_item.last_error = "Duplicate outreach suppressed within configured window."
        db.flush()
        return False, "duplicate_outreach_suppressed"

    adapter = delivery_fn or _default_simulated_delivery
    try:
        adapter(outbox_item)
    except Exception as exc:
        now = utc_now()
        outbox_item.retry_count += 1
        outbox_item.last_error = str(exc)
        outbox_item.status = "FAILED"
        backoff_seconds = min(300, 10 * (2 ** max(0, outbox_item.retry_count - 1)))
        outbox_item.next_retry_at = now + timedelta(seconds=backoff_seconds)
        record_error_item(
            db,
            lead_id=lead.id,
            stage="delivery",
            error_type=type(exc).__name__,
            error_message=str(exc),
            payload_snapshot={
                "outbox_id": outbox_item.id,
                "action_type": outbox_item.action_type,
                "idempotency_key": outbox_item.idempotency_key,
            },
            retry_count=outbox_item.retry_count,
            max_retries=outbox_item.max_retries,
            next_retry_at=outbox_item.next_retry_at,
            is_retryable=outbox_item.retry_count < outbox_item.max_retries,
        )
        db.flush()
        return False, f"delivery_failed: {exc}"

    outbox_item.status = "SENT"
    outbox_item.sent_at = utc_now()
    outbox_item.last_error = None
    outbox_item.next_retry_at = None

    existing_convo = db.scalar(
        select(Conversation).where(
            Conversation.lead_id == lead.id,
            Conversation.direction == "outbound",
            Conversation.external_message_id == outbox_item.idempotency_key,
        )
    )
    if existing_convo is None:
        db.add(
            Conversation(
                lead_id=lead.id,
                channel=outbox_item.channel,
                direction="outbound",
                message_text=outbox_item.body,
                external_message_id=outbox_item.idempotency_key,
                metadata_json={
                    "action_type": outbox_item.action_type,
                    "simulated": True,
                    **(outbox_item.metadata_json or {}),
                },
            )
        )
    db.flush()
    return True, "sent"


def retry_outbox_message(
    db: Session,
    outbox_id: int,
    *,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> tuple[bool, str]:
    """Retry a FAILED or PENDING outbox item respecting max_retries and consent guards."""
    outbox_item = db.get(Outbox, outbox_id)
    if outbox_item is None:
        raise LookupError(f"Outbox item '{outbox_id}' not found.")
    if outbox_item.status == "CANCELLED":
        return False, "cancelled"
    if outbox_item.status == "SENT":
        return True, "already_sent"
    if outbox_item.retry_count >= outbox_item.max_retries:
        return False, "max_retries_exhausted"

    return deliver_outbox_message(db, outbox_item, delivery_fn=delivery_fn)


def _enqueue_simulated_message(
    db: Session,
    lead: Lead,
    *,
    action_type: str,
    subject: str,
    body: str,
    idempotency_key: str,
    metadata: Optional[dict[str, Any]] = None,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> tuple[bool, str]:
    """Persist Outbox record idempotently, enforce rate limits/consent, and simulate delivery."""
    if not can_send_automated_message(lead):
        return False, "blocked_by_consent_or_status"

    # SQLite ignores SELECT FOR UPDATE. Acquire its writer lock before checking
    # history; on row-locking engines this serializes writers for this lead.
    # Keep the lock through delivery and the caller's commit or rollback.
    db.flush()
    db.execute(update(Lead).where(Lead.id == lead.id).values(updated_at=Lead.updated_at))
    db.refresh(lead)
    if not can_send_automated_message(lead):
        return False, "blocked_by_consent_or_status"

    existing = db.scalar(select(Outbox).where(Outbox.idempotency_key == idempotency_key))
    if existing is not None:
        return False, "duplicate_outbox_key"

    settings = get_settings()
    sent_count = count_automated_messages_last_24h(db, lead.id)
    if sent_count >= settings.automated_messages_per_24h:
        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="RATE_LIMIT_BLOCKED",
                source=lead.source,
                summary=(
                    f"Automated message '{action_type}' blocked by 24h rate limit "
                    f"({sent_count}/{settings.automated_messages_per_24h})."
                ),
                details={"action_type": action_type, "count_24h": sent_count},
                actor="system",
            )
        )
        db.flush()
        return False, "rate_limited"

    recipient = lead.email or lead.instagram_username or lead.phone or lead.id
    channel = "instagram_dm" if lead.source == "instagram" and not lead.email else "email_simulated"

    outbox_item = Outbox(
        lead_id=lead.id,
        channel=channel,
        action_type=action_type,
        recipient=recipient,
        subject=subject,
        body=body,
        idempotency_key=idempotency_key,
        status="PENDING",
        metadata_json={"simulated": True, "outreach_context": _outreach_context(lead),
                       **(metadata or {})},
    )
    if _suppress_duplicate(db, lead, outbox_item):
        return False, "duplicate_outreach_suppressed"
    try:
        with db.begin_nested():
            db.add(outbox_item)
            db.flush()
    except IntegrityError:
        return False, "duplicate_outbox_key"

    return deliver_outbox_message(db, outbox_item, delivery_fn=delivery_fn)


def send_clarification_questions(
    db: Session,
    lead: Lead,
    questions: list[str],
    *,
    trigger_key: str,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> str:
    """Send up to 2 clarifying questions and transition lead to QUALIFYING."""
    capped_questions = [q.strip() for q in questions if q and q.strip()][:2]
    if not capped_questions:
        return "no_questions"

    greeting = f"Hi {lead.name}," if lead.name else "Hi there,"
    numbered = "\n".join(f"{idx}. {q}" for idx, q in enumerate(capped_questions, start=1))
    body = (
        f"{greeting} thanks for reaching out to {get_settings().business_name}! "
        f"To route your request to the right specialist, could you quickly clarify:\n{numbered}"
    )

    sent, outcome = _enqueue_simulated_message(
        db,
        lead,
        action_type="CLARIFICATION_REQUEST",
        subject="Quick question about your project inquiry",
        body=body,
        idempotency_key=f"{lead.id}:CLARIFICATION_REQUEST:{trigger_key}",
        metadata={"questions": capped_questions},
        delivery_fn=delivery_fn,
    )
    if not sent:
        return outcome

    lead.clarification_attempts += 1
    lead.clarification_requested_at = utc_now()
    if lead.status != LeadStatus.QUALIFYING.value:
        transition_lead_status(
            lead,
            LeadStatus.QUALIFYING,
            db=db,
            reason="Requested missing qualification details",
        )
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="CLARIFICATION_SENT",
            source=lead.source,
            summary=f"Sent {len(capped_questions)} clarifying question(s) to lead.",
            details={"questions": capped_questions},
            actor="system",
        )
    )
    return "clarification_sent"


def start_simulated_booking_conversation(
    db: Session,
    lead: Lead,
    *,
    trigger_key: str,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> tuple[str, Optional[BookingRequest]]:
    """Offer predefined simulated Google Meet consultation slots to a Hot lead."""
    if not can_send_automated_message(lead):
        return "blocked_by_consent_or_status", None

    existing_booking = db.scalar(
        select(BookingRequest)
        .where(
            BookingRequest.lead_id == lead.id,
            BookingRequest.status.in_(["SLOTS_OFFERED", "CONFIRMED"]),
        )
        .limit(1)
    )
    if existing_booking is not None:
        return "booking_already_active", existing_booking

    booking = BookingRequest(
        lead_id=lead.id,
        provider="google_meet_simulated",
        is_simulated=True,
        offered_slots=DEFAULT_DEMO_SLOTS,
        timezone="UTC",
        status="SLOTS_OFFERED",
        booking_notes="Simulated Google Meet consultation flow. No real calendar event or URL created.",
    )
    db.add(booking)
    db.flush()

    slot_lines = "\n".join(
        f"- [{slot['slot_id']}] {slot['label']}" for slot in DEFAULT_DEMO_SLOTS
    )
    greeting = f"Hi {lead.name}," if lead.name else "Hi there,"
    body = (
        f"{greeting} thank you for sharing your project details with {get_settings().business_name}. "
        "We would love to schedule a 30-minute consultation call (Simulated Google Meet).\n"
        f"Available slots (all times shown with timezone):\n{slot_lines}\n"
        "Please reply with your preferred slot_id so we can verify availability and confirm."
    )

    sent, outcome = _enqueue_simulated_message(
        db,
        lead,
        action_type="BOOKING_SLOTS_OFFER",
        subject="Consultation slot options (Simulated Google Meet)",
        body=body,
        idempotency_key=f"{lead.id}:BOOKING_SLOTS_OFFER:{trigger_key}",
        metadata={"booking_request_id": booking.id, "offered_slots": DEFAULT_DEMO_SLOTS},
        delivery_fn=delivery_fn,
    )
    if not sent:
        if outcome == "duplicate_outreach_suppressed":
            booking.status = "INACTIVE"
        return outcome, booking

    if lead.status == LeadStatus.SCORED.value:
        transition_lead_status(
            lead,
            LeadStatus.FOLLOW_UP_SENT,
            db=db,
            reason="Offered simulated Google Meet consultation slots",
        )
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="BOOKING_SLOTS_OFFERED",
            source=lead.source,
            summary="Started simulated Google Meet booking conversation with predefined slots.",
            details={"booking_request_id": booking.id, "is_simulated": True},
            actor="system",
        )
    )
    return "booking_slots_offered", booking


def confirm_booking_slot(
    db: Session,
    lead: Lead,
    slot_id: str,
    *,
    customer_note: Optional[str] = None,
) -> tuple[bool, BookingRequest, str]:
    """Verify consent, active status, and slot availability before confirming simulated booking."""
    if not can_send_automated_message(lead):
        raise PermissionError(
            f"Automated booking confirmation blocked for lead '{lead.id}' (status={lead.status}, opted_out={lead.opted_out})."
        )

    booking = db.scalar(
        select(BookingRequest)
        .where(BookingRequest.lead_id == lead.id)
        .order_by(BookingRequest.id.desc())
        .limit(1)
    )
    if booking is None:
        raise ValueError("No booking request exists for this lead.")

    if booking.status == "CONFIRMED":
        return True, booking, f"Booking already confirmed for slot '{booking.confirmed_slot_id}'."
    if booking.status == "INACTIVE":
        raise PermissionError("This consultation offer is no longer active.")

    offered_map = {slot["slot_id"]: slot for slot in booking.offered_slots}
    booking.requested_slot_id = slot_id

    if slot_id not in offered_map:
        booking.status = "REJECTED_UNAVAILABLE"
        booking.booking_notes = (
            f"Requested slot '{slot_id}' is not among predefined available slots."
        )
        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="BOOKING_SLOT_UNAVAILABLE",
                source=lead.source,
                summary=f"Requested booking slot '{slot_id}' is unavailable.",
                details={"requested_slot_id": slot_id, "available_slots": list(offered_map.keys())},
                actor="system",
            )
        )
        return False, booking, (
            f"Slot '{slot_id}' is not available. Please choose one of: {', '.join(offered_map.keys())}."
        )

    conflict = db.scalar(
        select(BookingRequest).where(
            BookingRequest.confirmed_slot_id == slot_id,
            BookingRequest.status == "CONFIRMED",
            BookingRequest.lead_id != lead.id,
        )
    )
    if conflict is not None:
        booking.status = "REJECTED_UNAVAILABLE"
        booking.booking_notes = f"Slot '{slot_id}' was already booked by another consultation."
        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="BOOKING_SLOT_CONFLICT",
                source=lead.source,
                summary=f"Requested booking slot '{slot_id}' already confirmed by another lead.",
                details={"requested_slot_id": slot_id, "conflicting_booking_id": conflict.id},
                actor="system",
            )
        )
        return False, booking, f"Slot '{slot_id}' has just been taken. Please pick another offered slot."

    selected = offered_map[slot_id]
    booking.confirmed_slot_id = selected["slot_id"]
    booking.confirmed_slot_label = selected["label"]
    booking.timezone = selected["timezone"]
    booking.status = "CONFIRMED"
    booking.booking_notes = (
        "Confirmed in simulated Google Meet scheduler (no external calendar event or live URL generated)."
        + (f" Note: {customer_note}" if customer_note else "")
    )

    confirmation_text = (
        f"[SIMULATED GOOGLE MEET CONFIRMATION] Your consultation slot is confirmed for "
        f"{selected['label']} (slot_id={selected['slot_id']}). "
        "Note: This is a simulated booking record; no external calendar invite has been created."
    )
    _enqueue_simulated_message(
        db,
        lead,
        action_type="BOOKING_CONFIRMATION",
        subject="Consultation slot confirmed (Simulated Google Meet)",
        body=confirmation_text,
        idempotency_key=f"{lead.id}:BOOKING_CONFIRMATION:{booking.id}:{slot_id}",
        metadata={"booking_request_id": booking.id, "slot_id": slot_id, "simulated": True},
    )
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="BOOKING_CONFIRMED_SIMULATED",
            source=lead.source,
            summary=f"Confirmed simulated Google Meet slot {selected['slot_id']} ({selected['label']}).",
            details={"booking_request_id": booking.id, "slot": selected, "is_simulated": True},
            actor="system",
        )
    )
    return True, booking, f"Confirmed simulated Google Meet slot: {selected['label']}."


def send_warm_follow_up(
    db: Session,
    lead: Lead,
    extraction: QualificationExtraction,
    *,
    trigger_key: str,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> str:
    """Send an approved personalized follow-up template to a Warm lead."""
    greeting = f"Hi {lead.name}," if lead.name else "Hi there,"
    req = extraction.business_requirement or "your digital/AI initiative"
    missing_prompts: list[str] = []
    if "budget" in extraction.missing_critical_info:
        missing_prompts.append("an approximate budget range")
    if "timeline" in extraction.missing_critical_info:
        missing_prompts.append("your target launch timeline")

    missing_sentence = (
        f" Whenever convenient, let us know {' and '.join(missing_prompts)} so we can tailor next steps."
        if missing_prompts
        else " Let us know if you would like to share any additional project context."
    )
    body = (
        f"{greeting} thanks for connecting with {get_settings().business_name} regarding {req}. "
        "Our team delivers scoped AI workflows, automations, and custom integrations."
        f"{missing_sentence}"
    )

    sent, outcome = _enqueue_simulated_message(
        db,
        lead,
        action_type="WARM_FOLLOW_UP",
        subject=f"Following up on your inquiry with {get_settings().business_name}",
        body=body,
        idempotency_key=f"{lead.id}:WARM_FOLLOW_UP:{trigger_key}",
        metadata={"template": "warm_followup_v1"},
        delivery_fn=delivery_fn,
    )
    if not sent:
        return outcome

    if lead.status == LeadStatus.SCORED.value:
        transition_lead_status(
            lead,
            LeadStatus.FOLLOW_UP_SENT,
            db=db,
            reason="Sent personalized Warm lead follow-up",
        )
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="WARM_FOLLOW_UP_SENT",
            source=lead.source,
            summary="Sent approved personalized Warm lead follow-up (simulated).",
            details={"template": "warm_followup_v1"},
            actor="system",
        )
    )
    return "warm_follow_up_sent"


def park_cold_lead(db: Session, lead: Lead, *, reason: str) -> str:
    """Park a Cold lead without sending unnecessary automated sales messages."""
    if lead.status != LeadStatus.PARKED.value:
        transition_lead_status(lead, LeadStatus.PARKED, db=db, reason=reason)
    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="LEAD_PARKED",
            source=lead.source,
            summary="Cold lead parked with no unnecessary automated outreach.",
            details={"reason": reason},
            actor="system",
        )
    )
    return "lead_parked"


def escalate_to_human_review(
    db: Session,
    lead: Lead,
    *,
    reason: str,
    priority: str = "high",
    notes: Optional[str] = None,
    context_snapshot: Optional[dict[str, Any]] = None,
) -> HumanReview:
    """Create a human review ticket with context and transition lead to HANDED_OVER."""
    existing = db.scalar(
        select(HumanReview)
        .where(
            HumanReview.lead_id == lead.id,
            HumanReview.status.in_(["PENDING", "IN_REVIEW"]),
            HumanReview.reason == reason,
        )
        .limit(1)
    )
    if existing is None:
        review = HumanReview(
            lead_id=lead.id,
            reason=reason,
            priority=priority,
            status="PENDING",
            assigned_to=lead.owner,
            context_snapshot=context_snapshot
            or {
                "lead_status": lead.status,
                "source": lead.source,
                "lead_category": lead.lead_category,
                "lead_score": lead.lead_score,
                "confidence": lead.confidence,
            },
            notes=notes,
        )
        db.add(review)
        db.flush()
    else:
        review = existing

    if lead.status != LeadStatus.HANDED_OVER.value and lead.status not in {
        LeadStatus.CLOSED.value,
        LeadStatus.OPTED_OUT.value,
    }:
        transition_lead_status(
            lead,
            LeadStatus.HANDED_OVER,
            db=db,
            reason=f"Escalated to human review: {reason}",
        )

    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="HUMAN_REVIEW_CREATED",
            source=lead.source,
            summary=f"Lead routed to human review ({reason}).",
            details={"human_review_id": review.id, "priority": priority},
            actor="system",
        )
    )
    return review


def resolve_human_review(
    db: Session,
    review_id: int,
    *,
    assigned_to: Optional[str] = None,
    resolution_notes: str,
    target_lead_status: Optional[str] = None,
) -> HumanReview:
    """Resolve a human review ticket safely without overriding opt-out restrictions."""
    review = db.get(HumanReview, review_id)
    if review is None:
        raise LookupError(f"HumanReview '{review_id}' not found.")

    lead = db.get(Lead, review.lead_id)
    if lead is None:
        raise LookupError(f"Lead '{review.lead_id}' not found.")

    if assigned_to:
        review.assigned_to = assigned_to
        lead.owner = assigned_to

    if target_lead_status:
        if lead.opted_out or lead.status == LeadStatus.OPTED_OUT.value:
            raise PermissionError(
                "Cannot transition an OPTED_OUT lead back into active sales outreach."
            )
        transition_lead_status(
            lead,
            target_lead_status,
            db=db,
            actor=assigned_to or "human_reviewer",
            reason=f"Human review #{review.id} resolved",
        )

    review.status = "RESOLVED"
    review.notes = resolution_notes
    review.resolved_at = utc_now()

    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="HUMAN_REVIEW_RESOLVED",
            source=lead.source,
            summary=f"Human review #{review.id} resolved by {assigned_to or 'reviewer'}.",
            details={"human_review_id": review.id, "notes": resolution_notes},
            actor=assigned_to or "human_reviewer",
        )
    )
    return review


def execute_opt_out(db: Session, lead: Lead, *, reason: str) -> str:
    """Opt out a lead permanently and cancel all pending/failed outbound messages."""
    if lead.status != LeadStatus.OPTED_OUT.value:
        transition_lead_status(lead, LeadStatus.OPTED_OUT, db=db, reason=reason)
    else:
        lead.opted_out = True
        if lead.opted_out_at is None:
            lead.opted_out_at = utc_now()

    pending_outbox = db.scalars(
        select(Outbox).where(
            Outbox.lead_id == lead.id,
            Outbox.status.in_(["PENDING", "PROCESSING", "FAILED"]),
        )
    ).all()
    cancelled_count = 0
    for item in pending_outbox:
        item.status = "CANCELLED"
        item.last_error = "Cancelled due to customer opt-out."
        cancelled_count += 1

    db.add(
        Activity(
            lead_id=lead.id,
            activity_type="LEAD_OPTED_OUT",
            source=lead.source,
            summary="Lead opted out; pending automated messages cancelled.",
            details={"reason": reason, "cancelled_outbox_count": cancelled_count},
            actor="system",
        )
    )
    return "opted_out"


def record_error_item(
    db: Session,
    *,
    lead_id: Optional[str],
    stage: str,
    error_type: str,
    error_message: str,
    payload_snapshot: Optional[dict] = None,
    retry_count: int = 0,
    max_retries: int = 3,
    next_retry_at: Optional[datetime] = None,
    is_retryable: bool = True,
) -> ErrorQueue:
    """Persist a processing failure into the error_queue table."""
    item = ErrorQueue(
        lead_id=lead_id,
        stage=stage,
        error_type=error_type,
        error_message=error_message,
        payload_snapshot=payload_snapshot,
        retry_count=retry_count,
        max_retries=max_retries,
        next_retry_at=next_retry_at,
        is_retryable=is_retryable,
        status="OPEN" if is_retryable else "DEAD_LETTER",
    )
    db.add(item)
    db.flush()
    return item
