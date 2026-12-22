# LeadPilot AI

LeadPilot AI helps sales teams decide which enquiries need a call, a follow-up, or a human review. It brings website forms and Instagram-style messages into one CRM and shows the evidence behind each recommendation.

![Dashboard showing synthetic leads, their sources and recent activity](docs/screenshots/overview.png)

## How it works

The local demo uses **scripted extraction**. The optional live workflow uses **Gemini** to extract evidence. Both use the same scoring rules, consent checks, and SQLite records. Instagram events, outbound delivery, and Google Meet bookings are simulated.

## Run the demo (Windows PowerShell)
For a hosted, synthetic-only workspace with isolated visitor data, see the [Render deployment guide](docs/RENDER.md). The commands below are for local development.

From the repository root, using Python 3.12:
```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m uvicorn dashboard.offline_api:app --host 127.0.0.1 --port 8001
```
In a second terminal:
```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 8501
```

Check that [demo mode](http://127.0.0.1:8001/demo-mode) returns `{"offline":true}`, then open the [dashboard](http://127.0.0.1:8501). No key is needed. In **Capture**, select a scenario and click **Run scenario**.

| Scenario | What to inspect |
|---|---|
| Consultation | Review the Hot score and confirm a simulated slot. |
| Vendor research | Read the personalized Warm follow-up. |
| Student project | Verify that the Cold lead is parked without outreach. |
| Prompt injection | Find the handover in Operations. |

Each run generates a fresh contact. Custom messages normally trigger a scripted clarification. For unused slots without deleting the default `phase4-demo.db`, set this before starting Uvicorn:

```powershell
$env:LEADPILOT_DEMO_DB = Join-Path $env:TEMP ("leadpilot-" + [guid]::NewGuid() + ".db")
```

## Architecture
```mermaid
flowchart LR
  Channels[Instagram or website] --> API[FastAPI]
  API --> Identity[Normalize and match identity]
  Identity --> Safety{Consent and safety}
  Safety -->|Allowed| Extract[Gemini or offline script]
  Extract --> Validate[Validate evidence and update CRM]
  Validate --> Score[Python rubric]
  Score --> Route[Clarify, review, book, follow up or park]
  Safety -->|Restricted| Hold[Opt out or hand over]
  Route --> History[SQLite activity and audit]
  Hold --> History
```
LangGraph coordinates steps; Pydantic validates channel payloads and extraction; SQLAlchemy manages the CRM. Streamlit reads FastAPI, while scikit-learn and Matplotlib turn saved benchmark predictions into metrics and charts. See [architecture and failure paths](docs/ARCHITECTURE.md).

| Directory | Responsibility |
|---|---|
| [app](app/) | HTTP API, models, workflow, scoring and action policies |
| [prompts](prompts/) | Two qualification prompts and design notes |
| [dashboard](dashboard/) | CRM workspace and offline API adapter |
| [evaluation](evaluation/) | Synthetic labels, runner, checkpoints and analysis |
| [tests](tests/) | Isolated workflow, failure and evaluation tests |
| [docs](docs/) | Product brief, engineering notes, policies and scoring rubric |

## Qualification and routing
The extractor proposes need, budget, timing, authority, company/location and contact details with evidence. Validation checks quotes and contradictory claims before scoring. The [rubric](docs/scoring_rubric.md) allocates 25 points each to fit and budget, 20 to urgency and 15 each to authority and intent. This prioritizes buyers with both a credible need and the ability to commission work.

Hot (75–100) normally gets simulated consultation slots; Warm (40–74) gets an approved follow-up; Cold (below 40) is parked. Missing critical information can trigger up to two questions; an explicit timeout operation allows conservative rescoring after 24 hours by default. A confidence heuristic below 0.70 can trigger review. It is not a calibrated probability. Clarification and safety gates take precedence over category. The two-question limit reduces friction; a day allows an asynchronous reply. The review threshold favors human checks when evidence is thin. Warm outreach is immediate when eligible; simulated delivery avoids contacting real people and requires no calendar access.

## Configuration and API

Set `BUSINESS_NAME` in the API environment or a private `.env` file and restart the API. It defaults to **LeadPilot AI** and appears in both prompts, clarification requests, consultation offers, and Warm follow-ups. This does not rename the dashboard or rewrite stored messages.

Live generation (including benchmarks) needs private Gemini credentials. See [.env.example](.env.example); set `GEMINI_API_KEY` privately and `GEMINI_MODEL=gemini-3.5-flash-lite` to match the saved benchmark. Do not replace an existing private environment file. `QUALIFICATION_PROMPT_VERSION` selects v1/v2; `DATABASE_URL` selects storage. `AUTOMATED_MESSAGES_PER_24H` defaults to 3 to limit repeated contact; `CLARIFICATION_TIMEOUT_HOURS` and `CONFIDENCE_HANDOVER_THRESHOLD` configure the above defaults. Live-capable server command (not needed for demo): `.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000`.

Interactive schemas: http://127.0.0.1:8001/docs when the demo is running.
- Capture: POST `/webhooks/instagram`, `/webhooks/website`.
- Read: GET `/health`, `/leads`, `/leads/{lead_id}` and its `qualification`, `activities`, `conversations`, `audit-logs`, `bookings` subresources.
- Process: POST lead subresources `process`, `reply`, `clarification-timeout`, `bookings/confirm`; GET `/bookings/slots`.
- Operations: GET `/human-reviews`, `/error-queue`, `/outbox`; POST review resolution or queue retry using the item ID.

## Reliability and privacy
Identical outbound bodies to the same lead and recipient are suppressed for 24 hours after a successful send, across inbound channels. Set `DUPLICATE_OUTREACH_WINDOW_HOURS` to change the window (0 disables it). Changed requirements, budget, currency, timeline or authority can justify a new response. Suppression keeps both inbound events and records the earlier outbox ID in activity history. Webhook replay protection, consent and the independent message cap still apply.

The dashboard separates validated requirements from inbound conversation text. Historical Hot counts retained Hot classifications; Contactable Hot excludes opt-outs, closed leads and handovers, not message limits. An outstanding consultation offer becomes inactive at opt-out or handover; confirmed bookings remain historical records.

Each offline Consultation run creates a different synthetic Arjun handle. The two previously reported Arjun rows were not both present in the audited databases, so their specific identities could not be verified. A shared display name alone is not a match.

Identity matches use normalized identifiers; conflicting matches go to review. Replay keys and conditional outbox claims protect simulated sends. Consent is checked again at delivery. Transient errors have bounded retries; recovery records can survive a database outage in a private local spool. These are not external exactly-once guarantees. [Guardrails](docs/guardrails.md) and [recovery instructions](docs/reliability.md) explain the limits. Use synthetic data and keep the demo on localhost.

## Offline tests

```powershell
.\.venv\Scripts\python.exe -m pytest -m "not live_gemini" -q
```

The offline suite covers the workflow, CRM, dashboard, recovery paths, and public demo isolation. It excludes the live connectivity test.

## Historical Gemini evaluation

The [dataset](evaluation/dataset.json) contains 45 synthetic cases: 8 development and 37 held out. Each prompt targeted the 37 held-out cases. **48/74 completed, 5 failed, and 21 were unattempted.** These results describe [earlier prompts and backend code](evaluation/analysis.md#benchmark-provenance), not current performance.

![Historical benchmark coverage and confusion matrices](docs/screenshots/evaluation.png)

| Result | v1 | v2 |
|---|---:|---:|
| Coverage | 23/37 | 25/37 |
| Classification accuracy | 13/17 (76.5%) | 15/18 (83.3%) |
| Hot recall | 9/10 | 9/10 |
| Action correctness | 10/23 (43.5%) | 8/25 (32.0%) |

Classification accuracy excludes incomplete and safety-only cases. Action correctness includes completed safety cases. Both prompts identified nine of ten Hot leads, but only four of the ten received slot offers with v1 and none with v2. No matched Cold cases were available. The evidence does not establish a winner. Billing was not measured.

Explore the [saved report](evaluation/results/controlled/report.md), [metrics and charts](evaluation/results/controlled/), and [case analysis](evaluation/analysis.md) without running a model.

## Next steps

The first priority is to reduce unnecessary questions without weakening safety checks. A hosted pilot also needs operator authentication, tenant isolation, retention limits, and delivery receipts. See the [product brief](docs/MINI_PRD.md) and [engineering reflection](docs/REFLECTION.md).

**AI assistance:** Codex assisted with implementation, testing, evaluation tooling, documentation, and verification. I did not write the entire project by hand.
