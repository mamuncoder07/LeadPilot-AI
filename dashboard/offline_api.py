"""Local demo API. Start in a dedicated uvicorn process."""
import os

from fastapi import Request

os.environ["DATABASE_URL"] = "sqlite:///" + os.getenv("LEADPILOT_DEMO_DB", "./phase4-demo.db")
os.environ["AUTO_PROCESS_WEBHOOKS"] = "true"

from dashboard.scenarios import offline_client
from app.main import app, get_llm_client


async def demo_client(request: Request):
    # Match the current webhook only, never instructions embedded in prompt history.
    body = await request.json() if request.url.path.startswith("/webhooks/") else {}
    message = body.get("message") if isinstance(body, dict) else None
    return offline_client(message if isinstance(message, str) else "")


app.dependency_overrides[get_llm_client] = demo_client


@app.get("/demo-mode")
def demo_mode():
    return {"offline": True}
