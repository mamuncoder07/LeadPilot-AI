"""Contact normalization and multi-channel payload normalization utilities."""

import re
from typing import Optional

import phonenumbers
from phonenumbers import NumberParseException, PhoneNumberFormat

from app.schemas import InstagramWebhookPayload, NormalizedLeadInput, WebsiteWebhookPayload


def normalize_email(email: Optional[str]) -> Optional[str]:
    """Normalize an email address to lowercase trimmed form."""
    if not email:
        return None
    cleaned = email.strip().lower()
    return cleaned or None


def normalize_instagram_username(username: Optional[str]) -> Optional[str]:
    """Normalize an Instagram handle by trimming whitespace, leading '@', and lowercasing."""
    if not username:
        return None
    cleaned = username.strip().lstrip("@").lower()
    return cleaned or None


def normalize_phone(
    phone: Optional[str],
    country_code: Optional[str] = None,
) -> Optional[str]:
    """Normalize phone to E.164 when international prefix or explicit country is available.

    If a phone number lacks an explicit '+' prefix and no country_code is provided,
    we return None rather than guessing a country code and risking false merges.
    """
    if not phone:
        return None

    raw = phone.strip()
    if not raw:
        return None

    region: Optional[str] = None
    if country_code:
        candidate_region = country_code.strip().upper()
        if len(candidate_region) == 2 and candidate_region.isalpha():
            region = candidate_region

    if not raw.startswith("+") and region is None:
        return None

    try:
        parsed = phonenumbers.parse(raw, region)
    except NumberParseException:
        return None

    if not phonenumbers.is_possible_number(parsed) or not phonenumbers.is_valid_number(parsed):
        return None

    return phonenumbers.format_number(parsed, PhoneNumberFormat.E164)


def _clean_text(value: Optional[str]) -> Optional[str]:
    """Trim string and collapse internal excess whitespace without inventing data."""
    if value is None:
        return None
    cleaned = re.sub(r"\s+", " ", value).strip()
    return cleaned or None


def _clean_currency(currency: Optional[str]) -> Optional[str]:
    """Normalize currency codes like 'usd' -> 'USD'."""
    cleaned = _clean_text(currency)
    return cleaned.upper() if cleaned else None


def normalize_instagram_payload(payload: InstagramWebhookPayload) -> NormalizedLeadInput:
    """Convert an Instagram webhook payload into the canonical NormalizedLeadInput schema."""
    ig_username = normalize_instagram_username(payload.username)
    raw_email = str(payload.email) if payload.email else None
    country = _clean_text(payload.country_code)
    country_upper = country.upper() if country else None

    return NormalizedLeadInput(
        source="instagram",
        event_id=payload.event_id,
        raw_payload=payload.model_dump(mode="json"),
        name=_clean_text(payload.full_name),
        email=raw_email,
        normalized_email=normalize_email(raw_email),
        phone=_clean_text(payload.phone),
        normalized_phone=normalize_phone(payload.phone, country_upper),
        instagram_username=ig_username,
        instagram_user_id=_clean_text(payload.sender_id),
        company=_clean_text(payload.company),
        location=_clean_text(payload.location),
        country_code=country_upper,
        business_requirement=_clean_text(payload.message),
        budget=payload.budget,
        currency=_clean_currency(payload.currency),
        timeline=_clean_text(payload.timeline),
        is_decision_maker=payload.is_decision_maker,
        decision_maker_info=_clean_text(payload.decision_maker_info),
        message_text=payload.message.strip(),
        channel=f"instagram_{payload.event_type}",
        external_message_id=payload.event_id,
        received_at=payload.timestamp,
    )


def normalize_website_payload(payload: WebsiteWebhookPayload) -> NormalizedLeadInput:
    """Convert a website form webhook payload into the canonical NormalizedLeadInput schema."""
    raw_email = str(payload.email) if payload.email else None
    country = _clean_text(payload.country_code)
    country_upper = country.upper() if country else None

    return NormalizedLeadInput(
        source="website",
        event_id=payload.event_id,
        raw_payload=payload.model_dump(mode="json"),
        name=_clean_text(payload.name),
        email=raw_email,
        normalized_email=normalize_email(raw_email),
        phone=_clean_text(payload.phone),
        normalized_phone=normalize_phone(payload.phone, country_upper),
        instagram_username=normalize_instagram_username(payload.instagram_username),
        instagram_user_id=None,
        company=_clean_text(payload.company),
        location=_clean_text(payload.location),
        country_code=country_upper,
        business_requirement=_clean_text(payload.message),
        budget=payload.budget,
        currency=_clean_currency(payload.currency),
        timeline=_clean_text(payload.timeline),
        is_decision_maker=payload.is_decision_maker,
        decision_maker_info=_clean_text(payload.decision_maker_info),
        message_text=payload.message.strip(),
        channel="website_form",
        external_message_id=payload.event_id,
        received_at=payload.submitted_at,
    )
