"""Centralized lead status definitions and code-enforced transition validator."""

from enum import Enum
from typing import Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models import Activity, BookingRequest, Lead, utc_now


class LeadStatus(str, Enum):
    """Canonical lifecycle statuses for a CRM lead."""

    NEW = "NEW"
    QUALIFYING = "QUALIFYING"
    SCORED = "SCORED"
    FOLLOW_UP_SENT = "FOLLOW_UP_SENT"
    HANDED_OVER = "HANDED_OVER"
    PARKED = "PARKED"
    CLOSED = "CLOSED"
    OPTED_OUT = "OPTED_OUT"


ALLOWED_STATUS_TRANSITIONS: dict[LeadStatus, set[LeadStatus]] = {
    LeadStatus.NEW: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.QUALIFYING: {
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.PARKED,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.SCORED: {
        LeadStatus.QUALIFYING,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.HANDED_OVER,
        LeadStatus.PARKED,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.FOLLOW_UP_SENT: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.PARKED,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.HANDED_OVER: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.FOLLOW_UP_SENT,
        LeadStatus.PARKED,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.PARKED: {
        LeadStatus.QUALIFYING,
        LeadStatus.SCORED,
        LeadStatus.HANDED_OVER,
        LeadStatus.OPTED_OUT,
        LeadStatus.CLOSED,
    },
    LeadStatus.CLOSED: set(),
    LeadStatus.OPTED_OUT: set(),
}


class InvalidStatusTransitionError(ValueError):
    """Raised when an unsupported lead status transition is attempted."""

    def __init__(self, current_status: str, target_status: str) -> None:
        self.current_status = current_status
        self.target_status = target_status
        super().__init__(
            f"Invalid lead status transition from '{current_status}' to '{target_status}'."
        )


def _coerce_status(status: LeadStatus | str) -> LeadStatus:
    """Convert raw string or LeadStatus into a validated LeadStatus enum."""
    if isinstance(status, LeadStatus):
        return status
    try:
        return LeadStatus(status)
    except ValueError as exc:
        raise ValueError(f"Unknown lead status: '{status}'.") from exc


def validate_status_transition(
    current_status: LeadStatus | str,
    target_status: LeadStatus | str,
) -> LeadStatus:
    """Validate whether a status transition is permitted by the state machine."""
    current = _coerce_status(current_status)
    target = _coerce_status(target_status)

    if current == target:
        return target

    allowed = ALLOWED_STATUS_TRANSITIONS[current]
    if target not in allowed:
        raise InvalidStatusTransitionError(current.value, target.value)

    return target


def can_send_automated_message(lead: Lead) -> bool:
    """Return True only if the lead is eligible to receive automated messages."""
    if lead.opted_out:
        return False
    return lead.status not in {
        LeadStatus.OPTED_OUT.value,
        LeadStatus.CLOSED.value,
        LeadStatus.HANDED_OVER.value,
    }


def transition_lead_status(
    lead: Lead,
    target_status: LeadStatus | str,
    *,
    db: Optional[Session] = None,
    actor: str = "system",
    reason: Optional[str] = None,
) -> Lead:
    """Transition a lead to a valid target status and record an activity entry."""
    previous_status = lead.status
    validated_target = validate_status_transition(previous_status, target_status)

    if previous_status == validated_target.value:
        return lead

    lead.status = validated_target.value
    if validated_target == LeadStatus.OPTED_OUT:
        lead.opted_out = True
        if lead.opted_out_at is None:
            lead.opted_out_at = utc_now()

    if db is not None:
        if validated_target in {LeadStatus.OPTED_OUT, LeadStatus.HANDED_OVER}:
            db.execute(
                update(BookingRequest)
                .where(
                    BookingRequest.lead_id == lead.id,
                    BookingRequest.status.in_(["SLOTS_OFFERED", "REJECTED_UNAVAILABLE"]),
                )
                .values(status="INACTIVE")
            )
        summary = f"Status changed from {previous_status} to {validated_target.value}"
        if reason:
            summary = f"{summary} ({reason})"
        db.add(
            Activity(
                lead_id=lead.id,
                activity_type="STATUS_CHANGED",
                source=lead.source,
                summary=summary,
                details={
                    "from_status": previous_status,
                    "to_status": validated_target.value,
                    "reason": reason,
                },
                actor=actor,
            )
        )

    return lead
