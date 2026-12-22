# LeadPilot AI
A local sales workspace for a technology-services team. Instagram enquiries and website forms arrive in different formats; manually joining contacts and deciding whom to call can delay a promising sale. LeadPilot keeps the conversation, qualification evidence and next action in one CRM.

**What is real?** The FastAPI endpoints, LangGraph workflow, SQLite transactions and saved Gemini benchmark predictions are real. Instagram capture, outbound messages, Google Meet slot offers and confirmations are simulations. The offline demo uses a scripted client, not Gemini.

## Dashboard and key features
![Offline dashboard showing the four synthetic leads and their routing](docs/screenshots/overview.png)

Capture enquiries from two channels, match identities across events, inspect evidence behind each score, and confirm a simulated booking or review a flagged conversation. The evaluation view is separate from the demo CRM.

![Evaluation dashboard showing partial historical benchmark coverage](docs/screenshots/evaluation.png)

## Run the demo (Windows PowerShell)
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
Open http://127.0.0.1:8501 and verify http://127.0.0.1:8001/demo-mode returns `{"offline":true}`. In **Capture**, select Consultation, Vendor research, Student project or Prompt injection and click **Run scenario**. For Consultation, choose a slot and confirm it. Only extraction is scripted; each run creates a fresh synthetic identity. Custom enquiries normally use a scripted clarification. See the [recording script](docs/DEMO_SCRIPT.md). The default local database is `phase4-demo.db`; for a fresh rehearsal with unused slots, set `$env:LEADPILOT_DEMO_DB = Join-Path $env:TEMP ("leadpilot-" + [guid]::NewGuid() + ".db")` before starting Uvicorn. No key required.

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
| [docs](docs/) | Rubric, policies, PRD, demo and submission materials |

## Qualification and routing
The extractor proposes need, budget, timing, authority, company/location and contact details with evidence. Validation checks quotes and contradictory claims before scoring. The [rubric](docs/scoring_rubric.md) allocates 25 points each to fit and budget, 20 to urgency and 15 each to authority and intent. This prioritizes buyers with both a credible need and the ability to commission work.

Hot (75–100) normally gets simulated consultation slots; Warm (40–74) gets an approved follow-up; Cold (below 40) is parked. Missing critical information can trigger up to two questions; an explicit timeout operation allows conservative rescoring after 24 hours by default. A confidence heuristic below 0.70 can trigger review. It is not a calibrated probability. Clarification and safety gates take precedence over category. The two-question limit reduces friction; a day allows an asynchronous reply. The review threshold favors human checks when evidence is thin. Warm outreach is immediate when eligible; simulated delivery avoids contacting real people and requires no calendar access.

## Configuration and API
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

## Tests and evaluation
Offline tests: `.\.venv\Scripts\python.exe -m pytest -m "not live_gemini" -q`. A live smoke test is separate; it is not required to reproduce the demo. Inspect the [dataset](evaluation/dataset.json), [latest saved report](evaluation/results/controlled/report.md), [confusion matrices and metrics](evaluation/results/controlled/) and [failure analysis](evaluation/results/controlled/findings.md) without calling a provider.

Offline regression suite: **70 passed**, with the live connectivity test excluded. This checks application behavior, not live extraction quality.

45 synthetic scenarios: 8 development, 37 held out for each prompt. **48/74 completed, 5 failed, 21 unattempted**. These live Gemini results belong to an earlier implementation, not the current backend. See the [six changed implementation fingerprints](evaluation/analysis.md#benchmark-provenance). Accuracy excludes incomplete and safety-only cases; action accuracy includes completed safety cases.

| Result | v1 | v2 |
|---|---:|---:|
| Coverage | 23/37 | 25/37 |
| Classification accuracy | 13/17 (76.5%) | 15/18 (83.3%) |
| Hot recall | 9/10 | 9/10 |
| Action correctness | 10/23 (43.5%) | 8/25 (32.0%) |

Repeated transient errors stopped the controlled run. Cold coverage is zero for v1 and one for v2. On the same 16 classifiable completed cases the prompts got 12 and 13 correct. **No overall winner is justified.** Only 4/10 and 0/10 labelled Hot cases respectively reached slot offers. See the [verified metrics and dataset mapping](evaluation/analysis.md). Both prompts can correctly classify a Hot buyer and still ask an unnecessary question instead of offering slots. Billing was not measured. The scripts and checkpoints support inspection, not guaranteed identical live generations.

## Submission and next steps
Demo video: pending (not yet recorded).

[Requirement audit](docs/REQUIREMENTS_CHECKLIST.md) · [Mini PRD](docs/MINI_PRD.md) · [Reflection](docs/REFLECTION.md) · [Interview guide](docs/INTERVIEW_GUIDE.md) · [Submission checklist](docs/SUBMISSION_CHECKLIST.md).

Before production: validate consent and identity provenance, add operator authentication and retention controls, stress-test concurrent workers, and calibrate routing on independent labelled data. Complete Cold coverage before choosing a prompt.

**AI assistance:** Codex assisted with implementation, tests, evaluation tooling, documentation and verification. The repository is not represented as entirely hand-written by the candidate.
