from collections import Counter


def overview_counts(leads):
    categories = Counter(row.get("lead_category") or "Unscored" for row in leads)
    hot = [r for r in leads if r.get("lead_category") == "Hot"]
    return {
        "Total leads": len(leads),
        "Historical Hot": len(hot),
        "Contactable Hot": sum(contactable(r) for r in hot),
        "Warm leads": categories["Warm"],
        "Cold leads": categories["Cold"],
    }


def pipeline_counts(leads, sent_ids):
    """Cumulative qualification milestones, not a conversion forecast."""
    qualified = [r for r in leads if (r.get("qualification_data") or {}).get("extraction_succeeded")]
    scored = [r for r in qualified if r.get("lead_score") is not None]
    return {
        "Captured": len(leads),
        "Qualified": len(qualified),
        "Scored": len(scored),
        "Contacted": sum(r["id"] in sent_ids for r in scored),
    }


def benchmark_rows(stats):
    hot = (stats.get("classification") or {}).get("Hot", {})
    support = int(hot.get("support", 0))
    return {
        "Accuracy": (stats["accuracy"]["correct"], stats["accuracy"]["total"]),
        "Hot recall": (stats["matrix"][0][0], support),
        "Correct action": (stats["action"]["correct"], stats["action"]["total"]),
        "Field matches": (stats["fields"]["correct"], stats["fields"]["total"]),
        "Safety": (stats["safety"]["correct"], stats["safety"]["total"]),
    }


def validated_requirement(lead):
    """Never treat legacy CRM message text as an extracted field."""
    data = lead.get("qualification_data") or {}
    if data.get("extraction_succeeded"):
        return (data.get("extraction") or {}).get("business_requirement") or "Not extracted"
    return "Not extracted"


def contactable(lead):
    return not lead.get("opted_out") and lead["status"] not in {"OPTED_OUT", "HANDED_OVER", "CLOSED"}


def booking_rows(lead, bookings):
    # Older databases can still contain open offers for blocked leads.
    return [
        dict(row, status="INACTIVE")
        if not contactable(lead) and row["status"] in {"SLOTS_OFFERED", "REJECTED_UNAVAILABLE"}
        else row for row in bookings
    ]


def crm_rows(leads, source="All", category="All"):
    columns = ("id", "source", "lead_category", "lead_score", "status", "owner", "updated_at")
    return [{key: lead.get(key) for key in columns} for lead in leads
            if source in ("All", lead["source"]) and category in ("All", lead.get("lead_category") or "Unscored")]


def public_rows(records, columns):
    return [{key: row.get(key) for key in columns} for row in records]
