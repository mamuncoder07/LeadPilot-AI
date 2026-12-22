"""Public demo boundaries; no live clients or external services."""
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from dashboard import public_api
from start_demo import commands

FIRST = {"X-Demo-Session": "a" * 64}
SECOND = {"X-Demo-Session": "b" * 64}


@pytest.fixture
def demo():
    with TestClient(public_api.app) as client:
        yield client


def test_public_startup():
    api, ui = commands(12345)
    assert "dashboard.public_api:app" in api
    assert api[api.index("--host") + 1] == "127.0.0.1"
    assert "--server.address=0.0.0.0" in ui and "--server.port=12345" in ui
    assert "--server.enableAgentApi=false" in ui
    for invalid in (0, 18081, 65536):
        with pytest.raises(ValueError):
            commands(invalid)


def test_public_sessions_and_actions(demo, monkeypatch):
    def unexpected_provider(*args, **kwargs):
        pytest.fail("Live client constructed")

    monkeypatch.setattr(public_api.main.GeminiLLMClient, "__init__", unexpected_provider)
    assert demo.get("/ready").json()["public_demo"]
    assert demo.get("/leads").status_code == 422
    assert demo.post("/webhooks/website", headers=FIRST).status_code == 404
    assert demo.post("/scenario/custom", headers=FIRST).status_code == 404
    for name in public_api.SCENARIOS:
        result = demo.post("/scenario/" + name, headers=FIRST).raise_for_status().json()
        if name == "Consultation":
            path = "/leads/" + result["lead"]["id"]
    assert len(demo.get("/leads", headers=FIRST).json()) == 4
    assert demo.get("/leads", headers=SECOND).json() == []
    assert demo.get(path, headers=SECOND).status_code == 404
    assert demo.get("/outbox", headers=SECOND).json() == []
    assert demo.post(path + "/reply", headers=FIRST).status_code == 404
    assert demo.post(path + "/confirm/arbitrary", headers=FIRST).status_code == 400
    booking = path + "/confirm/slot_tue_1000_utc"
    assert demo.post(booking, headers=SECOND).status_code == 404
    assert demo.post(booking, headers=FIRST).json()["booking_confirmed"]
    ticket = demo.get("/human-reviews", headers=FIRST).json()[0]
    resolve = f"/human-reviews/{ticket['id']}/resolve"
    assert demo.post(resolve, headers=SECOND).status_code == 404
    assert demo.post(resolve, headers=FIRST).is_success


def test_capacity_expiry_and_limits(demo, monkeypatch):
    monkeypatch.setattr(public_api, "MAX_SESSIONS", 1)
    monkeypatch.setattr(public_api, "MAX_WRITES", 1)
    assert demo.post("/scenario/Consultation", headers=FIRST).is_success
    assert demo.post("/scenario/Consultation", headers=FIRST).status_code == 429
    assert demo.get("/leads", headers=SECOND).status_code == 503
    monkeypatch.setattr(public_api, "IDLE_SECONDS", 0)
    assert demo.get("/leads", headers=SECOND).json() == []
    assert demo.get("/leads", headers=FIRST).json() == []


def test_public_ui_isolates_sessions(monkeypatch):
    monkeypatch.setenv("LEADPILOT_PUBLIC_DEMO", "1")
    monkeypatch.setenv("LEADPILOT_API_URL", "https://invalid.example")
    tokens = set()

    def send(self, request, **kwargs):
        assert request.url.host == "127.0.0.1" and request.url.port == 18081
        tokens.add(request.headers["X-Demo-Session"])
        data = {"offline": True, "public_demo": True} if request.url.path == "/demo-mode" else []
        return httpx.Response(200, request=request, json=data)

    monkeypatch.setattr(httpx.Client, "send", send)
    for expected in (1, 2):
        ui = AppTest.from_file("../dashboard/app.py", default_timeout=30).run()
        next(button for button in ui.sidebar.button if button.label == "Capture").click().run()
        assert not ui.exception and not ui.text_area and not ui.text_input
        assert any(button.label == "Run scenario" for button in ui.button)
        assert len(tokens) == expected


def test_image_context_has_only_runtime_files():
    rules = Path(".dockerignore").read_text().splitlines()
    assert rules[0] == "**"
    for rule in rules[1:]:
        assert rule.startswith("!") and not any(char in rule for char in "*?[")
        path = Path(rule[1:])
        assert path.is_file() and not path.is_symlink()
        assert path.suffix in {".py", ".css", ".toml", ".txt", ".json"}
        assert "secret" not in rule.lower() and "credential" not in rule.lower()
    assert "google-genai" not in Path("requirements-demo.txt").read_text()
