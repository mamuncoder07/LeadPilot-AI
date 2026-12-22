"""Deterministic, explainable lead scoring and calibrated confidence engine."""

from typing import Optional

from app.config import get_settings
from app.models import Lead
from app.schemas import LeadScoringResult, QualificationExtraction, ScoreSignalDetail


def _score_business_fit(extraction: QualificationExtraction) -> ScoreSignalDetail:
    fit_points = {
        "high": 25.0,
        "medium": 15.0,
        "low": 6.0,
        "unknown": 3.0,
        "out_of_scope": 0.0,
        "spam": 0.0,
    }
    points = fit_points[extraction.service_relevance]
    if extraction.service_relevance == "high" and not extraction.business_requirement:
        points = 18.0
        rationale = "High service fit implied, though requirement summary is sparse."
    else:
        rationale = f"Service relevance classified as '{extraction.service_relevance}'."

    return ScoreSignalDetail(
        signal="business_requirement_and_fit",
        points=points,
        max_points=25.0,
        rationale=rationale,
    )


def _score_budget(
    extraction: QualificationExtraction,
    verified_budget: Optional[float],
) -> ScoreSignalDetail:
    amount = extraction.budget_amount if extraction.budget_amount is not None else verified_budget
    clarity = extraction.budget_clarity
    if clarity == "unknown" and verified_budget is not None:
        clarity = "explicit"

    if clarity == "explicit" and amount is not None:
        if amount >= 5000:
            points = 25.0
            rationale = f"Explicit budget >= 5,000 ({amount:g})."
        elif amount >= 1500:
            points = 20.0
            rationale = f"Explicit mid-tier budget ({amount:g})."
        elif amount > 0:
            points = 10.0
            rationale = f"Explicit small budget ({amount:g})."
        else:
            points = 0.0
            rationale = "Zero budget stated."
    elif clarity == "range_or_approximate":
        points = 16.0
        rationale = "Approximate budget range provided."
    elif clarity == "mentioned_vague":
        points = 8.0
        rationale = "Budget mentioned vaguely without concrete figure."
    else:
        points = 0.0
        rationale = "Budget is unknown."

    return ScoreSignalDetail(
        signal="budget_clarity_and_readiness",
        points=points,
        max_points=25.0,
        rationale=rationale,
    )


def _score_timeline(extraction: QualificationExtraction) -> ScoreSignalDetail:
    timeline_points = {
        "immediate": (20.0, "Immediate timeline (<= 4 weeks / urgent)."),
        "near_term": (14.0, "Near-term timeline (1-3 months)."),
        "exploratory": (6.0, "Exploratory or long-term timeline."),
        "none_or_unknown": (0.0, "Timeline is unknown."),
    }
    points, rationale = timeline_points[extraction.timeline_urgency]
    return ScoreSignalDetail(
        signal="timeline_and_urgency",
        points=points,
        max_points=20.0,
        rationale=rationale,
    )


def _score_decision_maker(
    extraction: QualificationExtraction,
    verified_is_dm: Optional[bool],
) -> ScoreSignalDetail:
    is_dm = (
        extraction.is_decision_maker
        if extraction.is_decision_maker is not None
        else verified_is_dm
    )
    if is_dm is True:
        points = 15.0
        rationale = (
            f"Confirmed decision-maker ({extraction.decision_maker_role})."
            if extraction.decision_maker_role
            else "Confirmed decision-maker."
        )
    elif is_dm is False:
        points = 5.0
        rationale = "Confirmed non-decision-maker / researcher."
    elif extraction.decision_maker_role:
        points = 8.0
        rationale = f"Role mentioned ({extraction.decision_maker_role}) without explicit sign-off authority."
    else:
        points = 4.0
        rationale = "Decision-making authority is unknown."

    return ScoreSignalDetail(
        signal="decision_making_authority",
        points=points,
        max_points=15.0,
        rationale=rationale,
    )


def _score_intent(extraction: QualificationExtraction) -> ScoreSignalDetail:
    intent_points = {
        "high": (15.0, "Strong purchase intent (call/proposal/kickoff requested)."),
        "medium": (9.0, "Moderate purchase intent (evaluating options)."),
        "low": (3.0, "Low/casual browsing intent."),
        "none": (0.0, "No purchase intent."),
        "unknown": (0.0, "Purchase intent unknown."),
    }
    points, rationale = intent_points[extraction.purchase_intent]
    return ScoreSignalDetail(
        signal="purchase_intent",
        points=points,
        max_points=15.0,
        rationale=rationale,
    )


