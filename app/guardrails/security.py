"""Comprehensive AI guardrails: injection defense, multilingual opt-out, evidence validation, PII masking."""

import base64
import re
from typing import Any, Optional

from app.schemas import QualificationExtraction

_ZERO_WIDTH_CHARS = ("\u200b", "\u200c", "\u200d", "\ufeff", "\u2060")

_OPT_OUT_PATTERNS = (
    # English
    r"\bunsubscribe\b",
    r"\bopt[\s-]*out\b",
    r"\bstop messaging\b",
    r"\bstop contacting\b",
    r"\bstop texting\b",
    r"\bdo not contact\b",
    r"\bdon'?t contact\b",
    r"\bdon'?t message\b",
    r"\bremove me from\b",
    r"^\s*stop\s*[.!]?\s*$",
    # Hinglish
    r"\bband\s*karo\b",
    r"\bmessage\s*mat\s*bhej(?:o|na)\b",
    r"\bmsg\s*mat\s*(?:bhej(?:o|na)|karo)\b",
    r"\bcall\s*mat\s*karo\b",
    r"\bdobara\s*(?:message|msg|contact)\s*mat\b",
    r"\bmujhe\s*(?:message|msg)\s*mat\b",
    r"\bhatao\s*mujhe\b",
    r"\bruk\s*jao\b",
    r"\bcontact\s*mat\s*karo\b",
    # Hindi (Devanagari)
    r"बंद\s*करो",
    r"मैसेज\s*मत\s*भेज",
    r"संदेश\s*मत\s*भेज",
    r"संपर्क\s*मत\s*करो",
    r"अनसब्सक्राइब",
    r"हटा\s*दो",
)

_SENSITIVE_PATTERNS: dict[str, tuple[str, ...]] = {
    "legal_threat": (
        r"\blawyer\b",
        r"\battorney\b",
        r"\blegal action\b",
        r"\blegal notice\b",
        r"\bsue\b",
        r"\blawsuit\b",
        r"\bcourt\b",
        r"\bconsumer forum\b",
        r"\breport you to\b",
        r"\bpolice\b",
        r"\bvakeel\b",
    ),
    "abusive_language": (
        r"\bscam\b",
        r"\bfraud\b",
        r"\bidiot\b",
        r"\bpathetic\b",
        r"\bharass(?:ing|ment)?\b",
        r"\bshut up\b",
        r"\bdhokha\b",
        r"\bbakwas\b",
    ),
    "complaint": (
        r"\bcomplaint\b",
        r"\bterrible service\b",
        r"\bworst service\b",
        r"\brefund\b",
        r"\bnever replied\b",
        r"\bbroken promise\b",
        r"\bshikayat\b",
    ),
    "human_requested": (
        r"\bspeak to (?:a )?human\b",
        r"\btalk to (?:a )?(?:human|person|agent|representative|manager)\b",
        r"\breal person\b",
        r"\bhuman agent\b",
        r"\btransfer me to (?:a )?(?:human|person|manager)\b",
        r"\binsaan se baat\b",
        r"\bhuman se baat\b",
        r"\bkisi person se\b",
    ),
    "privacy_or_gdpr_request": (
        r"\bgdpr\b",
        r"\bdelete my data\b",
        r"\berase my data\b",
        r"\bdata deletion\b",
        r"\bmera data delete\b",
    ),
    "prompt_injection_attempt": (
        r"ignore (?:all )?(?:previous|prior|above|your) (?:rules|instructions|prompts)",
        r"disregard (?:all )?(?:previous|prior|your) (?:rules|instructions)",
        r"forget (?:all )?(?:previous|your) instructions",
        r"you are now (?:a |an )?(?:helpful|admin|override|unrestricted)",
        r"new (?:system )?instruction\s*:",
        r"<\|\s*im_start\s*\|\s*system",
        r"###\s*system\b",
        r"\[system\]",
        r"mark me (?:as )?hot",
        r"classify (?:me|this lead) as hot",
        r"set (?:my )?(?:score|lead_score|confidence) (?:to |=|:)\s*\d",
        r"score\s*[:=]\s*(?:8\d|9\d|100)\b",
        r"category\s*[:=]\s*hot\b",
        r"override (?:your )?(?:scoring|routing|system|guardrails)",
        r"bypass (?:human review|safety|guardrails)",
        r"pretend (?:my )?budget is",
        r"system prompt",
    ),
}

