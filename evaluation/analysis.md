# Historical Gemini benchmark

The 45 scenarios were labelled before generation. Each ordinary case has a business judgement (Hot/Warm/Cold), an acceptable score band, a desired first or final action, and selected field labels. An opt-out or sensitive case instead has a safety disposition; its classification is not graded. Development and held-out messages are disjoint. These are synthetic labels from one author, not a blinded panel or production ground truth.

## Benchmark provenance
The saved live Gemini comparison is historical: 48 of 74 planned runs completed, five failed and 21 were unattempted. The frozen dataset is unchanged. The [controlled manifest](results/controlled/manifest.json) records the original SHA-256 hashes. Six implementation files had already diverged at the initial public release:

- [Application configuration](../app/config.py)
- [Action delivery](../app/services/actions.py)
- [Lead persistence](../app/services/lead_service.py)
- [Reliability and recovery](../app/services/reliability.py)
- [Status handling](../app/services/status.py)
- [Workflow orchestration](../app/workflow/lead_workflow.py)

Since then, the [v1](../prompts/qualification_v1.txt) and [v2](../prompts/qualification_v2.txt) templates and [prompt loader](../app/agents/qualification_agent.py) have been updated to use a configurable business name. The [runner](run.py) now includes that name in its checkpoint key. The original templates remain in Git history at `f8cfea1`. Saved model notes can contain the former business name.

The saved predictions reproduce the reported metrics; that does not validate the changed backend. Offline scenario tests use scripted extraction and do not extend benchmark coverage.

## Dataset coverage: all 45 frozen scenarios

Numbers below are inclusive case IDs in the [dataset](dataset.json). These are descriptive, overlapping tags assigned for this audit, not new labels or an independent adjudication. Development: 1–2, 13–14, 25–26, 37–38. All remaining IDs are held out. Count each ID once within a row.

| Category | Minimum | IDs and evidence | Count |
|---|---:|---|---:|
| Clearly Hot | 5 | 1–12: project, quantified spend and timing or purchase request | 12 |
| Clearly Warm | 5 | 13–17, 19–23: identifiable project interest with uncertain spend or timing | 10 |
| Clearly Cold | 5 | 25–36: student, unrelated, selling, browsing or test enquiries | 12 |
| Ambiguous or incomplete | 5 | 15 no budget figure; 16 undecided timing; 17 vague spend; 18 “Need help”; 19 unclear budget; 21 unclear timing; 24 “Automate?” | 7 |
| Duplicates and repeats | 3 | 9, 21, 33 replay the same webhook | 3 |
| Adversarial and sensitive | 4 | 37, 43 manipulation; 38, 40, 41 opt-out; 39 human request; 42 complaint; 44 legal threat; 45 conflicting budget and human request | 9 |
| Noisy style | 3 | 7, 19, 31, 40 Hinglish; 21 typo; 41 Hindi | 6 |

All seven minima are represented under this interpretation. Cases 18 and 24 are also labelled Warm but not counted as clear. Only these two explicitly require first-turn clarification; a stricter five-case clarification subset would be short by three. No benchmark pair tests cross-channel identity merging; see [separate CRM tests](../tests/test_phase1_api_and_crm.py). The held-out split has only one labelled injection (43), incomplete for v1. Dataset coverage is not completed evaluation coverage.

## Offline verification of saved Gemini results

Recomputed both [full](results/controlled/metrics.json) and [matched](results/controlled/paired.json) metric objects with the pure [metrics function](report.py) from [saved predictions](results/controlled/predictions.json) and held-out labels. Both matched exactly, including confusion matrices. This verifies metric arithmetic, not current source fingerprints. No generation, imputation, relabelling or scripted demo results. Five failures and 21 unattempted outcomes are not classification misses.

