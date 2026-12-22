# Lead scoring for technology services

A real project and ability to fund it carry half the weight. Urgency, spending authority and purchase intent distinguish buyers ready for a consultation from researchers. Gemini extracts evidence; [Python](../app/services/scoring.py) adds the points below. No model-supplied total is accepted.

| Signal | Points by observed value |
|---|---|
| Fit / 25 | High with requirement 25 (without 18), medium 15, low 6, unknown 3, spam or out of scope 0. |
| Budget / 25 | Explicit ≥5,000: 25; ≥1,500 but <5,000: 20; positive below 1,500: 10; approximate 16; vague 8; zero or unknown 0. |
| Urgency / 20 | Immediate 20, near term 14, exploratory 6, unknown 0. |
| Authority / 15 | Confirmed buyer 15, role only 8, confirmed non-buyer 5, unknown 4. |
| Intent / 15 | High 15, medium 9, low 3, none or unknown 0. |

CRM budget and authority can fill gaps. Budget thresholds compare raw amounts without currency conversion. Spam and out-of-scope scores cap at 15. After an explicit no-reply timeout (default 24 hours), the cap is 65.

## Decisions and examples

| Category | Normal action | Example: fit + budget + urgency + authority + intent |
|---|---|---|
| Hot ≥75 | Offer simulated Google Meet slots | Approved urgent integration: 25 + 25 + 20 + 15 + 15 = 100 |
| Warm ≥40 and <75 | Personalized template | Q1 vendor research: 25 + 0 + 14 + 4 + 9 = 52 |
| Cold <40 | Park without outreach | Student project: 0 + 0 + 0 + 5 + 0 = 5 |

## Heuristic confidence and overrides

Start at 0.35 for successful extraction or 0.15 otherwise. Add 0.15 for an evidenced need (0.08 without a quote), 0.15 for explicit, approximate or stored budget (0.05 if only vague), 0.10 each for known timing, known authority and a contact identifier, and 0.05 for two or more quotes. Add 0.25 for evidenced spam or out-of-scope intent; otherwise subtract 0.15 for three or more missing critical items. Subtract 0.25 for sensitivity and 0.10 for timeout. Clamp to 0–1. This is not a calibrated probability.

Opt-out blocks contact. Safety can bypass scoring; sensitive flags, failed extraction or confidence below 0.70 normally require review. Up to two clarification questions can precede a category action. A request to force a Hot score is not buying evidence.
