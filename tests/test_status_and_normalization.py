"""Unit tests for normalization utilities and centralized lead status transitions."""

import pytest
from sqlalchemy.orm import Session

from app.models import Lead
from app.schemas import InstagramWebhookPayload, WebsiteWebhookPayload
from app.services.normalization import (
    normalize_email,
    normalize_instagram_payload,
    normalize_instagram_username,
    normalize_phone,
    normalize_website_payload,
)
from app.services.status import (
    InvalidStatusTransitionError,
    LeadStatus,
    can_send_automated_message,
    transition_lead_status,
    validate_status_transition,
)


def test_contact_normalization_rules() -> None:
    assert normalize_email("  Alice.Doe@Example.COM ") == "alice.doe@example.com"
    assert normalize_email("   ") is None
    assert normalize_instagram_username(" @Alice_Dev ") == "alice_dev"

    # E.164 normalization with explicit '+' or country code
    assert normalize_phone("+1 (415) 555-2671") == "+14155552671"
    assert normalize_phone("98201 12345", country_code="IN") == "+919820112345"

    # Ambiguous local number without country_code must not guess a country
    assert normalize_phone("9820112345", country_code=None) is None
    assert normalize_phone("not-a-phone", country_code="US") is None


def test_payload_normalization_preserves_nulls_and_cleans_fields() -> None:
    ig_norm = normalize_instagram_payload(
        InstagramWebhookPayload(
            event_id="evt-ig-1",
            event_type="dm",
            username="@Founder_AI",
            full_name="  Rohan   Verma ",
            message="  Need   CRM   automation  ",
            currency="inr",
        )
    )
    assert ig_norm.source == "instagram"
    assert ig_norm.instagram_username == "founder_ai"
    assert ig_norm.name == "Rohan Verma"
    assert ig_norm.business_requirement == "Need CRM automation"
    assert ig_norm.currency == "INR"
    assert ig_norm.email is None

    web_norm = normalize_website_payload(
        WebsiteWebhookPayload(
            event_id="evt-web-1",
            email="USER@Company.IO",
            message="Interested in consultation.",
        )
    )
    assert web_norm.source == "website"
    assert web_norm.normalized_email == "user@company.io"
    assert web_norm.channel == "website_form"
    assert web_norm.phone is None


def test_valid_and_invalid_status_transitions(db_session: Session) -> None:
    lead = Lead(source="website", source_history=["website"], status=LeadStatus.NEW.value)
    db_session.add(lead)
    db_session.flush()

    # Invalid direct jump NEW -> FOLLOW_UP_SENT or NEW -> PARKED
    with pytest.raises(InvalidStatusTransitionError):
        validate_status_transition(LeadStatus.NEW, LeadStatus.FOLLOW_UP_SENT)
    with pytest.raises(InvalidStatusTransitionError):
        transition_lead_status(lead, LeadStatus.PARKED, db=db_session)

    # Valid progression: NEW -> QUALIFYING -> SCORED -> FOLLOW_UP_SENT -> CLOSED
    transition_lead_status(lead, LeadStatus.QUALIFYING, db=db_session, reason="Asking budget")
    transition_lead_status(lead, LeadStatus.SCORED, db=db_session, reason="Scored Warm")
    assert can_send_automated_message(lead) is True

    transition_lead_status(lead, LeadStatus.FOLLOW_UP_SENT, db=db_session)
    transition_lead_status(lead, LeadStatus.CLOSED, db=db_session)
    assert can_send_automated_message(lead) is False

    # CLOSED is terminal
    with pytest.raises(InvalidStatusTransitionError):
        transition_lead_status(lead, LeadStatus.QUALIFYING, db=db_session)


def test_opt_out_and_handover_guards(db_session: Session) -> None:
    lead = Lead(source="instagram", source_history=["instagram"], status=LeadStatus.NEW.value)
    db_session.add(lead)
    db_session.flush()

    # Sensitive case handover from active state
    transition_lead_status(lead, LeadStatus.HANDED_OVER, db=db_session, reason="Human requested")
    assert can_send_automated_message(lead) is False

    # Opt-out from handover is permitted and permanent
    transition_lead_status(lead, LeadStatus.OPTED_OUT, db=db_session, reason="User replied STOP")
    assert lead.opted_out is True
    assert lead.opted_out_at is not None
    assert can_send_automated_message(lead) is False

    with pytest.raises(InvalidStatusTransitionError):
        transition_lead_status(lead, LeadStatus.SCORED, db=db_session)