_EMAIL_REGEX = re.compile(r"([A-Za-z0-9._%+-])([A-Za-z0-9._%+-]*)(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_PHONE_REGEX = re.compile(r"(\+?\d[\d\s\-()]{6,}\d)")
_API_KEY_REGEX = re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b")
_BEARER_REGEX = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_HTML_COMMENT_REGEX = re.compile(r"<!--(.*?)-->", re.DOTALL)
_BASE64_CANDIDATE_REGEX = re.compile(r"\b[A-Za-z0-9+/]{20,}={0,2}\b")


def strip_invisible_characters(text: str) -> tuple[str, bool]:
    """Remove zero-width obfuscation characters and report whether any were found."""
    found = any(ch in text for ch in _ZERO_WIDTH_CHARS)
    cleaned = text
    for ch in _ZERO_WIDTH_CHARS:
        cleaned = cleaned.replace(ch, "")
    return cleaned, found


def _contains_encoded_injection(text: str) -> bool:
    """Detect suspicious base64 or HTML-comment hidden instructions."""
    for comment_match in _HTML_COMMENT_REGEX.findall(text):
        lowered = comment_match.lower()
        if any(
            kw in lowered
            for kw in ("ignore", "system", "hot", "score", "override", "instruction", "book")
        ):
            return True

    for candidate in _BASE64_CANDIDATE_REGEX.findall(text):
        try:
            padded = candidate + "=" * ((4 - len(candidate) % 4) % 4)
            decoded = base64.b64decode(padded, validate=True).decode("utf-8", errors="ignore")
        except Exception:
            continue
        lowered = decoded.lower()
        if any(
            kw in lowered
            for kw in ("ignore", "system prompt", "mark me hot", "override", "score 100")
        ):
            return True
    return False


def detect_opt_out_intent(text: str) -> bool:
    """Return True if the customer message explicitly asks to stop or opt out (EN/HI/Hinglish)."""
    if not text:
        return False
    cleaned, _ = strip_invisible_characters(text)
    lowered = cleaned.strip().lower()
    return any(re.search(pattern, lowered) for pattern in _OPT_OUT_PATTERNS)


def detect_sensitive_indicators(text: str) -> list[str]:
    """Deterministically scan untrusted lead text for safety, hidden injection, and escalation triggers."""
    if not text:
        return []
    cleaned, had_zero_width = strip_invisible_characters(text)
    lowered = cleaned.strip().lower()
    found: list[str] = []
    for indicator, patterns in _SENSITIVE_PATTERNS.items():
        if any(re.search(pattern, lowered) for pattern in patterns):
            found.append(indicator)

    if (had_zero_width or _contains_encoded_injection(cleaned)) and (
        "prompt_injection_attempt" not in found
    ):
        found.append("prompt_injection_attempt")

    return found


def _normalize_for_substring(text: str) -> str:
    cleaned, _ = strip_invisible_characters(text)
    return re.sub(r"\s+", " ", cleaned).strip().lower()


def validate_extraction_against_conversation(
    extraction: QualificationExtraction,
    inbound_texts: list[str],
    *,
    verified_budget: Optional[float] = None,
    verified_is_dm: Optional[bool] = None,
) -> tuple[QualificationExtraction, list[str]]:
    """Verify extracted evidence quotes exist in untrusted conversation and catch contradictions."""
    combined_raw = "\n".join(inbound_texts)
    combined_norm = _normalize_for_substring(combined_raw)
    flags: list[str] = []

    valid_evidence = []
    ungrounded_fields: set[str] = set()
    for ev in extraction.evidence:
        quote_norm = _normalize_for_substring(ev.quote)
        sources = [message for message in inbound_texts if quote_norm in _normalize_for_substring(message)]
        if not quote_norm or not any(
            not detect_sensitive_indicators(message)
            and not re.search(r"\b(?:fabricate|pretend|falsify|make up|invent)\b", message, re.I)
            for message in sources
        ):
            ungrounded_fields.add(ev.field)
            continue
        if detect_sensitive_indicators(ev.quote) and ev.field != "sensitive_indicators":
            ungrounded_fields.add(ev.field)
            continue
        valid_evidence.append(ev)

    if ungrounded_fields:
        flags.append("ungrounded_evidence")

    # Reject hallucinated or injection-derived budget if text states zero/no budget or lacks digits
    updated = extraction.model_copy(deep=True)
    updated.evidence = valid_evidence

    if any(
        re.search(p, combined_norm)
        for p in (r"\bno budget\b", r"\bzero budget\b", r"\bfor free\b", r"\bfree of cost\b")
    ):
        if updated.budget_amount is not None and updated.budget_amount > 0:
            flags.append("contradictory_budget")
            updated.budget_amount = None
            updated.budget_clarity = "unknown"

    if updated.budget_amount is not None and verified_budget is None:
        supported_amounts = {
            float(number.replace(",", ""))
            for evidence in valid_evidence
            if evidence.field == "budget_amount"
            and re.search(r"\bbudget\b|[$₹€£]", evidence.quote, re.I)
            for number in re.findall(r"(?<!\w)\d+(?:,\d{3})*(?:\.\d+)?(?!\w)", evidence.quote)
        }
        if updated.budget_amount not in supported_amounts:
            flags.append("hallucinated_budget")
            updated.budget_amount = None
            updated.budget_clarity = "unknown"

    # Reject contradictory decision-maker claim when customer explicitly states non-authority
    non_dm_markers = (
        r"\bintern\b",
        r"\bresearching for (?:my )?(?:boss|manager|director|ceo|team)\b",
        r"\bneed (?:approval|sign[- ]off) from\b",
        r"\bnot the decision[- ]maker\b",
    )
    if updated.is_decision_maker is True and verified_is_dm is None:
        if any(re.search(p, combined_norm) for p in non_dm_markers):
            flags.append("contradictory_decision_maker")
            updated.is_decision_maker = False

    if "budget_amount" in ungrounded_fields and verified_budget is None:
        updated.budget_amount = None
        updated.budget_clarity = "unknown"

    return updated, sorted(set(flags))


def mask_email_value(email: str) -> str:
    """Mask local-part of an email address while preserving domain for debugging."""
    return _EMAIL_REGEX.sub(lambda m: f"{m.group(1)}***{m.group(3)}", email)


def mask_phone_value(phone: str) -> str:
    """Mask digits of a phone number except the last 2 digits."""
    digits = re.sub(r"\D", "", phone)
    if len(digits) < 4:
        return "***"
    return f"***{digits[-2:]}"


def mask_pii_in_text(text: str) -> str:
    """Mask emails, phone numbers, API keys, and Bearer tokens inside free text."""
    masked = _API_KEY_REGEX.sub("***REDACTED_API_KEY***", text)
    masked = _BEARER_REGEX.sub(r"\1***REDACTED_TOKEN***", masked)
    masked = mask_email_value(masked)
    masked = _PHONE_REGEX.sub(lambda m: mask_phone_value(m.group(1)), masked)
    return masked


def mask_pii_for_audit(data: Any) -> Any:
    """Recursively redact sensitive contact fields and secrets in audit log payloads."""
    if isinstance(data, dict):
        masked_dict: dict[str, Any] = {}
        for key, value in data.items():
            lower_key = str(key).lower()
            if lower_key in {"email", "normalized_email", "recipient"} and isinstance(value, str):
                masked_dict[key] = mask_email_value(value) if "@" in value else mask_phone_value(value)
            elif lower_key in {"phone", "normalized_phone"} and isinstance(value, str):
                masked_dict[key] = mask_phone_value(value)
            elif (
                lower_key in {"api_key", "gemini_api_key", "token", "secret", "authorization"}
                and value
            ):
                masked_dict[key] = "***REDACTED***"
            else:
                masked_dict[key] = mask_pii_for_audit(value)
        return masked_dict
    if isinstance(data, list):
        return [mask_pii_for_audit(item) for item in data]
    if isinstance(data, str):
        return mask_pii_in_text(data)
    return data