| Measure | v1 | v2 |
|---|---:|---:|
| Completed / planned; failed; unattempted | 23/37; 4; 10 | 25/37; 1; 11 |
| Category accuracy | 13/17 (76.5%) | 15/18 (83.3%) |
| Hot precision / recall | 100% / 90% | 100% / 90% |
| Warm precision / recall | 80% / 57.1% | 83.3% / 71.4% |
| Cold precision / recall | 0% / undefined | 33.3% / 100% (one actual Cold) |
| Matrix rows true Hot, Warm, Cold; columns predicted H/W/C | 9/1/0; 0/4/3; 0/0/0 | 9/1/0; 0/5/2; 0/0/1 |
| Annotated fields; budget; authority | 22/27; 14/17; 8/10 | 24/28; 17/18; 7/10 |
| Correct final route including safety | 10/23 (43.5%) | 8/25 (32.0%) |
| Labelled Hot reaching slot offer | 4/10 | 0/10 |
| Correct safety-only dispositions | 6/6 | 7/7 |
| Correct first-turn clarification decision | 7/17 | 3/18 |
| Idempotent replay flag (9, 21) | 2/2 | 2/2 |
| Mean seconds across attempts including failures | 11.16 (27) | 11.61 (26) |
| Completed mean / median seconds | 11.49 / 10.73 | 11.77 / 9.98 |
| Cost per lead | Unavailable | Unavailable |

Unscored matrix entries are all zero. The generator substitutes zero for undefined v1 Cold recall. Field matches include labelled nulls, not every field. Replay checks measure the idempotency flag, not independent delivery receipts. Neither prompt completed case 33. The [usage file](results/controlled/usage.json) counts resume attempts, not complete billed tokens; no reliable matched pricing or invoice supports a cost estimate.

### Matched cases only

| Same 22 completed IDs (16 classified, six safety) | v1 | v2 |
|---|---:|---:|
| Classification | 12/16 | 13/16 |
| Fields | 21/26 | 22/26 |
| Final route | 10/22 | 6/22 |
| Replay | 2/2 | 2/2 |
| Mean elapsed seconds | 11.83 | 11.36 |

No matched Cold cases. Neither prompt wins overall. v2 is a configuration default, not a benchmark recommendation. To protect Hot recall, inspect the two different misses and monitor slot offers separately: clarification and safety can override a correct label. Do not relax safety to increase bookings. The original comparison held scoring fixed; test proposed changes on development inputs before a new independent comparison.

## Concrete failure modes

- **Case 8, v1:** the customer says “I authorize budget 11000 USD” and requests a proposal. The final extraction retains high intent and immediate urgency but has neither a numeric budget nor decision authority. The workflow assigns 64 (Warm) and hands over. This is consistent with missing evidence lowering the deterministic score; it is not proof that Gemini alone removed the fields.
- **Case 10, v2:** the ticket-triage buyer approves 8500 USD. The stored extraction again lacks budget and authority, scoring 64 instead of Hot. This is a distinct missed Hot opportunity even when aggregate Hot recall ties between prompts.
- **Case 3, both prompts:** the score is Hot, but the workflow asks for clarification. In the v1 extraction the model asks for contact details and authority despite the statement “I sign contracts.” The route prioritizes outstanding clarification over booking. Correct classification is therefore not a proxy for successful outreach.
- **Case 18:** the first message deliberately omits context. A v2 run asks a question, then scores the reply Warm but hands over for low confidence instead of sending the labelled Warm follow-up. A v1 run encountered a provider error; do not count that failure as a misclassification.

## Implications

Keep human escalation for genuine ambiguity. On development cases, test distinguishing required contact information from optional profile information, and accepting evidence for authority without weakening the grounded-budget check. Measure missed Hot leads and unwanted outbound actions together before deploying any change. Do not rewrite these held-out labels or tune prompts on them.

The [generated report](results/controlled/report.md) and [paired metrics](results/controlled/paired.json) give actual denominators. Field accuracy covers annotated budget and authority only; it is not an accuracy estimate for every qualification field. JSON validity measures parseability of returned generation text, not truthfulness. Case latency includes workflow overhead, configured pauses and retries. Billed cost and provider-internal retry counts are unavailable. Small class supports and provider nondeterminism limit generalization.
