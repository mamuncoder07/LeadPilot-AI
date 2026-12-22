"""Single authorization, sequential Cold-first benchmark. Never alters legacy checkpoints."""
import json
import os
import time
from datetime import datetime, timezone
from functools import partial
from unittest.mock import patch

from google import genai
from google.genai import types
from app.agents.llm_client import GeminiLLMClient, LLMTransientError, LLMConfigurationError
from app.agents.qualification_agent import qualify_lead
from evaluation import run
from evaluation.report import report


def main():
    model = run.get_settings().gemini_model
    if model != "gemini-3.5-flash-lite":
        raise SystemExit("Unexpected model")
    directory = run.RESULTS / "controlled"
    directory.mkdir(exist_ok=False)
    saved = directory / "checkpoints"
    saved.mkdir()
    cases = [c for c in json.loads(run.DATA.read_text(encoding="utf-8")) if c["split"]=="held_out"]
    rows = {(r["id"],r["prompt"]):r for p in (run.RESULTS/"checkpoints").glob("*.json")
            for r in [json.loads(p.read_text())]}
    count = transients = 0
    stop = None
    next_request = time.monotonic() + 5
    ledger = directory / "attempts.jsonl"

    class Client(run.ObservedGemini):
        def generate_json(self, prompt):
            nonlocal count, stop, next_request, transients
            if stop or count >= 35:
                stop = stop or "budget"
                raise RuntimeError(stop)
            if self._client is None:
                self._client = genai.Client(api_key=self._api_key,http_options=types.HttpOptions(
                    timeout=60000,retry_options=types.HttpRetryOptions(attempts=1)))
            time.sleep(max(0, next_request-time.monotonic()))
            count += 1
            with ledger.open("a",encoding="utf-8") as stream:
                print(json.dumps(dict(attempt=count,id=case["id"],prompt_version=version,
                                      timestamp=datetime.now(timezone.utc).isoformat())),file=stream)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                result = GeminiLLMClient.generate_json.__wrapped__(self,prompt)
            except Exception as exc:
                msg = str(exc).lower()
                if any(word in msg for word in ("quota","429","resource_exhausted","rate limit")):
                    stop = "rate_limit_or_quota"
                elif isinstance(exc,LLMConfigurationError):
                    stop = "auth_or_configuration"
                elif isinstance(exc,LLMTransientError):
                    transients += 1
                    if transients >= 2:
                        stop = "repeated_transient"
                else:
                    stop = "unclassified_error"
                self.errors.append(stop or "transient")
                raise
            finally:
                next_request = time.monotonic()+5
            try:
                json.loads(result.raw_text)
                self.responses.append(True)
            except ValueError:
                self.responses.append(False)
            return result

    with patch.object(run,"ObservedGemini",Client), patch("app.workflow.lead_workflow.qualify_lead",
                                                          partial(qualify_lead,max_repair_attempts=1)):
        for case in sorted(cases,key=lambda c:c["expected"]["category"]!="Cold"):
            for version in ("v1","v2"):
                key = (case["id"],version)
                if rows.get(key,{}).get("complete"):
                    continue
                row = run.evaluate(case,version,model,5)
                tmp = saved / "pending.tmp"
                tmp.write_text(json.dumps(row))
                tmp.replace(saved/f"{case['id']}-{version}.json")
                rows[key] = row
                print(*key,row.get("error","ok"),count,flush=True)
                if stop or count >= 35:
                    break
            if stop or count >= 35:
                break
    (directory/"usage.json").write_text(json.dumps(dict(attempts=count,stop=stop or ("budget" if count>=35 else "queue_finished"))))
    report(cases,list(rows.values()),directory)


if __name__ == "__main__":
    main()
