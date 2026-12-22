"""Exercise the scripted extraction through real webhook, CRM and action services."""
import pytest

from app.config import Settings, get_settings
from dashboard.scenarios import enquiry, offline_client


def test_business_name_from_environment(monkeypatch):
    monkeypatch.delenv("BUSINESS_NAME", raising=False)
    assert Settings(_env_file=None).business_name == "LeadPilot AI"
    monkeypatch.setenv("BUSINESS_NAME", "  Northwind Studio  ")
    assert Settings(_env_file=None).business_name == "Northwind Studio"
    monkeypatch.setenv("BUSINESS_NAME", " ")
    assert Settings(_env_file=None).business_name == "LeadPilot AI"


@pytest.mark.parametrize("scenario,category,status,route", [
    ("Consultation", "Hot", "FOLLOW_UP_SENT", "act_hot"),
    ("Vendor research", "Warm", "FOLLOW_UP_SENT", "act_warm"),
    ("Student project", "Cold", "PARKED", "act_cold"),
    ("Prompt injection", None, "HANDED_OVER", "human_review_sensitive"),
])
def test_demo_flow(workflow_client_factory, scenario, category, status, route, monkeypatch):
    monkeypatch.setattr(get_settings(), "business_name", "Northwind Studio")
    channel, payload = enquiry(scenario)
    mock = offline_client(payload["message"])
    client = workflow_client_factory(mock)
    response = client.post("/webhooks/" + channel, json=payload)
    assert response.status_code == 200
    result = response.json()
    assert result["workflow"]["route_taken"] == route
    path = "/leads/" + result["lead"]["id"]
    lead = client.get(path).json()
    assert lead["status"] == status
    assert lead["activities"]
    if category:
        assert mock.call_count == 1
        assert lead["lead_category"] == category
        assert len(lead["score_signals"]) == 5
        assert "Northwind Studio" in mock.prompts_seen[0]
    bookings = client.get(path + "/bookings").json()
    outbound = [m["message_text"] for m in client.get(path + "/conversations").json()
                if m["direction"] == "outbound"]
    if category in {"Hot", "Warm"}:
        assert "Northwind Studio" in outbound[0]
    if category == "Hot":
        assert bookings[0]["is_simulated"] and "Simulated Google Meet" in outbound[0]
        slot = bookings[0]["offered_slots"][0]["slot_id"]
        reply = client.post(path + "/reply", json={"message": f"Please confirm {slot}"}).json()
        assert reply["booking_confirmed"]
        assert client.get(path + "/bookings").json()[0]["confirmed_slot_id"] == slot
    else:
        assert not bookings
        if category == "Warm":
            assert len(outbound) == 1
            assert "Elena" in outbound[0] and "knowledge assistant" in outbound[0]
        else:
            assert not outbound
    if not category:
        assert lead["lead_category"] != "Hot"
        assert any(t["lead_id"] == lead["id"] and t["status"] == "PENDING"
                   for t in client.get("/human-reviews").json())
