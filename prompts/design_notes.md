# Qualification Prompt Pack — Design Notes

## Shared Output Contract

Both `qualification_v1.txt` and `qualification_v2.txt` target the exact same Pydantic schema (`QualificationExtraction` in `app/schemas.py`). Keeping the schema identical allows controlled A/B comparison in evaluation without changing downstream scoring or workflow code.

Both templates use `{{BUSINESS_NAME}}` for the operator’s business, configured with `BUSINESS_NAME` (default: LeadPilot AI). This differs from the [historical benchmark](../evaluation/analysis.md#benchmark-provenance). The name is operator configuration, not a field extracted from a prospect.

## Version History

### `v1` (`prompts/qualification_v1.txt`)
- **Design**: Minimal, direct zero-shot structured extraction instructions.
- **Role**: Baseline prompt for evaluating how well the model extracts fields, abstains on missing values, and flags sensitive cases with minimal scaffolding.
- **Expected Trade-offs**: Lower input token count and latency, but higher risk of inconsistent enum boundaries (`budget_clarity`, `timeline_urgency`) or susceptibility to tricky prompt injections wrapped in business context.

### `v2` (`prompts/qualification_v2.txt`)
- **Design**: Hardened extraction prompt featuring:
  1. Explicit `<UNTRUSTED_LEAD_DATA>` XML-style delimiter fencing around all user-supplied text.
  2. Explicit enumeration definitions for `service_relevance`, `budget_clarity`, and `timeline_urgency`.
  3. Two contrasting few-shot examples (a clean Hot B2B lead and an adversarial prompt-injection attempt).
  4. Strict rule requiring verbatim quotes in `evidence` and `[]` clarifying questions when a case is sensitive/spam/opt-out.
- **Role**: Default production prompt (`QUALIFICATION_PROMPT_VERSION=v2`), designed to maximize extraction precision, evidence grounding, and injection resistance.

## Safety Boundary

- The LLM **never** assigns `Hot / Warm / Cold` or triggers actions directly. It only extracts structured evidence and flags.
- Deterministic Python rules (`app/services/scoring.py`) compute the numeric score and classification, and Python guardrails (`app/services/safety.py`, `app/services/status.py`) control routing and human handover.
- LLM-extracted email/phone values are recorded for qualification visibility, **never** used to auto-merge unrelated CRM identities across leads.
