"""AI Qualification Agent with versioned prompts, schema validation, and JSON repair."""

from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any, Optional

from pydantic import ValidationError

from app.agents.llm_client import (
    GeminiLLMClient,
    LLMAuthError,
    LLMClient,
    LLMConfigurationError,
)
from app.config import get_settings
from app.models import Conversation, Lead
from app.schemas import QualificationExtraction

PROMPTS_DIR = Path(__file__).resolve().parents[2] / "prompts"


@dataclass
class QualificationOutcome:
    """Result of running the AI qualification agent on a lead."""

    success: bool
    extraction: QualificationExtraction
    prompt_version: str
    model_name: str
    is_mocked: bool
    attempts: int
    raw_output: Optional[str] = None
    error_type: Optional[str] = None
    error_message: Optional[str] = None
    is_retryable_error: bool = True
    latency_ms: float = 0.0
    token_usage: dict[str, Any] = field(default_factory=dict)


def load_prompt_template(prompt_version: str) -> str:
    """Load versioned qualification prompt text from prompts/."""
    normalized = prompt_version.strip().lower()
    if normalized not in {"v1", "v2"}:
        raise ValueError(f"Unsupported qualification prompt version: '{prompt_version}'.")
    prompt_path = PROMPTS_DIR / f"qualification_{normalized}.txt"
    template = prompt_path.read_text(encoding="utf-8")
    return template.replace("{{BUSINESS_NAME}}", get_settings().business_name)


def build_lead_input_payload(lead: Lead, conversations: list[Conversation]) -> str:
    """Assemble structured lead context and conversation history for the prompt."""
    payload = {
        "lead_id": lead.id,
        "source": lead.source,
        "source_history": lead.source_history,
        "verified_crm_fields": {
            "name": lead.name,
            "company": lead.company,
            "location": lead.location,
            "email_present": bool(lead.email),
            "phone_present": bool(lead.phone),
            "instagram_username": lead.instagram_username,
            "budget": lead.budget,
            "currency": lead.currency,
            "timeline": lead.timeline,
            "is_decision_maker": lead.is_decision_maker,
            "decision_maker_info": lead.decision_maker_info,
        },
        "messages": [
            {
                "direction": msg.direction,
                "channel": msg.channel,
                "text": msg.message_text,
            }
            for msg in conversations
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)


def _repair_json_text(raw_text: str) -> str:
    """Strip markdown fences and isolate the outermost JSON object if present."""
    cleaned = raw_text.strip()

    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        cleaned = cleaned[start : end + 1]

    # Remove trailing commas before closing braces/brackets as a lightweight structural repair.
    cleaned = re.sub(r",\s*([}\]])", r"\1", cleaned)
    return cleaned


def _build_conservative_fallback_extraction(
    lead: Lead,
    reason: str,
) -> QualificationExtraction:
    """Return a conservative schema-valid fallback when LLM extraction fails."""
    missing: list[Any] = []
    if not lead.business_requirement:
        missing.append("business_requirement")
    if lead.budget is None:
        missing.append("budget")
    if not lead.timeline:
        missing.append("timeline")
    if lead.is_decision_maker is None:
        missing.append("decision_maker")

    return QualificationExtraction(
        customer_name=lead.name,
        company_name=lead.company,
        location=lead.location,
        email=None,
        phone=None,
        business_requirement=lead.business_requirement,
        service_relevance="unknown",
        budget_amount=lead.budget,
        budget_currency=lead.currency,
        budget_clarity="explicit" if lead.budget is not None else "unknown",
        timeline=lead.timeline,
        timeline_urgency="none_or_unknown",
        is_decision_maker=lead.is_decision_maker,
        decision_maker_role=lead.decision_maker_info,
        purchase_intent="unknown",
        missing_critical_info=missing,
        clarifying_questions=[],
        sensitive_indicators=[],
        evidence=[],
        extraction_notes=f"Conservative fallback used: {reason}",
    )


def qualify_lead(
    lead: Lead,
    conversations: list[Conversation],
    *,
    llm_client: Optional[LLMClient] = None,
    prompt_version: Optional[str] = None,
    max_repair_attempts: int = 2,
) -> QualificationOutcome:
    """Run structured AI qualification with Pydantic validation, JSON repair, and retries."""
    settings = get_settings()
    selected_version = (prompt_version or settings.qualification_prompt_version).lower()
    client = llm_client or GeminiLLMClient()

    template = load_prompt_template(selected_version)
    schema_json = json.dumps(QualificationExtraction.model_json_schema(), indent=2)
    lead_input = build_lead_input_payload(lead, conversations)
    base_prompt = template.replace("{{SCHEMA_JSON}}", schema_json).replace(
        "{{LEAD_INPUT}}", lead_input
    )

    last_raw: Optional[str] = None
    last_error_type: Optional[str] = None
    last_error_msg: Optional[str] = None
    total_attempts = 1 + max(0, max_repair_attempts)
    current_prompt = base_prompt

    for attempt in range(1, total_attempts + 1):
        try:
            llm_result = client.generate_json(current_prompt)
            last_raw = llm_result.raw_text
        except (LLMAuthError, LLMConfigurationError) as exc:
            return QualificationOutcome(
                success=False,
                extraction=_build_conservative_fallback_extraction(lead, str(exc)),
                prompt_version=selected_version,
                model_name=client.model_name,
                is_mocked=client.is_mocked,
                attempts=attempt,
                raw_output=last_raw,
                error_type=type(exc).__name__,
                error_message=str(exc),
                is_retryable_error=False,
            )
        except Exception as exc:
            last_error_type = type(exc).__name__
            last_error_msg = str(exc)
            return QualificationOutcome(
                success=False,
                extraction=_build_conservative_fallback_extraction(lead, last_error_msg),
                prompt_version=selected_version,
                model_name=client.model_name,
                is_mocked=client.is_mocked,
                attempts=attempt,
                raw_output=last_raw,
                error_type=last_error_type,
                error_message=last_error_msg,
                is_retryable_error=True,
            )

        repaired_text = _repair_json_text(llm_result.raw_text)
        try:
            extraction = QualificationExtraction.model_validate_json(repaired_text)
            return QualificationOutcome(
                success=True,
                extraction=extraction,
                prompt_version=selected_version,
                model_name=llm_result.model_name,
                is_mocked=llm_result.is_mocked,
                attempts=attempt,
                raw_output=llm_result.raw_text,
                latency_ms=llm_result.latency_ms,
                token_usage=llm_result.token_usage,
            )
        except (ValidationError, ValueError) as exc:
            last_error_type = type(exc).__name__
            last_error_msg = str(exc)
            if attempt < total_attempts:
                current_prompt = (
                    f"{base_prompt}\n\n"
                    f"PREVIOUS_OUTPUT_ERROR:\n{last_error_msg}\n"
                    f"PREVIOUS_INVALID_OUTPUT:\n{llm_result.raw_text}\n\n"
                    "Return ONLY corrected valid JSON conforming strictly to the schema."
                )

    return QualificationOutcome(
        success=False,
        extraction=_build_conservative_fallback_extraction(
            lead, last_error_msg or "Schema validation failed."
        ),
        prompt_version=selected_version,
        model_name=client.model_name,
        is_mocked=client.is_mocked,
        attempts=total_attempts,
        raw_output=last_raw,
        error_type=last_error_type or "QualificationValidationError",
        error_message=last_error_msg or "Malformed LLM qualification output.",
        is_retryable_error=True,
    )
