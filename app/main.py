"""FastAPI entry point for the LeadPilot AI CRM, workflow orchestration, reliability, and booking API."""

from contextlib import asynccontextmanager
from typing import Any, Optional

from fastapi import Depends, FastAPI, HTTPException, Query, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.agents.llm_client import GeminiLLMClient, LLMClient
from app.config import Settings, configure_logging, get_settings
from app.database import get_db, init_db
from app.models import BookingRequest, Lead, Outbox
from app.schemas import (
    ActivityResponse,
    AuditLogResponse,
    BookingRequestResponse,
    BookingSlotConfirmRequest,
    BookingSlotInfo,
    ClarificationTimeoutRequest,
    ConversationResponse,
    CustomerReplyRequest,
    ErrorQueueResponse,
    HealthResponse,
    HumanReviewResolveRequest,
    HumanReviewResponse,
    InstagramWebhookPayload,
    LeadDetailResponse,
    LeadResponse,
    QualificationViewResponse,
    WebsiteWebhookPayload,
    WebhookIngestResponse,
    WorkflowExecutionSummary,
)
from app.services.actions import (
    DEFAULT_DEMO_SLOTS,
    confirm_booking_slot,
    resolve_human_review,
    retry_outbox_message,
)
from app.services.lead_service import (
    get_lead_by_id,
    ingest_normalized_lead,
    is_clarification_timed_out,
    list_error_queue_items,
    list_human_reviews,
    list_lead_activities,
    list_lead_audit_logs,
    list_lead_bookings,
    list_lead_conversations,
    list_leads,
    record_customer_reply,
)
from app.services.normalization import (
    normalize_instagram_payload,
    normalize_website_payload,
)
from app.services.reliability import retry_error_queue_item
from app.services.safety import detect_opt_out_intent, detect_sensitive_indicators
from app.services.status import InvalidStatusTransitionError, can_send_automated_message
from app.workflow.lead_workflow import (
    DatabasePersistenceError,
    run_reprocess_workflow,
    run_webhook_workflow,
)

settings = get_settings()


def get_runtime_settings() -> Settings:
    """Dependency provider for application settings (overridable in tests)."""
    return get_settings()


def get_llm_client() -> LLMClient:
    """Dependency provider for the configured Gemini LLM client (overridable in tests)."""
    return GeminiLLMClient()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """Initialize logging and database tables on application startup."""
    configure_logging(settings.log_level)
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    description="Agentic AI Lead Automation CRM, Qualification, Scoring, Guardrails & Booking API",
    lifespan=lifespan,
)


@app.get("/health", response_model=HealthResponse, tags=["System"])
def health_check(
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
) -> HealthResponse:
    """Verify API readiness and database connectivity."""
    db.execute(text("SELECT 1"))
    return HealthResponse(
        status="ok",
        app_name=runtime_settings.app_name,
        version=runtime_settings.app_version,
        environment=runtime_settings.app_env,
        database="connected",
    )


def _ingest_webhook(
    *,
    source: str,
    payload: InstagramWebhookPayload | WebsiteWebhookPayload,
    db: Session,
    runtime_settings: Settings,
    llm_client: LLMClient,
    auto_process: Optional[bool],
    prompt_version: Optional[str],
) -> WebhookIngestResponse:
    should_process = (
        runtime_settings.auto_process_webhooks if auto_process is None else auto_process
    )
    if not should_process:
        normalized = (
            normalize_instagram_payload(payload)
            if source == "instagram"
            else normalize_website_payload(payload)
        )
        return ingest_normalized_lead(db, normalized)

    raw_dict = payload.model_dump(mode="json")
    try:
        final_state, summary = run_webhook_workflow(
            db,
            source=source,
            raw_payload=raw_dict,
            llm_client=llm_client,
            prompt_version=prompt_version or runtime_settings.qualification_prompt_version,
        )
    except DatabasePersistenceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    lead = db.get(Lead, summary.lead_id)
    assert lead is not None
    return WebhookIngestResponse(
        status=final_state["ingest_status"],
        idempotent_replay=bool(final_state.get("idempotent_replay", False)),
        deduplicated=bool(final_state.get("deduplicated", False)),
        identity_conflict=bool(final_state.get("identity_conflict", False)),
        event_id=payload.event_id,
        source=source,
        lead=lead,
        workflow=summary,
    )


