"""Phase 1 integration tests for LeadPilot AI API, CRM persistence, deduplication, and idempotency."""

from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.models import Activity, Conversation, Lead, WebhookEvent


def test_health_endpoint(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert body["app_name"] == "LeadPilot AI"


def test_all_crm_tables_exist(db_session: Session) -> None:
    inspector = inspect(db_session.bind)
    tables = set(inspector.get_table_names())
    expected = {
        "leads",
        "lead_identities",
        "webhook_events",
        "activities",
        "conversations",
        "audit_logs",
        "human_reviews",
        "error_queue",
        "outbox",
    }
    assert expected.issubset(tables)


def test_instagram_payload_validation_errors(client: TestClient) -> None:
    # Missing required username and message
    res_missing = client.post("/webhooks/instagram", json={"event_id": "ig-bad-1"})
    assert res_missing.status_code == 422

    # Blank message and invalid email
    res_invalid = client.post(
        "/webhooks/instagram",
        json={
            "event_id": "ig-bad-2",
            "username": "valid_user",
            "email": "not-an-email",
            "message": "   ",
        },
    )
    assert res_invalid.status_code == 422


def test_website_payload_validation_errors(client: TestClient) -> None:
    res_missing = client.post("/webhooks/website", json={"event_id": "web-bad-1"})
    assert res_missing.status_code == 422

    res_negative_budget = client.post(
        "/webhooks/website",
        json={
            "event_id": "web-bad-2",
            "email": "user@company.example",
            "message": "Need a chatbot.",
            "budget": -500,
        },
    )
    assert res_negative_budget.status_code == 422


def test_crm_persistence_and_missing_optional_fields(client: TestClient) -> None:
    payload = {
        "event_id": "ig-min-101",
        "event_type": "comment",
        "username": "@Curious.User",
        "message": "Interested in your automation services!",
    }
    res = client.post("/webhooks/instagram", json=payload)
    assert res.status_code == 200
    data = res.json()
    assert data["status"] == "created"
    assert data["deduplicated"] is False
    assert data["idempotent_replay"] is False

    lead = data["lead"]
    assert lead["source"] == "instagram"
    assert lead["source_history"] == ["instagram"]
    assert lead["instagram_username"] == "curious.user"
    assert lead["status"] == "NEW"
    assert lead["opted_out"] is False

    # Missing optional information must stay None, never invented
    assert lead["name"] is None
    assert lead["email"] is None
    assert lead["phone"] is None
    assert lead["company"] is None
    assert lead["budget"] is None
    assert lead["currency"] is None
    assert lead["timeline"] is None
    assert lead["is_decision_maker"] is None
    assert lead["lead_score"] is None
    assert lead["lead_category"] is None
    assert lead["confidence"] is None

    lead_id = lead["id"]
    list_res = client.get("/leads")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1

    detail_res = client.get(f"/leads/{lead_id}")
    assert detail_res.status_code == 200
    detail = detail_res.json()
    assert detail["id"] == lead_id
    assert len(detail["activities"]) == 1
    assert detail["activities"][0]["activity_type"] == "LEAD_CAPTURED"

    activities_res = client.get(f"/leads/{lead_id}/activities")
    assert activities_res.status_code == 200
    assert len(activities_res.json()) == 1


def test_get_missing_lead_returns_404(client: TestClient) -> None:
    assert client.get("/leads/nonexistent-id").status_code == 404
    assert client.get("/leads/nonexistent-id/activities").status_code == 404


def test_cross_channel_deduplication_by_email_and_phone(
    client: TestClient, db_session: Session
) -> None:
    # 1. Lead arrives from Instagram with email + phone
    ig_payload = {
        "event_id": "ig-dedup-1",
        "event_type": "dm",
        "sender_id": "ig_555",
        "username": "@arjun_ops",
        "full_name": "Arjun Mehta",
        "email": "Arjun.Mehta@FinCraft.example",
        "message": "Looking for AI lead workflow automation.",
    }
    res1 = client.post("/webhooks/instagram", json=ig_payload)
    assert res1.status_code == 200
    lead_id = res1.json()["lead"]["id"]

    # 2. Same person submits website form with uppercase email + extra fields
    web_payload = {
        "event_id": "web-dedup-1",
        "name": "Arjun Mehta",
        "email": "  arjun.mehta@fincraft.example ",
        "phone": "9820112345",
        "country_code": "IN",
        "company": "FinCraft Labs",
        "budget": 7500,
        "currency": "usd",
        "message": "Adding company and budget details via website form.",
    }
    res2 = client.post("/webhooks/website", json=web_payload)
    assert res2.status_code == 200
    body2 = res2.json()
    assert body2["status"] == "merged"
    assert body2["deduplicated"] is True
    assert body2["idempotent_replay"] is False
    assert body2["lead"]["id"] == lead_id
    assert body2["lead"]["source_history"] == ["instagram", "website"]
    assert body2["lead"]["company"] == "FinCraft Labs"
    assert body2["lead"]["budget"] == 7500
    assert body2["lead"]["currency"] == "USD"

    # 3. Same person submits another event matched only by normalized Indian phone
    web_phone_only = {
        "event_id": "web-dedup-2",
        "phone": "+91 98201 12345",
        "timeline": "Next 3 weeks",
        "message": "Urgent launch timeline update.",
    }
    res3 = client.post("/webhooks/website", json=web_phone_only)
    assert res3.status_code == 200
    assert res3.json()["status"] == "merged"
    assert res3.json()["lead"]["id"] == lead_id
    assert res3.json()["lead"]["timeline"] == "Next 3 weeks"

    total_leads = db_session.scalar(select(func.count()).select_from(Lead))
    assert total_leads == 1


def test_unrelated_customers_with_same_name_are_not_merged(
    client: TestClient, db_session: Session
) -> None:
    res1 = client.post(
        "/webhooks/website",
        json={
            "event_id": "web-name-1",
            "name": "Priya Sharma",
            "email": "priya.sharma@alpha.example",
            "message": "Need an internal RAG bot.",
        },
    )
    res2 = client.post(
        "/webhooks/instagram",
        json={
            "event_id": "ig-name-2",
            "username": "priya_sharma_design",
            "full_name": "Priya Sharma",
            "email": "priya@beta-studio.example",
            "message": "Need a portfolio site redesign.",
        },
    )
    assert res1.status_code == 200
    assert res2.status_code == 200
    assert res1.json()["lead"]["id"] != res2.json()["lead"]["id"]
    total_leads = db_session.scalar(select(func.count()).select_from(Lead))
    assert total_leads == 2


def test_repeated_webhook_idempotency(client: TestClient, db_session: Session) -> None:
    payload = {
        "event_id": "web-idem-900",
        "name": "Elena Rostova",
        "email": "elena@nordic.example",
        "message": "Interested in AI workflow consulting.",
    }
    first = client.post("/webhooks/website", json=payload)
    second = client.post("/webhooks/website", json=payload)

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["status"] == "created"
    assert second.json()["status"] == "duplicate_event"
    assert second.json()["idempotent_replay"] is True
    assert first.json()["lead"]["id"] == second.json()["lead"]["id"]

    lead_id = first.json()["lead"]["id"]
    assert db_session.scalar(select(func.count()).select_from(Lead)) == 1
    assert db_session.scalar(select(func.count()).select_from(WebhookEvent)) == 1
    assert (
        db_session.scalar(
            select(func.count()).select_from(Activity).where(Activity.lead_id == lead_id)
        )
        == 1
    )
    assert (
        db_session.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.lead_id == lead_id)
        )
        == 1
    )


def test_event_id_is_scoped_by_source(client: TestClient, db_session: Session) -> None:
    ig_res = client.post(
        "/webhooks/instagram",
        json={
            "event_id": "shared-evt-1",
            "username": "user_one",
            "message": "Hello from IG",
        },
    )
    web_res = client.post(
        "/webhooks/website",
        json={
            "event_id": "shared-evt-1",
            "email": "other@example.com",
            "message": "Hello from Website",
        },
    )
    assert ig_res.status_code == 200
    assert web_res.status_code == 200
    assert ig_res.json()["lead"]["id"] != web_res.json()["lead"]["id"]
    assert db_session.scalar(select(func.count()).select_from(WebhookEvent)) == 2
