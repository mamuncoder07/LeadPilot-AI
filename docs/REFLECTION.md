# Engineering reflection

## A score is not a next action

A buyer can describe an urgent project and still need a human response. LeadPilot separates those decisions: the extractor identifies evidence, Python calculates the score, and the workflow checks consent, risk, and missing information before acting. An operator can trace the recommendation back to the conversation.

The [historical Gemini evaluation](../evaluation/analysis.md) exposed a gap between recognizing a buyer and helping one. In case 3, both variants produced a Hot score but asked another question instead of offering a consultation. Both identified nine of ten labelled Hot leads. Only four received slot offers with v1 and none with v2. The next experiment should distinguish information needed to book a call from details that can wait until the call.

## What the evidence supports

The benchmark predates changes to the prompts and backend. Only 48 of 74 runs completed; five failed and 21 were never attempted. The matched cases included no Cold leads. Attempts averaged 11.16 seconds for v1 and 11.61 for v2, including pacing, retries, and failures. These timings do not isolate inference latency. Incomplete billing data prevents a reliable cost estimate.

Scripted extraction makes replay, recovery, and opt-out behavior easy to test offline. It cannot show how a model handles unfamiliar language or whether a message reached a real customer. A hosted pilot would need independent labels, operator access controls, tenant isolation, retention limits, and delivery receipts. Measure correct actions and unwanted contact alongside classification accuracy.

Codex assisted with implementation, tests, evaluation runs, and documentation.
