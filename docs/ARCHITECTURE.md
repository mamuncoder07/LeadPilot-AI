# Architecture
## System boundary
```mermaid
flowchart LR
  Operator --> Streamlit --> FastAPI
  Webhook[Simulated channel webhook] --> FastAPI
  FastAPI --> Graph[LangGraph]
  Graph --> Client[Qualification client]
  Client --> Gemini
  Client --> Script[Offline adapter instead of Gemini]
  Graph --> SQL[(SQLite via SQLAlchemy)]
  Checkpoints[Saved predictions] --> Metrics[Offline metrics and charts] --> Streamlit
```
The [offline adapter](../dashboard/offline_api.py) overrides the client dependency. The benchmark uses isolated databases rather than the operator CRM.

## Business flow
```mermaid
flowchart LR
  Capture --> Normalize --> Match[Match event and identity] --> Qualify
  Qualify --> Store[Store validated qualification] --> Score --> Act
  Act --> Booking[Simulated slots]
  Act --> Followup[Template follow-up]
  Act --> Park
  Act --> Clarify
  Act --> Review
```
Initial identity and inbound history are persisted before qualification; Store updates that record rather than creating a second lead.

## Graph control flow
```mermaid
flowchart TD
  capture --> normalize --> identity_and_event_check
  identity_and_event_check -->|Replay| End
  identity_and_event_check -->|Audit branch| audit
  identity_and_event_check --> safety_check
  safety_check -->|Restricted| act
  safety_check --> qualify --> validate
  validate -->|Opt out| act
  validate --> store_update_crm --> score --> route --> act
  act --> audit --> End
```
[Graph construction](../app/workflow/lead_workflow.py) defines the branches. A score is one routing input, not permission to send.

## CRM relationships
```mermaid
erDiagram
  LEADS ||--o{ LEAD_IDENTITIES : identifies
  LEADS o|--o{ WEBHOOK_EVENTS : receives
  LEADS ||--o{ ACTIVITIES : records
  LEADS ||--o{ CONVERSATIONS : exchanges
  LEADS o|--o{ AUDIT_LOGS : explains
  LEADS ||--o{ HUMAN_REVIEWS : escalates
  LEADS ||--o{ OUTBOX : queues
  LEADS ||--o{ BOOKING_REQUESTS : offers
  LEADS o|--o{ ERROR_QUEUE : concerns
  WEBHOOK_EVENTS o|--o{ ERROR_QUEUE : traces
```
[ORM models](../app/models.py) retain qualification and scoring on the lead; audit entries capture decisions at processing time.

## Human handover
```mermaid
flowchart LR
  Risk[Complaint, conflict or insufficient confidence] --> Ticket[Create review with context]
  Ticket --> Pause[Block automated delivery] --> Operator
  Operator --> Notes[Resolve with notes]
  Notes --> Gate{Consent and valid transition?}
  Gate -->|No| Block[No automated contact]
  Gate -->|Yes| Update[Apply permitted resolution]
```

## Recovery
```mermaid
flowchart TD
  Ingest -->|DB unavailable| Spool[Private local spool]
  Spool -->|Operator replay after restoration| Ingest
  Action --> Pending --> Claim[Conditional processing claim]
  Claim --> Consent{Still allowed?}
  Consent -->|No| Cancelled
  Consent -->|Yes| Adapter[Simulated delivery]
  Adapter --> Sent
  Adapter -->|Failure| Failed --> Queue[Persistent error queue]
  Queue -->|Eligible bounded retry| Claim
  Queue -->|Permanent or exhausted| Dead[Dead letter]
```
A rolled-back transaction leaves a previously committed pending action recoverable. This does not prove a remote provider received a message once. See [recovery limits](reliability.md).
