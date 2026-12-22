"""Loopback-only, preset-only API. Run one worker via start_demo.py."""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app import main
from app.database import Base, get_db
from app.schemas import CustomerReplyRequest, HumanReviewResolveRequest
from app.services.actions import DEFAULT_DEMO_SLOTS
from dashboard.scenarios import SCENARIOS, enquiry, offline_client

MAX_SESSIONS = 12
IDLE_SECONDS = 600
MAX_WRITES = 16
MAX_REQUESTS = 240


def new_engine():
    engine = create_engine("sqlite://", poolclass=StaticPool,
                           connect_args={"check_same_thread": False}, query_cache_size=0)
    Base.metadata.create_all(engine)
    return engine


@dataclass
class Workspace:
    engine: Engine = field(default_factory=new_engine)
    last_used: float = field(default_factory=monotonic)
    writes: int = 0
    requests: int = 0
    window: float = field(default_factory=monotonic)


@asynccontextmanager
async def lifespan(app):
    app.state.workspaces = {}
    app.state.lock = asyncio.Lock()
    try:
        yield
    finally:
        for workspace in app.state.workspaces.values():
            workspace.engine.dispose()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/ready")
def ready():
    return {"public_demo": True}


async def bounded_workspace(request: Request):
    # Serialize the small demo to bound simultaneous workflows and protect StaticPool.
    async with request.app.state.lock:
        workspaces = request.app.state.workspaces
        now = monotonic()
        for key, workspace in list(workspaces.items()):
            if now - workspace.last_used >= IDLE_SECONDS:
                workspaces.pop(key).engine.dispose()
        yield


def session_db(request: Request, x_demo_session: str = Header(pattern=r"^[0-9a-f]{64}$"),
               _guard=Depends(bounded_workspace)):
    workspaces = request.app.state.workspaces
    if x_demo_session not in workspaces:
        if len(workspaces) >= MAX_SESSIONS:
            raise HTTPException(503, "Demo capacity reached")
        workspaces[x_demo_session] = Workspace()
    workspace = workspaces[x_demo_session]
    now = monotonic()
    if now - workspace.window >= 60:
        workspace.window = now
        workspace.requests = 0
    workspace.requests += 1
    if workspace.requests > MAX_REQUESTS:
        raise HTTPException(429, "Request limit reached")
    if request.method == "POST":
        if workspace.writes >= MAX_WRITES:
            raise HTTPException(429, "Action limit reached")
        workspace.writes += 1
    workspace.last_used = now
    with Session(workspace.engine, autoflush=False, expire_on_commit=False) as db:
        yield db


app.dependency_overrides[get_db] = session_db
for path, handler in {
    "/leads": main.get_leads,
    "/leads/{lead_id}": main.get_lead,
    "/leads/{lead_id}/activities": main.get_lead_activities,
    "/leads/{lead_id}/conversations": main.get_lead_conversations,
    "/leads/{lead_id}/bookings": main.get_lead_bookings,
    "/outbox": main.outbox_status,
    "/human-reviews": main.get_human_reviews,
    "/error-queue": main.get_error_queue,
}.items():
    app.get(path)(handler)


@app.get("/demo-mode")
def mode():
    return {"offline": True, "public_demo": True}


@app.post("/scenario/{name}")
def run_scenario(name: str, db: Session = Depends(get_db)):
    if name not in SCENARIOS:
        raise HTTPException(404)
    source, payload = enquiry(name)
    schema = main.InstagramWebhookPayload if source == "instagram" else main.WebsiteWebhookPayload
    return main._ingest_webhook(
        source=source, payload=schema(**payload), db=db, runtime_settings=main.settings,
        llm_client=offline_client(payload["message"]), auto_process=True, prompt_version=None,
    )


@app.post("/leads/{lead_id}/confirm/{slot}")
def confirm(lead_id: str, slot: str, db: Session = Depends(get_db)):
    if slot not in {item["slot_id"] for item in DEFAULT_DEMO_SLOTS}:
        raise HTTPException(400)
    return main.submit_customer_reply(
        lead_id, CustomerReplyRequest(message=f"Please confirm {slot}"),
        prompt_version=None, db=db, runtime_settings=main.settings, llm_client=offline_client(),
    )


@app.post("/human-reviews/{review_id}/resolve")
def resolve(review_id: int, db: Session = Depends(get_db)):
    return main.resolve_human_review_endpoint(
        review_id, HumanReviewResolveRequest(resolution_notes="Reviewed in synthetic demo."), db
    )
