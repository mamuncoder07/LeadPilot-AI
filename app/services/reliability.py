"""Reliability helpers: local DB-outage spool fallback and persistent error-queue retries."""

from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any, Optional

from sqlalchemy.orm import Session

from app.agents.llm_client import LLMClient
from app.guardrails.security import mask_pii_for_audit
from app.models import ErrorQueue, Lead, utc_now

DEFAULT_SPOOL_FILE = Path(__file__).resolve().parents[2] / "data" / "fallback_spool.jsonl"


class FileSpoolFallback:
    """Out-of-database JSONL spool ensuring failed events survive database outages."""

    def __init__(self, spool_path: Path = DEFAULT_SPOOL_FILE) -> None:
        self.spool_path = spool_path

    def append_failed_event(
        self,
        *,
        source: str,
        raw_payload: dict[str, Any],
        error_type: str,
        error_message: str,
        prompt_version: Optional[str] = None,
    ) -> Path:
        """Persist an unstored webhook payload locally when the database is unavailable."""
        self.spool_path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "spooled_at": utc_now().isoformat(),
            "source": source,
            "raw_payload": raw_payload,
            "prompt_version": prompt_version,
            "error_type": error_type,
            "error_message": mask_pii_for_audit(error_message),
        }
        with self.spool_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return self.spool_path

    def read_pending(self) -> list[dict[str, Any]]:
        """Read all spooled events waiting for recovery."""
        if not self.spool_path.exists():
            return []
        entries: list[dict[str, Any]] = []
        for line in self.spool_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped:
                entries.append(json.loads(stripped))
        return entries

    def clear(self) -> None:
        """Remove spooled records after successful replay."""
        if self.spool_path.exists():
            self.spool_path.unlink()


def replay_fallback_spool(
    db: Session,
    *,
    spool_path: Path = DEFAULT_SPOOL_FILE,
    llm_client: Optional[LLMClient] = None,
) -> dict[str, Any]:
    """Replay spooled events safely into the CRM/workflow once DB connectivity is restored."""
    from app.workflow.lead_workflow import run_webhook_workflow

    spool = FileSpoolFallback(spool_path=spool_path)
    entries = spool.read_pending()
    if not entries:
        return {"replayed": 0, "failed": 0, "lead_ids": []}

    remaining: list[dict[str, Any]] = []
    lead_ids: list[str] = []
    replayed = 0

    for entry in entries:
        try:
            _, summary = run_webhook_workflow(
                db,
                source=entry["source"],
                raw_payload=entry["raw_payload"],
                llm_client=llm_client,
                prompt_version=entry.get("prompt_version"),
            )
            replayed += 1
            lead_ids.append(summary.lead_id)
        except Exception:
            db.rollback()
            remaining.append(entry)

    if remaining:
        spool_path.parent.mkdir(parents=True, exist_ok=True)
        with spool_path.open("w", encoding="utf-8") as handle:
            for item in remaining:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    else:
        spool.clear()

    return {"replayed": replayed, "failed": len(remaining), "lead_ids": lead_ids}


def retry_error_queue_item(
    db: Session,
    item_id: int,
    *,
    llm_client: Optional[LLMClient] = None,
    force: bool = False,
) -> dict[str, Any]:
    """Safely retry a recoverable ErrorQueue item without repeating completed actions."""
    from app.services.actions import retry_outbox_message
    from app.workflow.lead_workflow import run_reprocess_workflow

    item = db.get(ErrorQueue, item_id)
    if item is None:
        raise LookupError(f"ErrorQueue item '{item_id}' not found.")

    if item.status == "RESOLVED":
        return {"item_id": item.id, "status": "RESOLVED", "retried": False, "detail": "Already resolved."}

    if not item.is_retryable:
        item.status = "DEAD_LETTER"
        db.commit()
        return {
            "item_id": item.id,
            "status": "DEAD_LETTER",
            "retried": False,
            "detail": "Item marked non-retryable (permanent auth/config error).",
        }

    if item.retry_count >= item.max_retries:
        item.status = "DEAD_LETTER"
        db.commit()
        return {
            "item_id": item.id,
            "status": "DEAD_LETTER",
            "retried": False,
            "detail": f"Max retries ({item.max_retries}) exhausted.",
        }

    now = utc_now()
    if not force and item.next_retry_at is not None:
        next_at = item.next_retry_at
        if next_at.tzinfo is None:
            next_at = next_at.replace(tzinfo=timezone.utc)
        if now < next_at:
            return {
                "item_id": item.id,
                "status": item.status,
                "retried": False,
                "detail": f"Retry scheduled after {next_at.isoformat()}.",
            }

    item.status = "RETRYING"
    item.retry_count += 1
    db.flush()

    if item.stage == "delivery" and item.payload_snapshot and "outbox_id" in item.payload_snapshot:
        outbox_id = int(item.payload_snapshot["outbox_id"])
        delivered, msg = retry_outbox_message(db, outbox_id)
        if delivered or msg == "duplicate_outreach_suppressed":
            item.status = "RESOLVED"
            item.next_retry_at = None
        else:
            backoff_seconds = min(300, 10 * (2 ** (item.retry_count - 1)))
            item.status = "DEAD_LETTER" if item.retry_count >= item.max_retries else "OPEN"
            item.next_retry_at = now + timedelta(seconds=backoff_seconds)
            item.error_message = msg
        db.commit()
        return {"item_id": item.id, "status": item.status, "retried": True, "detail": msg}

    if item.lead_id is None:
        item.status = "DEAD_LETTER"
        db.commit()
        return {
            "item_id": item.id,
            "status": "DEAD_LETTER",
            "retried": False,
            "detail": "No lead_id associated with error item.",
        }

    lead = db.get(Lead, item.lead_id)
    if lead is None:
        item.status = "DEAD_LETTER"
        db.commit()
        return {
            "item_id": item.id,
            "status": "DEAD_LETTER",
            "retried": False,
            "detail": "Associated lead no longer exists.",
        }

    summary = run_reprocess_workflow(
        db,
        lead_id=lead.id,
        trigger_key=f"error_retry:{item.id}:{item.retry_count}",
        llm_client=llm_client,
    )
    if summary.route_taken == "human_review_error":
        backoff_seconds = min(300, 10 * (2 ** (item.retry_count - 1)))
        item.status = "DEAD_LETTER" if item.retry_count >= item.max_retries else "OPEN"
        item.next_retry_at = now + timedelta(seconds=backoff_seconds)
        db.commit()
        return {
            "item_id": item.id,
            "status": item.status,
            "retried": True,
            "detail": "Retry failed; error persisted.",
            "workflow": summary.model_dump(mode="json"),
        }

    item.status = "RESOLVED"
    item.next_retry_at = None
    db.commit()
    return {
        "item_id": item.id,
        "status": "RESOLVED",
        "retried": True,
        "detail": "Recovered via error-queue retry.",
        "workflow": summary.model_dump(mode="json"),
    }
