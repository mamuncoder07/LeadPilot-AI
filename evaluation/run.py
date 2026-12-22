"""Paired live benchmark. Run from the repository root with python -m evaluation.run."""
import argparse
import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

from sqlalchemy.orm import Session

from app.agents.llm_client import GeminiLLMClient
from app.config import get_settings
from app.database import create_db_engine, init_db
from app.services.lead_service import record_customer_reply
from app.services.reliability import FileSpoolFallback
from app.workflow.lead_workflow import run_webhook_workflow, run_reprocess_workflow

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "dataset.json"
RESULTS = ROOT / "results"


class ObservedGemini(GeminiLLMClient):
    def __init__(self, model, pace):
        super().__init__(model_name=model)
        self.pace = pace
        self.responses = []
        self.errors = []

    def generate_json(self, prompt):
        time.sleep(self.pace)
        try:
            result = super().generate_json(prompt)
        except Exception as exc:
            detail = str(exc).lower()
            self.errors.append("quota" if any(word in detail for word in ("429", "quota", "resource_exhausted")) else type(exc).__name__)
            raise
        try:
            json.loads(result.raw_text)
            valid = True
        except ValueError:
            valid = False
        self.responses.append(valid)
        return result


def evaluate(case, version, model, pace):
    client = ObservedGemini(model, pace)
    start = time.perf_counter()
    row = dict(id=case["id"], prompt=version, model=model,
               timestamp=datetime.now(timezone.utc).isoformat(), complete=False)
    engine = create_db_engine("sqlite://")
    try:
        init_db(engine)
        with Session(engine) as db, TemporaryDirectory() as temporary:
            args = dict(source=case["source"], raw_payload=case["payload"], prompt_version=version,
                        llm_client=client, spool=FileSpoolFallback(Path(temporary) / "spool"))
            state, summary = run_webhook_workflow(db, **args)
            row["first_route"] = summary.route_taken
            if case.get("reply") and summary.route_taken != "human_review_error":
                _, convo = record_customer_reply(db, summary.lead_id, message=case["reply"],
                                                 channel=case["source"], external_message_id="reply-1")
                summary = run_reprocess_workflow(db, lead_id=summary.lead_id, trigger_key=f"reply:{convo.id}",
                                                 prompt_version=version, llm_client=client)
            from app.models import Lead
            lead = db.get(Lead, summary.lead_id)
            row.update(category=summary.lead_category, score=summary.lead_score, route=summary.route_taken,
                       fields=(lead.qualification_data or {}).get("extraction", {}))
            if case.get("repeat"):
                replay, _ = run_webhook_workflow(db, **args)
                row["duplicate_ok"] = replay["idempotent_replay"]
            row["complete"] = summary.route_taken != "human_review_error" and not summary.is_mocked_llm
            if not row["complete"]:
                row["error"] = (client.errors or ["qualification_failed"])[-1]
    except Exception as exc:
        row["error"] = type(exc).__name__
    finally:
        engine.dispose()
    row.update(seconds=round(time.perf_counter()-start, 3), json_valid=client.responses, api_errors=client.errors)
    return row


def checkpoint(path, case, version, model, pace):
    prompt = (ROOT.parent / "prompts" / f"qualification_{version}.txt").read_bytes()
    digest = hashlib.sha256(json.dumps([case, model, pace, get_settings().business_name],
                                       sort_keys=True).encode() + prompt
                            + Path(__file__).read_bytes()).hexdigest()
    if path.exists():
        old = json.loads(path.read_text())
        if old.get("digest") == digest and old["complete"]:
            return old
    row = evaluate(case, version, model, pace)
    row["digest"] = digest
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(row, ensure_ascii=True))
    tmp.replace(path)
    return row


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--pace", type=float, default=1.0)
    args = parser.parse_args()
    cases = [c for c in json.loads(DATA.read_text(encoding="utf-8")) if c["split"] == "held_out"]
    model = get_settings().gemini_model
    if model != "gemini-3.5-flash-lite":
        parser.error("Set GEMINI_MODEL=gemini-3.5-flash-lite for this benchmark.")
    directory = RESULTS / "checkpoints"
    directory.mkdir(parents=True, exist_ok=True)
    rows = []
    for case in cases:
        for version in ("v1", "v2"):
            row = checkpoint(directory / f"{case['id']}-{version}.json", case, version, model, args.pace)
            rows.append(row)
            print(case["id"], version, row.get("error", "ok"), flush=True)
        if any(r.get("api_errors") for r in rows[-2:]):
            break
    from evaluation.report import report
    report(cases, rows, RESULTS)


if __name__ == "__main__":
    main()
