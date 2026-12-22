# Phase 4 controlled resume: partial results

The sequential worker spent three generation attempts (two v1, one v2) and exited at its second transient failure. No transport retries were enabled. Neither failure establishes quota exhaustion. Earlier checkpoints were read, never rewritten. No prompt or scoring rule changed.

| Prompt | Completed | Failed cases (latest outcome) | Never attempted |
|---|---:|---|---:|
| v1 | 23/37 | 18, 27, 28, 43 | 10 |
| v2 | 25/37 | 22 | 11 |

Case 27 was the first previously missing Cold prediction: v2 assigned 4/100 and parked the lead. Its v1 counterpart failed at generation, as did v1 on case 28. These are availability failures, not classification errors. V1 still has zero completed examples labelled Cold; v2 has one. The increase in unpaired v2 macro F1 mainly reflects the newly represented class and is not evidence of a better prompt.

Hot recall remains 9/10 for each prompt, yet fewer than half of completed scenarios reached their labelled action. See the [case-level analysis](../../analysis.md) for missed budget/authority evidence and unnecessary clarification. Validate improvements on development examples only. Use the [paired metrics](paired.json) for direct comparisons, not differences between unequal coverage sets.
