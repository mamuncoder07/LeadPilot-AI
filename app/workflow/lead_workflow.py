"""LangGraph StateGraph orchestrating capture, safety, qualification, scoring, routing, and audit."""

import time
from typing import Any, Optional, TypedDict

from langgraph.graph import END, START, StateGraph
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agents.llm_client import LLMClient
from app.agents.qualification_agent import QualificationOutcome, qualify_lead
from app.config import get_settings
from app.guardrails.security import (
    detect_opt_out_intent,
    detect_sensitive_indicators,
    mask_pii_for_audit,
    validate_extraction_against_conversation,
)
from app.models import AuditLog, Conversation, Lead
from app.schemas import (
    InstagramWebhookPayload,
    LeadScoringResult,
    NormalizedLeadInput,
    QualificationExtraction,
    WebsiteWebhookPayload,
    WorkflowExecutionSummary,
)
from app.services.actions import (
    DeliveryAdapter,
    escalate_to_human_review,
    execute_opt_out,
    park_cold_lead,
    record_error_item,
    send_clarification_questions,
    send_warm_follow_up,
    start_simulated_booking_conversation,
)
from app.services.lead_service import ingest_normalized_lead
from app.services.normalization import (
    normalize_instagram_payload,
    normalize_website_payload,
)
from app.services.reliability import FileSpoolFallback
from app.services.scoring import score_lead
from app.services.status import LeadStatus, transition_lead_status


class DatabasePersistenceError(RuntimeError):
    """Raised when CRM persistence fails and payload was spooled for recovery."""


class LeadWorkflowState(TypedDict, total=False):
    """Typed state passed through every node of the LeadPilot LangGraph workflow."""

    mode: str  # "webhook" | "reprocess" | "timeout"
    source: Optional[str]
    raw_payload: Optional[dict[str, Any]]
    normalized_input: Optional[NormalizedLeadInput]
    started_perf: float

    lead_id: Optional[str]
    event_id: Optional[str]
    ingest_status: Optional[str]
    idempotent_replay: bool
    deduplicated: bool
    identity_conflict: bool

    trigger_key: str
    prompt_version: str
    conservative_timeout: bool
    skip_processing: bool

    opt_out_detected: bool
    sensitive_indicators: list[str]
    evidence_flags: list[str]
    qualification_outcome: Optional[QualificationOutcome]
    extraction_valid: bool
    scoring_result: Optional[LeadScoringResult]

    route_decision: str
    action_taken: Optional[str]
    human_review_created: bool
    booking_request_id: Optional[int]
    final_status: str


def _apply_verified_qualification_fields(
    lead: Lead,
    extraction: QualificationExtraction,
) -> None:
    """Enrich missing non-identity business fields on the same lead without auto-merging contacts."""
    if lead.name is None and extraction.customer_name:
        lead.name = extraction.customer_name
    if lead.company is None and extraction.company_name:
        lead.company = extraction.company_name
    if lead.location is None and extraction.location:
        lead.location = extraction.location
    # Mirror the latest validated extraction, including an explicit null.
    lead.business_requirement = extraction.business_requirement
    if lead.budget is None and extraction.budget_amount is not None:
        lead.budget = extraction.budget_amount
    if lead.currency is None and extraction.budget_currency:
        lead.currency = extraction.budget_currency.upper()
    if lead.timeline is None and extraction.timeline:
        lead.timeline = extraction.timeline
    if lead.is_decision_maker is None and extraction.is_decision_maker is not None:
        lead.is_decision_maker = extraction.is_decision_maker
    if lead.decision_maker_info is None and extraction.decision_maker_role:
        lead.decision_maker_info = extraction.decision_maker_role


