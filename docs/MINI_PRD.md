# Mini PRD: prioritizing inbound enquiries
**Problem.** An agency operator receives the same prospect through DMs and website forms. A spreadsheet can track names but does not reliably explain who needs a reply now, who already received one, or why a conversation must leave automation.

**Objective.** Give each actionable enquiry one traceable next step without sending unwanted outreach. A salesperson should be able to inspect the evidence for a recommendation and take ownership when automation is uncertain.

| User | Story | Acceptance signal |
|---|---|---|
| Intake operator | Capture either channel without copying fields into a second system. | Event replay leaves one logical action; matching identifiers preserve source history. |
| Sales representative | Find high-intent buyers and see what drove their score. | CRM shows score, signals, conversation and booking status. |
| Reviewer | Resolve sensitive enquiries without accidentally restarting outreach. | Review has context and notes; opt-out still blocks sends. |
| Evaluator | Compare prompt behavior without paying to replay completed cases. | Saved predictions, class support, actions and errors are inspectable offline. |

**Functional scope.** Normalize identity, extract qualification fields and grounded evidence, ask limited clarification questions, apply the documented weighted rubric, and offer simulated slots, follow up, park or escalate. Make duplicates, failures and unresolved work visible to operators.

**Non-functional requirements.** Keep credentials out of logs and source control. Separate synthetic demo data from benchmark runs. Bound retries and outbound volumes, check consent at send time, and retain a traceable event/action ID. Failed qualification must not be counted as a successful model prediction.

**Success measures.** Measure time from capture to first appropriate action (not simply first send); Hot recall among labelled Hot leads; correct action rate among completed cases; review acceptance among resolved tickets; and duplicate sends per replayed event. These are proposed operational measures, not production results. The partial historical benchmark observed 9/10 Hot recall for both prompts but only 10/23 and 8/25 correct actions. Reducing unnecessary clarification is a more immediate target than raising headline classification accuracy.

**Exclusions and risks.** No real messaging, calendar reservation, production authentication or conversion attribution. An unverified shared identifier can join the wrong records; hallucinated evidence can distort scoring; provider failures can bias evaluation coverage. Confidence is a heuristic.

**Roadmap.** First expand independent labels and finish Cold coverage with authorized quota. Next evaluate clarification necessity and review outcomes on development data. Before a pilot, add authenticated operator roles, retention policies and provider idempotency; validate outcomes with human reviewers before real outreach.
