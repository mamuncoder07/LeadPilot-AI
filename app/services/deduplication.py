"""Deterministic cross-channel lead deduplication and identity conflict detection."""

from dataclasses import dataclass
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Lead, LeadIdentity
from app.schemas import NormalizedLeadInput


@dataclass(frozen=True)
class IdentityCandidate:
    """A canonical identity key extracted from a normalized lead payload."""

    identity_type: str
    identity_value: str
    raw_value: Optional[str]


@dataclass
class IdentityMatchResult:
    """Result of checking normalized identity candidates against existing CRM leads."""

    primary_lead: Optional[Lead]
    conflicting_leads: list[Lead]
    matched_by: list[tuple[str, str, str]]  # (identity_type, identity_value, lead_id)

    @property
    def has_conflict(self) -> bool:
        return len(self.conflicting_leads) > 0


def extract_identity_candidates(normalized: NormalizedLeadInput) -> list[IdentityCandidate]:
    """Build ordered list of reliable identity keys for matching.

    Matching order prioritizes cross-channel verified identifiers (email, E.164 phone)
    followed by exact channel handles/IDs. Names are intentionally excluded so
    unrelated customers sharing a name are never merged.
    """
    candidates: list[IdentityCandidate] = []

    if normalized.normalized_email:
        candidates.append(
            IdentityCandidate(
                identity_type="email",
                identity_value=normalized.normalized_email,
                raw_value=normalized.email,
            )
        )
    if normalized.normalized_phone:
        candidates.append(
            IdentityCandidate(
                identity_type="phone",
                identity_value=normalized.normalized_phone,
                raw_value=normalized.phone,
            )
        )
    if normalized.instagram_user_id:
        candidates.append(
            IdentityCandidate(
                identity_type="instagram_user_id",
                identity_value=normalized.instagram_user_id,
                raw_value=normalized.instagram_user_id,
            )
        )
    if normalized.instagram_username:
        candidates.append(
            IdentityCandidate(
                identity_type="instagram_username",
                identity_value=normalized.instagram_username,
                raw_value=normalized.instagram_username,
            )
        )

    return candidates


def inspect_matching_leads(
    db: Session,
    candidates: list[IdentityCandidate],
) -> IdentityMatchResult:
    """Match all candidates and detect if verified identities point to different existing leads."""
    matched_leads_by_id: dict[str, Lead] = {}
    ordered_ids: list[str] = []
    matched_by: list[tuple[str, str, str]] = []

    for candidate in candidates:
        stmt = (
            select(Lead)
            .join(LeadIdentity, LeadIdentity.lead_id == Lead.id)
            .where(
                LeadIdentity.identity_type == candidate.identity_type,
                LeadIdentity.identity_value == candidate.identity_value,
            )
            .limit(1)
        )
        lead = db.scalar(stmt)
        if lead is not None:
            matched_by.append((candidate.identity_type, candidate.identity_value, lead.id))
            if lead.id not in matched_leads_by_id:
                matched_leads_by_id[lead.id] = lead
                ordered_ids.append(lead.id)

    if not ordered_ids:
        return IdentityMatchResult(primary_lead=None, conflicting_leads=[], matched_by=[])

    primary_lead = matched_leads_by_id[ordered_ids[0]]
    conflicting = [matched_leads_by_id[lid] for lid in ordered_ids[1:]]
    return IdentityMatchResult(
        primary_lead=primary_lead,
        conflicting_leads=conflicting,
        matched_by=matched_by,
    )


def find_matching_lead(
    db: Session,
    candidates: list[IdentityCandidate],
) -> Optional[Lead]:
    """Find an existing Lead matching any canonical identity candidate."""
    return inspect_matching_leads(db, candidates).primary_lead


def register_lead_identities(
    db: Session,
    lead: Lead,
    candidates: list[IdentityCandidate],
    source: str,
) -> None:
    """Persist any new identity tokens for a lead without violating uniqueness."""
    existing_stmt = select(LeadIdentity).where(LeadIdentity.lead_id == lead.id)
    existing_pairs = {
        (identity.identity_type, identity.identity_value)
        for identity in db.scalars(existing_stmt).all()
    }

    for candidate in candidates:
        pair = (candidate.identity_type, candidate.identity_value)
        if pair in existing_pairs:
            continue

        # Check if another lead already owns this identity token before inserting.
        owner_stmt = select(LeadIdentity).where(
            LeadIdentity.identity_type == candidate.identity_type,
            LeadIdentity.identity_value == candidate.identity_value,
        )
        if db.scalar(owner_stmt) is not None:
            continue

        try:
            with db.begin_nested():
                db.add(
                    LeadIdentity(
                        lead_id=lead.id,
                        identity_type=candidate.identity_type,
                        identity_value=candidate.identity_value,
                        raw_value=candidate.raw_value,
                        source=source,
                    )
                )
                db.flush()
            existing_pairs.add(pair)
        except IntegrityError:
            # Concurrent insert of same identity token; savepoint rolls back cleanly.
            continue
