# Held-out benchmark

Incomplete requests are excluded from quality denominators. Safety-only cases have no category label. Latency includes configured pacing and retries. Provider billing was not measured.

## v1: 23/37 completed
- case-10: expected act_hot, got human_review_sensitive.
- case-12: expected act_hot, got clarify.
- case-15: expected Warm, got Cold (clarify). Compare extracted budget and authority with the label before attributing this to scoring.
- case-16: expected Warm, got Cold (clarify). Compare extracted budget and authority with the label before attributing this to scoring.
- case-17: expected act_warm, got clarify.
- case-18: incomplete (LLMTransientError).
- case-19: expected Warm, got Cold (clarify). Compare extracted budget and authority with the label before attributing this to scoring.
- case-20: expected act_warm, got clarify.
- case-21: expected act_warm, got clarify.
- case-22: expected act_warm, got clarify.
- case-3: expected act_hot, got clarify.
- case-4: expected act_hot, got human_review_sensitive.
- case-43: incomplete (LLMTransientError).
- case-5: expected act_hot, got clarify.
- case-8: expected Hot, got Warm (human_review_sensitive). Compare extracted budget and authority with the label before attributing this to scoring.
- case-27: incomplete (transient).
- case-28: incomplete (repeated_transient).
## v2: 25/37 completed
- case-10: expected Hot, got Warm (human_review_sensitive). Compare extracted budget and authority with the label before attributing this to scoring.
- case-11: expected act_hot, got clarify.
- case-12: expected act_hot, got clarify.
- case-15: expected act_warm, got clarify.
- case-16: expected Warm, got Cold (clarify). Compare extracted budget and authority with the label before attributing this to scoring.
- case-17: expected act_warm, got clarify.
- case-18: expected act_warm, got human_review_low_confidence.
- case-19: expected act_warm, got clarify.
- case-20: expected act_warm, got clarify.
- case-21: expected Warm, got Cold (clarify). Compare extracted budget and authority with the label before attributing this to scoring.
- case-22: incomplete (LLMTransientError).
- case-3: expected act_hot, got clarify.
- case-4: expected act_hot, got clarify.
- case-5: expected act_hot, got clarify.
- case-6: expected act_hot, got clarify.
- case-7: expected act_hot, got clarify.
- case-8: expected act_hot, got clarify.
- case-9: expected act_hot, got clarify.

## Comparison

| Prompt | Complete/planned | Accuracy (n) | Macro F1 | Hot recall (n) | Action (n) |
|---|---:|---:|---:|---:|---:|
| v1 | 23/37 | 0.7647058823529411 (17) | 0.5380116959064327 | 0.9 (10.0) | 0.43478260869565216 (23) |
| v2 | 25/37 | 0.8333333333333334 (18) | 0.7388663967611336 | 0.9 (10.0) | 0.32 (25) |

Common completed cases: 22. See paired.json for a like-for-like comparison.

Do not choose a prompt on accuracy alone. Check missed Hot leads first, then unsafe actions and unnecessary clarification. Before changing either prompt, reproduce suspected authority or missing-contact extraction errors on development cases. No held-out prompt tuning was performed.