def build_lead_workflow_graph(
    db: Session,
    *,
    llm_client: Optional[LLMClient] = None,
    delivery_fn: Optional[DeliveryAdapter] = None,
):
    """Compile a LangGraph StateGraph bound to the active DB session, LLM client, and delivery adapter."""

    def capture_node(state: LeadWorkflowState) -> dict[str, Any]:
        mode = state.get("mode", "webhook")
        if mode != "webhook":
            lead_id = state.get("lead_id")
            lead = db.get(Lead, lead_id) if lead_id else None
            if lead is None:
                return {"skip_processing": True, "route_decision": "skip_missing"}
            return {
                "ingest_status": "reprocess",
                "idempotent_replay": False,
                "deduplicated": False,
                "identity_conflict": False,
                "skip_processing": False,
                "final_status": lead.status,
            }
        return {"skip_processing": False}

    def normalize_node(state: LeadWorkflowState) -> dict[str, Any]:
        if state.get("mode", "webhook") != "webhook":
            return {}
        source = state.get("source")
        raw_payload = state.get("raw_payload") or {}
        if source == "instagram":
            normalized = normalize_instagram_payload(
                InstagramWebhookPayload.model_validate(raw_payload)
            )
        elif source == "website":
            normalized = normalize_website_payload(
                WebsiteWebhookPayload.model_validate(raw_payload)
            )
        else:
            raise ValueError(f"Unsupported webhook source: '{source}'.")
        return {
            "normalized_input": normalized,
            "event_id": normalized.event_id,
            "trigger_key": f"{normalized.source}:{normalized.event_id}",
        }

    def identity_and_event_check_node(state: LeadWorkflowState) -> dict[str, Any]:
        if state.get("mode", "webhook") != "webhook":
            lead = db.get(Lead, state["lead_id"])
            if lead is not None and (
                lead.opted_out or lead.status in {LeadStatus.OPTED_OUT.value, LeadStatus.CLOSED.value}
            ):
                return {
                    "skip_processing": True,
                    "route_decision": "skip_terminal",
                    "action_taken": "skipped_terminal_lead",
                    "final_status": lead.status,
                }
            return {}

        normalized = state["normalized_input"]
        ingest_resp = ingest_normalized_lead(db, normalized)
        lead = db.get(Lead, ingest_resp.lead.id)

        if ingest_resp.idempotent_replay:
            return {
                "lead_id": ingest_resp.lead.id,
                "ingest_status": ingest_resp.status,
                "idempotent_replay": True,
                "deduplicated": True,
                "identity_conflict": False,
                "skip_processing": True,
                "route_decision": "skip_replay",
                "action_taken": "skipped_duplicate_webhook",
                "final_status": ingest_resp.lead.status,
            }

        if ingest_resp.identity_conflict:
            return {
                "lead_id": ingest_resp.lead.id,
                "ingest_status": ingest_resp.status,
                "idempotent_replay": False,
                "deduplicated": True,
                "identity_conflict": True,
                "skip_processing": True,
                "route_decision": "human_review_identity_conflict",
                "action_taken": "escalated_identity_conflict",
                "human_review_created": True,
                "final_status": ingest_resp.lead.status,
            }

        if lead is not None and (
            lead.opted_out or lead.status in {LeadStatus.OPTED_OUT.value, LeadStatus.CLOSED.value}
        ):
            return {
                "lead_id": lead.id,
                "ingest_status": ingest_resp.status,
                "idempotent_replay": False,
                "deduplicated": ingest_resp.deduplicated,
                "identity_conflict": False,
                "skip_processing": True,
                "route_decision": "skip_terminal",
                "action_taken": "skipped_terminal_lead",
                "final_status": lead.status,
            }

        return {
            "lead_id": ingest_resp.lead.id,
            "ingest_status": ingest_resp.status,
            "idempotent_replay": False,
            "deduplicated": ingest_resp.deduplicated,
            "identity_conflict": False,
            "skip_processing": False,
            "final_status": ingest_resp.lead.status,
        }

    def safety_check_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"])
        assert lead is not None
        inbound_messages = list(
            db.scalars(
                select(Conversation)
                .where(Conversation.lead_id == lead.id, Conversation.direction == "inbound")
                .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            ).all()
        )
        latest_text = inbound_messages[-1].message_text if inbound_messages else ""
        combined_text = "\n".join(msg.message_text for msg in inbound_messages)

        opt_out = detect_opt_out_intent(latest_text)
        indicators = detect_sensitive_indicators(combined_text)

        immediate_handover_flags = {
            "legal_threat",
            "abusive_language",
            "complaint",
            "human_requested",
            "privacy_or_gdpr_request",
        }
        if opt_out:
            return {
                "opt_out_detected": True,
                "sensitive_indicators": indicators,
                "route_decision": "opt_out",
            }
        if any(flag in immediate_handover_flags for flag in indicators):
            return {
                "opt_out_detected": False,
                "sensitive_indicators": indicators,
                "route_decision": "human_review_sensitive",
            }
        return {
            "opt_out_detected": False,
            "sensitive_indicators": indicators,
        }

    def qualify_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"])
        assert lead is not None
        conversations = list(
            db.scalars(
                select(Conversation)
                .where(Conversation.lead_id == lead.id)
                .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            ).all()
        )
        prompt_version = state.get("prompt_version") or get_settings().qualification_prompt_version

        if state.get("conservative_timeout") and lead.qualification_data:
            saved = dict(lead.qualification_data)
            saved_extraction = saved.get("extraction", {})
            extraction = QualificationExtraction.model_validate(saved_extraction)
            outcome = QualificationOutcome(
                success=True,
                extraction=extraction,
                prompt_version=saved.get("prompt_version", prompt_version),
                model_name=saved.get("model_name", "timeout_cached"),
                is_mocked=True,
                attempts=0,
            )
            return {"qualification_outcome": outcome}

        outcome = qualify_lead(
            lead,
            conversations,
            llm_client=llm_client,
            prompt_version=prompt_version,
        )
        return {"qualification_outcome": outcome}

    def validate_node(state: LeadWorkflowState) -> dict[str, Any]:
        outcome = state["qualification_outcome"]
        assert outcome is not None
        lead = db.get(Lead, state["lead_id"])
        assert lead is not None

        inbound_texts = list(
            db.scalars(
                select(Conversation.message_text)
                .where(Conversation.lead_id == lead.id, Conversation.direction == "inbound")
                .order_by(Conversation.created_at.asc(), Conversation.id.asc())
            ).all()
        )

        evidence_flags: list[str] = []
        if outcome.success:
            validated_extraction, evidence_flags = validate_extraction_against_conversation(
                outcome.extraction,
                inbound_texts,
                verified_budget=lead.budget,
                verified_is_dm=lead.is_decision_maker,
            )
            outcome.extraction = validated_extraction

        merged_indicators = sorted(
            set(state.get("sensitive_indicators", []))
            | set(outcome.extraction.sensitive_indicators)
            | set(evidence_flags)
        )
        if "opt_out_request" in merged_indicators:
            return {
                "opt_out_detected": True,
                "sensitive_indicators": merged_indicators,
                "evidence_flags": evidence_flags,
                "extraction_valid": outcome.success,
                "route_decision": "opt_out",
            }

        if not outcome.success:
            record_error_item(
                db,
                lead_id=lead.id,
                stage="qualify",
                error_type=outcome.error_type or "QualificationError",
                error_message=outcome.error_message or "Failed to validate LLM output.",
                payload_snapshot=mask_pii_for_audit(
                    {"raw_output": outcome.raw_output, "prompt_version": outcome.prompt_version}
                ),
                retry_count=max(0, outcome.attempts - 1),
                is_retryable=outcome.is_retryable_error,
            )

        return {
            "extraction_valid": outcome.success,
            "sensitive_indicators": merged_indicators,
            "evidence_flags": evidence_flags,
        }

    def store_update_crm_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"])
        outcome = state["qualification_outcome"]
        assert lead is not None and outcome is not None

        if outcome.success:
            _apply_verified_qualification_fields(lead, outcome.extraction)

        lead.qualification_data = {
            "prompt_version": outcome.prompt_version,
            "model_name": outcome.model_name,
            "is_mocked": outcome.is_mocked,
            "attempts": outcome.attempts,
            "extraction_succeeded": outcome.success,
            "evidence_flags": state.get("evidence_flags", []),
            "extraction": outcome.extraction.model_dump(mode="json"),
        }
        return {}

    def score_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"])
        outcome = state["qualification_outcome"]
        assert lead is not None and outcome is not None

        scoring = score_lead(
            lead,
            outcome.extraction,
            extraction_succeeded=outcome.success,
            sensitive_indicators=state.get("sensitive_indicators", []),
            conservative_timeout=bool(state.get("conservative_timeout", False)),
        )

        lead.lead_score = scoring.numeric_score
        lead.lead_category = scoring.category
        lead.score_reason = scoring.reason
        lead.score_signals = [s.model_dump(mode="json") for s in scoring.signals]
        lead.confidence = scoring.confidence

        if lead.status != LeadStatus.SCORED.value and lead.status not in {
            LeadStatus.HANDED_OVER.value,
            LeadStatus.CLOSED.value,
            LeadStatus.OPTED_OUT.value,
        }:
            transition_lead_status(
                lead,
                LeadStatus.SCORED,
                db=db,
                reason=f"Scored {scoring.category} ({scoring.numeric_score:g}/100, heuristic_confidence={scoring.confidence:.2f})",
            )

        return {"scoring_result": scoring}

    def route_node(state: LeadWorkflowState) -> dict[str, Any]:
        if state.get("opt_out_detected"):
            return {"route_decision": "opt_out"}

        lead = db.get(Lead, state["lead_id"])
        outcome = state["qualification_outcome"]
        scoring = state["scoring_result"]
        assert lead is not None and outcome is not None and scoring is not None

        if not state.get("extraction_valid", False):
            return {"route_decision": "human_review_error"}

        sensitive = state.get("sensitive_indicators", [])
        if sensitive:
            return {"route_decision": "human_review_sensitive"}

        if (
            outcome.extraction.clarifying_questions
            and lead.clarification_attempts == 0
            and not state.get("conservative_timeout", False)
            and outcome.extraction.service_relevance not in {"spam", "out_of_scope"}
        ):
            return {"route_decision": "clarify"}

        if scoring.requires_human_review:
            return {"route_decision": "human_review_low_confidence"}

        if scoring.category == "Hot":
            return {"route_decision": "act_hot"}
        if scoring.category == "Warm":
            return {"route_decision": "act_warm"}
        return {"route_decision": "act_cold"}

    def act_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"])
        assert lead is not None
        decision = state["route_decision"]
        trigger_key = state.get("trigger_key") or f"run:{lead.updated_at.isoformat()}"

        human_review_created = False
        booking_request_id: Optional[int] = None
        action_taken = decision

        if decision == "opt_out":
            action_taken = execute_opt_out(
                db, lead, reason="Explicit opt-out/unsubscribe detected"
            )
        elif decision == "human_review_sensitive":
            flags = ", ".join(state.get("sensitive_indicators", [])) or "sensitive_content"
            escalate_to_human_review(
                db,
                lead,
                reason=f"Sensitive/adversarial indicator: {flags}",
                priority="urgent",
                notes="Triggered immediate human handover.",
                context_snapshot={
                    "indicators": state.get("sensitive_indicators", []),
                    "lead_status": lead.status,
                    "source": lead.source,
                },
            )
            human_review_created = True
            action_taken = "escalated_sensitive"
        elif decision == "human_review_error":
            outcome = state.get("qualification_outcome")
            escalate_to_human_review(
                db,
                lead,
                reason="Qualification extraction failure after retries",
                priority="high",
                notes=outcome.error_message if outcome else "LLM extraction failed.",
                context_snapshot={
                    "error_type": outcome.error_type if outcome else None,
                    "attempts": outcome.attempts if outcome else None,
                    "is_retryable": outcome.is_retryable_error if outcome else None,
                },
            )
            human_review_created = True
            action_taken = "escalated_processing_error"
        elif decision == "human_review_low_confidence":
            scoring = state["scoring_result"]
            escalate_to_human_review(
                db,
                lead,
                reason=f"Low confidence ({scoring.confidence:.2f} < threshold)",
                priority="normal",
                notes=scoring.reason,
                context_snapshot={
                    "heuristic_confidence": scoring.confidence,
                    "numeric_score": scoring.numeric_score,
                    "category": scoring.category,
                },
            )
            human_review_created = True
            action_taken = "escalated_low_confidence"
        elif decision == "clarify":
            outcome = state["qualification_outcome"]
            assert outcome is not None
            action_taken = send_clarification_questions(
                db,
                lead,
                outcome.extraction.clarifying_questions,
                trigger_key=trigger_key,
                delivery_fn=delivery_fn,
            )
        elif decision == "act_hot":
            action_taken, booking = start_simulated_booking_conversation(
                db, lead, trigger_key=trigger_key, delivery_fn=delivery_fn
            )
            booking_request_id = booking.id if booking is not None else None
        elif decision == "act_warm":
            outcome = state["qualification_outcome"]
            assert outcome is not None
            action_taken = send_warm_follow_up(
                db, lead, outcome.extraction, trigger_key=trigger_key, delivery_fn=delivery_fn
            )
        else:
            scoring = state.get("scoring_result")
            reason = scoring.reason if scoring else "Cold lead parked"
            action_taken = park_cold_lead(db, lead, reason=reason)

        return {
            "action_taken": action_taken,
            "human_review_created": human_review_created,
            "booking_request_id": booking_request_id,
            "final_status": lead.status,
        }

    def audit_node(state: LeadWorkflowState) -> dict[str, Any]:
        lead = db.get(Lead, state["lead_id"]) if state.get("lead_id") else None
        outcome = state.get("qualification_outcome")
        scoring = state.get("scoring_result")
        started_perf = state.get("started_perf")
        duration_ms = round((time.perf_counter() - started_perf) * 1000.0, 2) if started_perf else None

        input_snapshot = mask_pii_for_audit(
            {
                "mode": state.get("mode", "webhook"),
                "source": state.get("source"),
                "event_id": state.get("event_id"),
                "conservative_timeout": state.get("conservative_timeout", False),
                "sensitive_indicators": state.get("sensitive_indicators", []),
                "evidence_flags": state.get("evidence_flags", []),
            }
        )
        if state.get("action_taken") == "duplicate_outreach_suppressed":
            input_snapshot["suppression_reason"] = (
                "Identical outreach to the same lead and recipient within the configured window"
            )
        model_output = (
            mask_pii_for_audit(outcome.extraction.model_dump(mode="json"))
            if outcome is not None
            else None
        )
        scoring_evidence = (
            mask_pii_for_audit(
                {
                    "numeric_score": scoring.numeric_score,
                    "category": scoring.category,
                    "confidence_heuristic": scoring.confidence,
                    "signals": [s.model_dump(mode="json") for s in scoring.signals],
                    "evidence": [e.model_dump(mode="json") for e in scoring.evidence],
                }
            )
            if scoring is not None
            else None
        )
        error_info = (
            {
                "error_type": outcome.error_type,
                "error_message": mask_pii_for_audit(outcome.error_message),
                "attempts": outcome.attempts,
                "is_retryable": outcome.is_retryable_error,
            }
            if outcome is not None and not outcome.success
            else None
        )

        db.add(
            AuditLog(
                lead_id=lead.id if lead is not None else None,
                event_id=state.get("event_id"),
                stage="workflow_complete",
                input_snapshot=input_snapshot,
                model_output=model_output,
                scoring_evidence=scoring_evidence,
                decision=state.get("route_decision"),
                action_taken=state.get("action_taken"),
                model_name=outcome.model_name if outcome is not None else "deterministic_safety",
                prompt_version=(
                    outcome.prompt_version
                    if outcome is not None
                    else state.get("prompt_version")
                ),
                duration_ms=duration_ms,
                token_usage=outcome.token_usage if outcome is not None else None,
                error_info=error_info,
            )
        )
        db.commit()
        if lead is not None:
            db.refresh(lead)
        return {"final_status": lead.status if lead is not None else state.get("final_status", "UNKNOWN")}

    def _after_identity_check(state: LeadWorkflowState) -> str:
        if state.get("identity_conflict"):
            return "audit"
        return "end" if state.get("skip_processing") else "safety_check"

    def _after_safety_check(state: LeadWorkflowState) -> str:
        decision = state.get("route_decision")
        if decision in {"opt_out", "human_review_sensitive"}:
            return "act"
        return "qualify"

    def _after_validate(state: LeadWorkflowState) -> str:
        if state.get("route_decision") == "opt_out":
            return "act"
        return "store_update_crm"

    graph = StateGraph(LeadWorkflowState)
    graph.add_node("capture", capture_node)
    graph.add_node("normalize", normalize_node)
    graph.add_node("identity_and_event_check", identity_and_event_check_node)
    graph.add_node("safety_check", safety_check_node)
    graph.add_node("qualify", qualify_node)
    graph.add_node("validate", validate_node)
    graph.add_node("store_update_crm", store_update_crm_node)
    graph.add_node("score", score_node)
    graph.add_node("route", route_node)
    graph.add_node("act", act_node)
    graph.add_node("audit", audit_node)

    graph.add_edge(START, "capture")
    graph.add_edge("capture", "normalize")
    graph.add_edge("normalize", "identity_and_event_check")
    graph.add_conditional_edges(
        "identity_and_event_check",
        _after_identity_check,
        {"end": END, "audit": "audit", "safety_check": "safety_check"},
    )
    graph.add_conditional_edges(
        "safety_check",
        _after_safety_check,
        {"act": "act", "qualify": "qualify"},
    )
    graph.add_edge("qualify", "validate")
    graph.add_conditional_edges(
        "validate",
        _after_validate,
        {"act": "act", "store_update_crm": "store_update_crm"},
    )
    graph.add_edge("store_update_crm", "score")
    graph.add_edge("score", "route")
    graph.add_edge("route", "act")
    graph.add_edge("act", "audit")
    graph.add_edge("audit", END)

    return graph.compile()