@app.post(
    "/webhooks/instagram",
    response_model=WebhookIngestResponse,
    status_code=status.HTTP_200_OK,
    tags=["Webhooks"],
)
def capture_instagram_lead(
    payload: InstagramWebhookPayload,
    auto_process: Optional[bool] = Query(default=None),
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> WebhookIngestResponse:
    """Capture, normalize, deduplicate, and optionally process an Instagram lead webhook."""
    return _ingest_webhook(
        source="instagram",
        payload=payload,
        db=db,
        runtime_settings=runtime_settings,
        llm_client=llm_client,
        auto_process=auto_process,
        prompt_version=prompt_version,
    )


@app.post(
    "/webhooks/website",
    response_model=WebhookIngestResponse,
    status_code=status.HTTP_200_OK,
    tags=["Webhooks"],
)
def capture_website_lead(
    payload: WebsiteWebhookPayload,
    auto_process: Optional[bool] = Query(default=None),
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> WebhookIngestResponse:
    """Capture, normalize, deduplicate, and optionally process a website lead webhook."""
    return _ingest_webhook(
        source="website",
        payload=payload,
        db=db,
        runtime_settings=runtime_settings,
        llm_client=llm_client,
        auto_process=auto_process,
        prompt_version=prompt_version,
    )


@app.post("/leads/{lead_id}/process", response_model=WorkflowExecutionSummary, tags=["Workflow"])
def process_existing_lead(
    lead_id: str,
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> WorkflowExecutionSummary:
    """Explicitly run or re-run the LangGraph AI qualification and scoring workflow on a lead."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return run_reprocess_workflow(
        db,
        lead_id=lead.id,
        trigger_key=f"manual:{lead.updated_at.isoformat()}",
        llm_client=llm_client,
        prompt_version=prompt_version or runtime_settings.qualification_prompt_version,
    )


@app.post("/leads/{lead_id}/reply", response_model=dict[str, Any], tags=["Workflow"])
def submit_customer_reply(
    lead_id: str,
    reply: CustomerReplyRequest,
    prompt_version: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
    llm_client: LLMClient = Depends(get_llm_client),
) -> dict[str, Any]:
    """Record a customer reply, confirm a booking slot if applicable, or re-qualify and re-score."""
    try:
        lead, convo = record_customer_reply(
            db,
            lead_id,
            message=reply.message,
            channel=reply.channel,
            external_message_id=reply.external_message_id,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    if (
        can_send_automated_message(lead)
        and not detect_opt_out_intent(reply.message)
        and not detect_sensitive_indicators(reply.message)
    ):
        active_booking = db.scalar(
            select(BookingRequest)
            .where(
                BookingRequest.lead_id == lead.id,
                BookingRequest.status.in_(["SLOTS_OFFERED", "REJECTED_UNAVAILABLE"]),
            )
            .order_by(BookingRequest.id.desc())
            .limit(1)
        )
        chosen_slot_id = reply.requested_slot_id
        if chosen_slot_id is None and active_booking is not None:
            for slot in active_booking.offered_slots:
                if slot["slot_id"] in reply.message:
                    chosen_slot_id = slot["slot_id"]
                    break

        if active_booking is not None and chosen_slot_id is not None:
            confirmed, booking, msg = confirm_booking_slot(
                db, lead, chosen_slot_id, customer_note=reply.message
            )
            db.commit()
            db.refresh(booking)
            db.refresh(lead)
            return {
                "lead_id": lead.id,
                "reply_conversation_id": convo.id,
                "booking_confirmed": confirmed,
                "booking_message": msg,
                "booking": BookingRequestResponse.model_validate(booking).model_dump(mode="json"),
                "workflow": None,
            }

    summary = run_reprocess_workflow(
        db,
        lead_id=lead.id,
        trigger_key=f"reply:{convo.id}",
        llm_client=llm_client,
        prompt_version=prompt_version or runtime_settings.qualification_prompt_version,
    )
    return {
        "lead_id": lead.id,
        "reply_conversation_id": convo.id,
        "booking_confirmed": False,
        "booking": None,
        "workflow": summary.model_dump(mode="json"),
    }


@app.post(
    "/leads/{lead_id}/clarification-timeout",
    response_model=WorkflowExecutionSummary,
    tags=["Workflow"],
)
def trigger_clarification_timeout(
    lead_id: str,
    body: ClarificationTimeoutRequest,
    db: Session = Depends(get_db),
    runtime_settings: Settings = Depends(get_runtime_settings),
) -> WorkflowExecutionSummary:
    """Evaluate unanswered clarification timeout and score conservatively if elapsed."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )

    timeout_hours = body.timeout_hours or runtime_settings.clarification_timeout_hours
    if not is_clarification_timed_out(lead, as_of=body.as_of, timeout_hours=timeout_hours):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Lead '{lead_id}' is not eligible for clarification timeout "
                f"(status={lead.status}, timeout_hours={timeout_hours})."
            ),
        )

    return run_reprocess_workflow(
        db,
        lead_id=lead.id,
        trigger_key=f"timeout:{lead.clarification_attempts}",
        conservative_timeout=True,
    )


@app.get("/leads", response_model=list[LeadResponse], tags=["CRM"])
def get_leads(
    lead_status: Optional[str] = Query(default=None, alias="status"),
    source: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[LeadResponse]:
    """List captured CRM leads with optional status and source filters."""
    return list_leads(db, status=lead_status, source=source, limit=limit, offset=offset)


@app.get("/leads/{lead_id}", response_model=LeadDetailResponse, tags=["CRM"])
def get_lead(
    lead_id: str,
    db: Session = Depends(get_db),
) -> LeadDetailResponse:
    """Fetch a single CRM lead and its activity history."""
    lead = get_lead_by_id(db, lead_id, include_activities=True)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return lead


@app.get("/leads/{lead_id}/qualification", response_model=QualificationViewResponse, tags=["CRM"])
def get_lead_qualification(
    lead_id: str,
    db: Session = Depends(get_db),
) -> QualificationViewResponse:
    """Fetch qualification extraction results, scoring breakdown, and heuristic confidence."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return QualificationViewResponse(
        lead_id=lead.id,
        status=lead.status,
        lead_score=lead.lead_score,
        lead_category=lead.lead_category,
        score_reason=lead.score_reason,
        confidence=lead.confidence,
        score_signals=lead.score_signals,
        qualification_data=lead.qualification_data,
        clarification_attempts=lead.clarification_attempts,
        clarification_requested_at=lead.clarification_requested_at,
    )


@app.get("/leads/{lead_id}/activities", response_model=list[ActivityResponse], tags=["CRM"])
def get_lead_activities(
    lead_id: str,
    db: Session = Depends(get_db),
) -> list[ActivityResponse]:
    """Fetch the chronological activity timeline for a specific lead."""
    activities = list_lead_activities(db, lead_id)
    if activities is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return activities


@app.get("/leads/{lead_id}/conversations", response_model=list[ConversationResponse], tags=["CRM"])
def get_lead_conversations(
    lead_id: str,
    db: Session = Depends(get_db),
) -> list[ConversationResponse]:
    """Fetch chronological inbound and outbound conversation messages for a lead."""
    conversations = list_lead_conversations(db, lead_id)
    if conversations is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return conversations


@app.get("/leads/{lead_id}/audit-logs", response_model=list[AuditLogResponse], tags=["Operations"])
def get_lead_audit_logs(
    lead_id: str,
    db: Session = Depends(get_db),
) -> list[AuditLogResponse]:
    """Fetch masked audit logs for a specific lead."""
    logs = list_lead_audit_logs(db, lead_id)
    if logs is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return logs


@app.get("/human-reviews", response_model=list[HumanReviewResponse], tags=["Operations"])
def get_human_reviews(
    review_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[HumanReviewResponse]:
    """List human-review escalation requests."""
    return list_human_reviews(db, status=review_status, limit=limit, offset=offset)


@app.post(
    "/human-reviews/{review_id}/resolve",
    response_model=HumanReviewResponse,
    tags=["Operations"],
)
def resolve_human_review_endpoint(
    review_id: int,
    body: HumanReviewResolveRequest,
    db: Session = Depends(get_db),
) -> HumanReviewResponse:
    """Resolve a human review ticket without overriding opt-out restrictions."""
    try:
        review = resolve_human_review(
            db,
            review_id,
            assigned_to=body.assigned_to,
            resolution_notes=body.resolution_notes,
            target_lead_status=body.target_lead_status,
        )
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (InvalidStatusTransitionError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    db.commit()
    db.refresh(review)
    return review


@app.get("/error-queue", response_model=list[ErrorQueueResponse], tags=["Reliability"])
def get_error_queue(
    item_status: Optional[str] = Query(default=None, alias="status"),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
) -> list[ErrorQueueResponse]:
    """List persistent error-queue work items."""
    return list_error_queue_items(db, status=item_status, limit=limit, offset=offset)


@app.post("/error-queue/{item_id}/retry", response_model=dict[str, Any], tags=["Reliability"])
def retry_error_queue_endpoint(
    item_id: int,
    force: bool = Query(default=False),
    db: Session = Depends(get_db),
    llm_client: LLMClient = Depends(get_llm_client),
) -> dict[str, Any]:
    """Safely retry a recoverable ErrorQueue item without repeating completed actions."""
    try:
        return retry_error_queue_item(db, item_id, llm_client=llm_client, force=force)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc


@app.post("/outbox/{outbox_id}/retry", response_model=dict[str, Any], tags=["Reliability"])
def retry_outbox_endpoint(
    outbox_id: int,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Retry a FAILED or PENDING outbox item after re-checking consent and handover state."""
    try:
        delivered, message = retry_outbox_message(db, outbox_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    db.commit()
    return {"outbox_id": outbox_id, "delivered": delivered, "message": message}


@app.get("/outbox", tags=["Operations"])
def outbox_status(db: Session = Depends(get_db)) -> list[dict[str, Any]]:
    columns = (Outbox.id, Outbox.lead_id, Outbox.action_type, Outbox.status,
               Outbox.retry_count, Outbox.next_retry_at)
    return [dict(row) for row in db.execute(select(*columns).order_by(Outbox.id.desc()).limit(200)).mappings()]


@app.get("/bookings/slots", response_model=list[BookingSlotInfo], tags=["Bookings"])
def get_available_demo_slots() -> list[BookingSlotInfo]:
    """Return predefined available consultation slots (simulated Google Meet)."""
    return [BookingSlotInfo(**slot) for slot in DEFAULT_DEMO_SLOTS]


@app.get("/leads/{lead_id}/bookings", response_model=list[BookingRequestResponse], tags=["Bookings"])
def get_lead_bookings(
    lead_id: str,
    db: Session = Depends(get_db),
) -> list[BookingRequestResponse]:
    """Retrieve simulated Google Meet booking requests for a lead."""
    bookings = list_lead_bookings(db, lead_id)
    if bookings is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )
    return bookings


@app.post(
    "/leads/{lead_id}/bookings/confirm",
    response_model=dict[str, Any],
    tags=["Bookings"],
)
def confirm_lead_booking(
    lead_id: str,
    body: BookingSlotConfirmRequest,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Verify slot availability and confirm a simulated Google Meet consultation slot."""
    lead = db.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Lead '{lead_id}' not found.",
        )

    try:
        confirmed, booking, message = confirm_booking_slot(
            db, lead, body.slot_id, customer_note=body.customer_note
        )
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc

    db.commit()
    db.refresh(booking)
    return {
        "confirmed": confirmed,
        "message": message,
        "booking": BookingRequestResponse.model_validate(booking).model_dump(mode="json"),
    }