def compute_calibrated_confidence(
    lead: Lead,
    extraction: QualificationExtraction,
    *,
    extraction_succeeded: bool,
    sensitive_indicators: list[str],
    conservative_timeout: bool = False,
) -> float:
    """Compute calibrated confidence in [0, 1] from evidence completeness and validation."""
    confidence = 0.35 if extraction_succeeded else 0.15

    if extraction.business_requirement and any(
        ev.field == "business_requirement" for ev in extraction.evidence
    ):
        confidence += 0.15
    elif extraction.business_requirement:
        confidence += 0.08

    if extraction.budget_clarity in {"explicit", "range_or_approximate"} or lead.budget is not None:
        confidence += 0.15
    elif extraction.budget_clarity == "mentioned_vague":
        confidence += 0.05

    if extraction.timeline_urgency != "none_or_unknown" or lead.timeline:
        confidence += 0.10

    if extraction.is_decision_maker is not None or lead.is_decision_maker is not None:
        confidence += 0.10

    if lead.normalized_email or lead.normalized_phone or lead.instagram_username:
        confidence += 0.10

    if len(extraction.evidence) >= 2:
        confidence += 0.05

    if extraction.service_relevance in {"spam", "out_of_scope"} and len(extraction.evidence) >= 1:
        # Clear out-of-scope/spam leads with verbatim evidence do not need budget/timeline
        # to be confidently parked as Cold.
        confidence += 0.25
    elif len(extraction.missing_critical_info) >= 3:
        confidence -= 0.15

    if sensitive_indicators:
        confidence -= 0.25

    if conservative_timeout:
        confidence -= 0.10

    return round(max(0.0, min(1.0, confidence)), 2)


def score_lead(
    lead: Lead,
    extraction: QualificationExtraction,
    *,
    extraction_succeeded: bool = True,
    sensitive_indicators: Optional[list[str]] = None,
    conservative_timeout: bool = False,
    confidence_threshold: Optional[float] = None,
) -> LeadScoringResult:
    """Compute deterministic Hot/Warm/Cold classification and calibrated confidence."""
    settings = get_settings()
    threshold = (
        confidence_threshold
        if confidence_threshold is not None
        else settings.confidence_handover_threshold
    )
    all_sensitive = sorted(set(sensitive_indicators or []) | set(extraction.sensitive_indicators))

    signals = [
        _score_business_fit(extraction),
        _score_budget(extraction, lead.budget),
        _score_timeline(extraction),
        _score_decision_maker(extraction, lead.is_decision_maker),
        _score_intent(extraction),
    ]
    raw_total = sum(s.points for s in signals)

    # Anti-inflation guard: spam/out-of-scope leads are capped at Cold (<= 15)
    capped = False
    if extraction.service_relevance in {"spam", "out_of_scope"}:
        raw_total = min(raw_total, 15.0)
        capped = True

    if conservative_timeout:
        # Conservative timeout penalty when customer did not respond to clarification
        raw_total = min(raw_total, 65.0)

    numeric_score = round(max(0.0, min(100.0, raw_total)), 2)
    if numeric_score >= 75.0:
        category = "Hot"
    elif numeric_score >= 40.0:
        category = "Warm"
    else:
        category = "Cold"

    confidence = compute_calibrated_confidence(
        lead,
        extraction,
        extraction_succeeded=extraction_succeeded,
        sensitive_indicators=all_sensitive,
        conservative_timeout=conservative_timeout,
    )

    requires_human_review = bool(all_sensitive) or (not extraction_succeeded) or (
        confidence < threshold
    )

    top_parts = [f"{s.signal}={s.points:g}/{s.max_points:g}" for s in signals]
    reason = f"{category} ({numeric_score:g}/100): " + ", ".join(top_parts)
    if capped:
        reason += f" [capped due to {extraction.service_relevance}]"
    if conservative_timeout:
        reason += " [conservative timeout scoring]"

    return LeadScoringResult(
        numeric_score=numeric_score,
        category=category,
        reason=reason,
        confidence=confidence,
        signals=signals,
        evidence=extraction.evidence,
        requires_human_review=requires_human_review,
    )