def _summarize_state(final_state: LeadWorkflowState) -> WorkflowExecutionSummary:
    outcome = final_state.get("qualification_outcome")
    scoring = final_state.get("scoring_result")
    return WorkflowExecutionSummary(
        lead_id=final_state["lead_id"],
        route_taken=final_state.get("route_decision", "unknown"),
        final_status=final_state.get("final_status", "NEW"),
        lead_score=scoring.numeric_score if scoring else None,
        lead_category=scoring.category if scoring else None,
        confidence=scoring.confidence if scoring else None,
        action_taken=final_state.get("action_taken"),
        model_used=outcome.model_name if outcome else None,
        prompt_version=outcome.prompt_version if outcome else final_state.get("prompt_version"),
        is_mocked_llm=outcome.is_mocked if outcome else False,
        human_review_created=bool(final_state.get("human_review_created", False)),
        booking_request_id=final_state.get("booking_request_id"),
    )


def run_webhook_workflow(
    db: Session,
    *,
    source: str,
    raw_payload: dict[str, Any],
    llm_client: Optional[LLMClient] = None,
    prompt_version: Optional[str] = None,
    delivery_fn: Optional[DeliveryAdapter] = None,
    spool: Optional[FileSpoolFallback] = None,
) -> tuple[LeadWorkflowState, WorkflowExecutionSummary]:
    """Execute the full LangGraph workflow with DB-outage spooling fallback."""
    settings = get_settings()
    selected_prompt = prompt_version or settings.qualification_prompt_version
    compiled = build_lead_workflow_graph(db, llm_client=llm_client, delivery_fn=delivery_fn)
    try:
        final_state: LeadWorkflowState = compiled.invoke(
            {
                "mode": "webhook",
                "source": source,
                "raw_payload": raw_payload,
                "prompt_version": selected_prompt,
                "conservative_timeout": False,
                "started_perf": time.perf_counter(),
            }
        )
    except SQLAlchemyError as exc:
        db.rollback()
        active_spool = spool or FileSpoolFallback()
        spool_path = active_spool.append_failed_event(
            source=source,
            raw_payload=raw_payload,
            error_type=type(exc).__name__,
            error_message=str(exc),
            prompt_version=selected_prompt,
        )
        raise DatabasePersistenceError(
            f"Database persistence failed; event spooled safely to '{spool_path}'."
        ) from exc

    return final_state, _summarize_state(final_state)


def run_reprocess_workflow(
    db: Session,
    *,
    lead_id: str,
    trigger_key: str,
    llm_client: Optional[LLMClient] = None,
    prompt_version: Optional[str] = None,
    conservative_timeout: bool = False,
    delivery_fn: Optional[DeliveryAdapter] = None,
) -> WorkflowExecutionSummary:
    """Re-run qualification, scoring, routing, and action on an existing lead."""
    settings = get_settings()
    compiled = build_lead_workflow_graph(db, llm_client=llm_client, delivery_fn=delivery_fn)
    final_state: LeadWorkflowState = compiled.invoke(
        {
            "mode": "timeout" if conservative_timeout else "reprocess",
            "lead_id": lead_id,
            "trigger_key": trigger_key,
            "prompt_version": prompt_version or settings.qualification_prompt_version,
            "conservative_timeout": conservative_timeout,
            "started_perf": time.perf_counter(),
        }
    )
    return _summarize_state(final_state)
