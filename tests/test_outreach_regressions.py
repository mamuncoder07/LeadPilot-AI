"""Regression checks for the two functional audit findings and related UI state."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.llm_client import MockLLMClient
from app.config import get_settings
from app.models import Activity, Lead, Outbox, WebhookEvent, utc_now
from app.schemas import QualificationExtraction
from app.services.actions import retry_outbox_message, send_warm_follow_up
from dashboard.data import booking_rows, contactable, validated_requirement
from dashboard.scenarios import enquiry, offline_client


def test_distinct_events_one_outreach(workflow_client_factory, db_session):
    source, payload = enquiry("Vendor research")
    client = workflow_client_factory(MockLLMClient(
        responder=lambda prompt, count: offline_client(payload["message"]).generate_json(prompt).raw_text
    ))
    first = client.post("/webhooks/" + source, json=payload).json()
    replay = client.post("/webhooks/" + source, json=payload).json()
    assert replay["idempotent_replay"]
    second = client.post("/webhooks/instagram", json={
        "event_id": "distinct", "username": "demo_user", "email": payload["email"],
        "message": payload["message"],
    }).json()
    assert second["status"] == "merged"
    assert second["lead"]["id"] == first["lead"]["id"]
    assert second["workflow"]["action_taken"] == "duplicate_outreach_suppressed"
    path = "/leads/" + first["lead"]["id"]
    assert set(client.get(path).json()["source_history"]) == {"website", "instagram"}
    assert len(db_session.scalars(select(WebhookEvent)).all()) == 2
    assert len(client.get("/outbox").json()) == 1
    assert [m["direction"] for m in client.get(path + "/conversations").json()] == [
        "inbound", "outbound", "inbound"]
    assert any(a["input_snapshot"].get("suppression_reason")
               for a in client.get(path + "/audit-logs").json())
    activity = db_session.scalar(select(Activity).where(
        Activity.activity_type == "DUPLICATE_OUTREACH_SUPPRESSED"))
    assert activity.details["window_hours"] == 24


@pytest.mark.parametrize("scenario,expected", [
    ("Consultation", "AI support workflow integrated with HubSpot"),
    ("Prompt injection", None),
])
def test_validated_requirement(workflow_client_factory, scenario, expected):
    source, payload = enquiry(scenario)
    client = workflow_client_factory(offline_client(payload["message"]))
    lid = client.post("/webhooks/" + source, json=payload).json()["lead"]["id"]
    detail = client.get("/leads/" + lid).json()
    assert detail["business_requirement"] == expected
    assert validated_requirement(detail) == (expected or "Not extracted")
    assert client.get(f"/leads/{lid}/conversations").json()[0]["message_text"] == payload["message"]
    assert validated_requirement({"business_requirement": payload["message"]}) == "Not extracted"


@pytest.mark.parametrize("message,status", [
    ("Do not contact me again.", "OPTED_OUT"),
    ("I want to talk to a human.", "HANDED_OVER"),
])
def test_inactive_offers(workflow_client_factory, message, status):
    source, payload = enquiry("Consultation")
    client = workflow_client_factory(offline_client(payload["message"]))
    lead = client.post("/webhooks/" + source, json=payload).json()["lead"]
    assert contactable(lead)
    path = "/leads/" + lead["id"]
    original = client.get(path + "/bookings").json()
    client.post(path + "/reply", json={"message": message}).raise_for_status()
    detail = client.get(path).json()
    assert detail["status"] == status and not contactable(detail)
    assert booking_rows(detail, original)[0]["status"] == "INACTIVE"
    saved = client.get(path + "/bookings").json()[0]
    assert saved["status"] == "INACTIVE" and saved["offered_slots"] == original[0]["offered_slots"]
    assert client.post(path + "/bookings/confirm", json={"slot_id": "slot_wed_1400_utc"}).status_code == 409
    assert len(client.get("/outbox").json()) == 1


def new_lead(db):
    lead = Lead(source="website", source_history=["website"], email="audit@example.org", status="SCORED")
    db.add(lead)
    db.flush()
    return lead


@pytest.mark.parametrize("change", ["expired", "disabled", "recipient", "requirement", "timeline"])
def test_updates_allowed(db_session, monkeypatch, change):
    lead = new_lead(db_session)
    extraction = QualificationExtraction(business_requirement="Support")
    monkeypatch.setattr(get_settings(), "duplicate_outreach_window_hours", 2)
    assert send_warm_follow_up(db_session, lead, extraction, trigger_key="a") == "warm_follow_up_sent"
    if change == "expired":
        db_session.scalar(select(Outbox)).sent_at = utc_now() - timedelta(hours=3)
    elif change == "disabled":
        monkeypatch.setattr(get_settings(), "duplicate_outreach_window_hours", 0)
    elif change == "recipient":
        lead.email = "changed@example.org"
    elif change == "timeline":
        lead.timeline = "Next month"
    else:
        extraction.business_requirement = "New CRM"
    assert send_warm_follow_up(db_session, lead, extraction, trigger_key="b") == "warm_follow_up_sent"


def test_retry_superseded_by_successful_send(db_session):
    lead = new_lead(db_session)
    extraction = QualificationExtraction(business_requirement="CRM")

    def fail(_):
        raise TimeoutError("offline test")

    send_warm_follow_up(db_session, lead, extraction, trigger_key="failed", delivery_fn=fail)
    failed = db_session.scalar(select(Outbox))
    assert failed.status == "FAILED"
    assert send_warm_follow_up(db_session, lead, extraction, trigger_key="new") == "warm_follow_up_sent"
    assert retry_outbox_message(db_session, failed.id) == (False, "duplicate_outreach_suppressed")
    assert failed.status == "CANCELLED"


def test_concurrent_delivery_serializes(db_session):
    lead_id = new_lead(db_session).id
    db_session.commit()
    engine = db_session.get_bind()
    barrier = Barrier(2)

    def worker(key):
        with Session(engine) as db:
            lead = db.get(Lead, lead_id)
            barrier.wait(timeout=10)
            result = send_warm_follow_up(db, lead, QualificationExtraction(business_requirement="CRM"),
                                         trigger_key=key)
            db.commit()
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(worker, ["a", "b"])) == ["duplicate_outreach_suppressed", "warm_follow_up_sent"]
    assert len(db_session.scalars(select(Outbox)).all()) == 1


def test_rolled_back_attempt_does_not_suppress_next_send(db_session):
    lead = new_lead(db_session)
    db_session.commit()
    extraction = QualificationExtraction(business_requirement="CRM")
    assert send_warm_follow_up(db_session, lead, extraction, trigger_key="first") == "warm_follow_up_sent"
    db_session.rollback()
    assert db_session.scalar(select(Outbox)) is None
    assert send_warm_follow_up(db_session, lead, extraction, trigger_key="second") == "warm_follow_up_sent"


def test_no_raw_requirement_before_qualification(client):
    source, payload = enquiry("Prompt injection")
    first = client.post("/webhooks/" + source, json=payload).json()
    lid = first["lead"]["id"]
    assert first["lead"]["business_requirement"] is None
    client.post("/webhooks/" + source, json={**payload, "event_id": "new", "message": "Another enquiry"}).raise_for_status()
    assert client.get("/leads/" + lid).json()["business_requirement"] is None
    messages = client.get(f"/leads/{lid}/conversations").json()
    assert [m["message_text"] for m in messages] == [payload["message"], "Another enquiry"]


def test_confirmed_booking_history_survives_opt_out(workflow_client_factory):
    source, payload = enquiry("Consultation")
    client = workflow_client_factory(offline_client(payload["message"]))
    path = "/leads/" + client.post("/webhooks/" + source, json=payload).json()["lead"]["id"]
    client.post(path + "/reply", json={"message": "Please confirm slot_tue_1000_utc"}).raise_for_status()
    before = client.get(path + "/bookings").json()
    assert before[0]["status"] == "CONFIRMED"
    client.post(path + "/reply", json={"message": "Do not contact me again."}).raise_for_status()
    assert client.get(path).json()["status"] == "OPTED_OUT"
    assert client.get(path + "/bookings").json() == before
