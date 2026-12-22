"""Streamlit workspace backed solely by the existing LeadPilot HTTP API."""
from collections import Counter
from html import escape
import os
from pathlib import Path
import sys
from uuid import uuid4
from secrets import token_hex

import httpx
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dashboard.components import (
    BLUE, GOLD, LILAC, MINT, ROSE, TONES, badge, card, donut, empty, grid, icon,
    label, pair, person, safe, section, stamp, table, track, ui,
)
from dashboard.data import booking_rows, crm_rows, overview_counts, pipeline_counts, validated_requirement
from dashboard.scenarios import SCENARIOS, enquiry
from dashboard.evaluation_view import evaluation
from app.guardrails.security import mask_pii_in_text

PUBLIC_DEMO = os.getenv("LEADPILOT_PUBLIC_DEMO") == "1"

PAGES = {
    "Overview": ("space_dashboard", "Lead volume, automation and the work that needs attention."),
    "Lead CRM": ("group", "Explore customer conversations, qualification evidence and next steps."),
    "Capture": ("add_circle", "Run a synthetic enquiry through the local qualification workflow."),
    "Operations": ("inbox", "Manage handovers and inspect simulated deliveries and failures."),
    "Evaluation": ("monitoring", "Compare saved Gemini results on held-out enquiries."),
}


@st.cache_resource
def client(url):
    return httpx.Client(base_url=url, timeout=90, trust_env=False)


def api(path, payload=None):
    try:
        url = "http://127.0.0.1:8001"
        headers = {}
        if PUBLIC_DEMO:
            url = "http://127.0.0.1:18081"
            headers["X-Demo-Session"] = st.session_state.setdefault("_demo_token", token_hex(32))
        else:
            url = os.getenv("LEADPILOT_API_URL", url)
        http = client(url)
        response = http.request("GET" if payload is None else "POST", path, headers=headers, json=payload)
        if PUBLIC_DEMO and response.status_code in (429, 503, 404):
            st.warning("Demo busy, session expired or action limit reached. Wait a moment or reload for a fresh session.")
            st.stop()
        if path == "/demo-mode" and response.status_code == 404:
            return {"offline": False}
        response.raise_for_status()
        return response.json()
    except httpx.HTTPError as exc:
        code = getattr(getattr(exc, "response", None), "status_code", None)
        st.error(f"Request failed ({code or 'connection unavailable'}). Check the local API and form values.")
        st.stop()


def collect(path):
    rows = []
    while True:
        page = api(f"{path}?limit=200&offset={len(rows)}")
        rows.extend(page)
        if len(page) < 200:
            return rows


def navigate(page):
    st.session_state.page = page


def navigation():
    view = st.session_state.setdefault("page", "Overview")
    with st.sidebar:
        ui(f'<div class="logo"><span class="mark">{icon("plane", 24)}</span>'
           '<span>LeadPilot <em>AI</em></span></div><div class="eyebrow">WORKSPACE</div>')
        with st.container(key="navigation"):
            for name, (symbol, _) in PAGES.items():
                st.button(name, icon=f":material/{symbol}:", width="stretch",
                          type="primary" if name == view else "secondary",
                          on_click=navigate, args=(name,))
        ui(f'<div class="note"><b>{icon("shield", 16)} &nbsp; Simulation only</b><br>'
           'Demo scenarios use scripted extraction. Messages and Google Meet bookings stay local.</div>')
    return view


def overview(leads):
    counts = overview_counts(leads)
    colors = [MINT, ROSE, LILAC, GOLD, BLUE]
    symbols = ["people", "fire", "check", "sun", "snow"]
    cards = []
    for (key, count), color, symbol in zip(counts.items(), colors, symbols):
        cards.append(f'<div class="card kpi" style="--tone:{color}"><div class="row">'
                     f'<strong>{count:,}</strong><span class="glyph">{icon(symbol, 21)}</span></div>'
                     f'<div class="label">{key}</div></div>')
    ui(grid(*cards, extra="kpis"))
    if not leads:
        ui(card(section("Your workspace is ready", "plane") +
                empty("Run a synthetic scenario in Capture to populate this overview. No sample totals are preloaded.")))
        st.button("Open Capture", type="primary", on_click=navigate, args=("Capture",))
        return
    n = len(leads)
    categories = Counter(r.get("lead_category") or "Unscored" for r in leads)
    parts = [(key, categories[key], TONES[key]) for key in ("Hot", "Warm", "Cold", "Unscored")
             if key != "Unscored" or categories[key]]
    legend = "".join(f'<div class="legend"><i class="dot" style="--tone:{color}"></i>{key}<b>{v}</b> <small>{v/n:.0%}</small></div>'
                     for key, v, color in parts)
    distribution = card(section("Lead distribution", "pie") + '<div class="distribution">' +
                        donut(parts, n, n, "Leads") + f'<div>{legend}</div></div>'
                        '<small>Hover a segment for its share.</small>')
    sources = Counter(r["source"] for r in leads)
    source_bars = ""
    for key, color, sym in [("instagram", LILAC, "camera"), ("website", MINT, "globe")]:
        v = sources[key]
        source_bars += track(f'{icon(sym, 16)} &nbsp;{key.title()}', v, n, color,
                             f' <span class="muted">· {v/n:.0%}</span>')
    source = card(section("Lead sources", "bars") + '<div style="margin:auto 0">' + source_bars +
                  '</div><small>First channel per resolved lead</small>')
    sent = api("/outbox")
    stages = pipeline_counts(leads, {r["lead_id"] for r in sent if r["status"] == "SENT"})
    steps = "".join(track(k, v, n, color) for (k, v), color in
                    zip(stages.items(), [MINT, "#39ccbe", "#4bbade", BLUE]))
    pipeline = card(section("Automation pipeline", "flow") + f'<div class="steps">{steps}</div>'
                    '<small>Contacted: sent in latest 200 outbox rows</small>')
    ui(grid(distribution, source, pipeline, extra="charts"))
    # There is no aggregate booking endpoint. Read current bookings, not offers inferred from scores.
    bookings = [b for r in leads for b in booking_rows(r, api(f"/leads/{r['id']}/bookings"))]
    reviews = collect("/human-reviews")
    events = []
    for lead in leads[:20]:
        activities = api(f"/leads/{lead['id']}/activities")
        if activities:
            events.append((max(activities, key=lambda row: row["id"]), lead))
    recent = ""
    for event, lead in sorted(events, key=lambda x: x[0]["id"], reverse=True)[:5]:
        recent += (f'<div class="entry">{person(lead)}<div class="fill muted">{label(event["activity_type"])}</div>'
                   f'{badge(lead["status"])}<small>{stamp(event["created_at"])}</small></div>')
    activity = card(section("Recent lead activity") + (recent or empty("No activity yet.")) +
                    '<small>Latest event per lead · first 20 CRM records · UTC</small>')
    reviews_open = sum(r["status"] in ("PENDING", "IN_REVIEW") for r in reviews)
    booked = Counter(r["status"] for r in bookings)
    ops = card(section("Bookings & review", "calendar") +
               pair("Confirmed consultations", booked["CONFIRMED"]) +
               pair("Outstanding offers", booked["SLOTS_OFFERED"] + booked["REJECTED_UNAVAILABLE"]) +
               pair("Inactive offers", booked["INACTIVE"]) +
               pair("Open human reviews", reviews_open) +
               pair("Opted out", sum(r["opted_out"] for r in leads)) +
               pair("Handed over", sum(r["status"] == "HANDED_OVER" for r in leads)))
    ui(grid(activity, ops, extra="split"))
    st.caption("Historical Hot includes retained Hot scores. Contactable excludes opt-outs, handovers and closed leads. Message limits still apply.")
    with st.expander("Recent leads"):
        lead_table(leads[:20])


def lead_table(rows):
    ui(table(["Lead", "Source", "Category", "Score", "Status", "Owner", "Updated · UTC"], [
        [person(r), label(r["source"]), badge(r["lead_category"] or "Unscored"),
         f'<b>{r["lead_score"]:g}</b> / 100' if r["lead_score"] is not None else "—",
         badge(r["status"]), safe(r.get("owner") or "Unassigned"), stamp(r["updated_at"])]
        for r in rows], "No leads match these filters."))


def qualification(record):
    category = record["lead_category"] or "Unscored"
    score = record.get("lead_score")
    tone = TONES.get(category, MINT)
    ring = donut([("Score", score or 0, tone)], 100, f"{score:g}" if score is not None else "—", "out of 100")
    confidence = record.get("confidence")
    confidence_text = f"{confidence:.0%}" if confidence is not None else "—"
    summary = (f'<div class="distribution" style="margin:18px 0">{ring}<div>{badge(category)}'
               f'<div style="margin:10px 0">{badge(record["status"])}</div>'
               f'<small>Heuristic confidence · {confidence_text}</small></div></div>')
    info = (record.get("qualification_data") or {}).get("extraction") or {}
    budget = info.get("budget_amount") if info.get("budget_amount") is not None else record.get("budget")
    currency = info.get("budget_currency") or record.get("currency") or ""
    dm = info.get("is_decision_maker")
    if dm is None:
        dm = record.get("is_decision_maker")
    fields = (f'<small>Validated requirement</small><div><b>{safe(validated_requirement(record))}</b></div>' +
              pair("Budget", f"{safe(currency)} {budget:,.0f}" if budget is not None else "Unknown") +
              pair("Timeline", safe(info.get("timeline") or record.get("timeline") or "Unknown")) +
              pair("Decision-maker", {True: "Yes", False: "No", None: "Unknown"}[dm]))
    signals = record.get("score_signals") or []
    bars = "".join(track(label(s["signal"]), s["points"], s["max_points"], MINT,
                         f' / {s["max_points"]:g}') for s in signals)
    ui(grid(card(section("Qualification", "check") + summary + fields),
            card(section("Score breakdown", "bars") + '<div style="margin-top:22px">' +
                 (bars or empty("No scoring signals.")) + '</div><small>' +
                 safe((record.get("score_reason") or "No score recorded").replace("_", " ")) + '</small>')))
    with st.expander("Signal rationale and CRM reference"):
        st.text("Lead ID: " + record["id"])
        for signal in signals:
            st.text(mask_pii_in_text(signal.get("rationale") or "No rationale supplied"))


def history(record):
    messages = api(f"/leads/{record['id']}/conversations")
    chat = ""
    for m in messages:
        out = m["direction"] == "outbound"
        who = "LeadPilot · simulated" if out else "Customer · inbound"
        chat += (f'<div class="bubble {"out" if out else ""}"><small>{who} · {stamp(m["created_at"])}</small>'
                 f'<br>{safe(m["message_text"])}</div>')
    if not any(m["direction"] == "outbound" for m in messages):
        chat += '<small>No outbound message recorded.</small>'
    events = "".join(f'<div class="event"><b>{label(a["activity_type"])}</b><br>'
                     f'<small>{stamp(a["created_at"])} UTC</small><div class="muted">{safe(a["summary"])}</div></div>'
                     for a in sorted(record["activities"], key=lambda r: r["id"], reverse=True))
    ui(grid(card(section("Conversation", "chat") + chat),
            card(section("Workflow timeline") + f'<div class="timeline">{events}</div>'), extra="split"))


def booking_panel(record, allow_reply=False):
    path = f"/leads/{record['id']}"
    bookings = booking_rows(record, api(path + "/bookings"))
    for booking in bookings:
        status = booking["status"]
        ui(card(f'<div class="row">{section("Simulated Google Meet", "calendar")}{badge(status)}</div>' +
                (f'<div class="quote">{safe(booking["confirmed_slot_label"])}</div>' if status == "CONFIRMED" else
                 '<small>Inactive consultation offer · retained for history only</small>' if status == "INACTIVE"
                 else f'<small>Updated {stamp(booking["updated_at"])} UTC</small>')))
        if allow_reply and status in ("SLOTS_OFFERED", "REJECTED_UNAVAILABLE"):
            slots = {s["label"]: s["slot_id"] for s in booking["offered_slots"]}
            choice = st.selectbox("Simulated Google Meet slot", list(slots), key=f"slot-{booking['id']}")
            if st.button("Confirm simulated booking", icon=":material/event_available:", key=f"confirm-{booking['id']}"):
                if PUBLIC_DEMO:
                    reply = api(path + "/confirm/" + slots[choice], {})
                else:
                    reply = api(path + "/reply", {"message": f"Please confirm {slots[choice]}"})
                if reply["booking_confirmed"]:
                    st.rerun()
                st.warning("Slot unavailable. Try another offered time.")
    if not bookings and not allow_reply:
        st.caption("No simulated bookings for this lead.")


def crm(leads):
    left, middle, right = st.columns([2, 1, 1])
    search = left.text_input("Search leads", placeholder="Name, company or lead ID",
                             max_chars=64 if PUBLIC_DEMO else None).strip().casefold()
    rows = crm_rows(leads, middle.selectbox("Source", ["All", "instagram", "website"]),
                    right.selectbox("Category", ["All", "Hot", "Warm", "Cold", "Unscored"]))
    ids = {r["id"] for r in rows}
    filtered = [r for r in leads if r["id"] in ids and
                search in " ".join([r["id"], r.get("name") or "", r.get("company") or ""]).casefold()]
    lead_table(filtered)
    if not filtered:
        return
    choices = {r["id"]: f'{mask_pii_in_text(r.get("name") or "Lead")} · {r["source"].title()} · {r["id"][:8]}' for r in filtered}
    selected = st.selectbox("Lead detail", list(choices), format_func=choices.get)
    record = api(f"/leads/{selected}")
    ui(card(f'<div class="row">{person(record)}{badge(record["status"])}</div>' +
            pair("Company", safe(record.get("company") or "Not provided")) +
            pair("Channels", safe(" · ".join(record.get("source_history") or [record["source"]]).title())) +
            pair("Owner", safe(record.get("owner") or "Unassigned")) +
            pair("Opted out", "Yes" if record["opted_out"] else "No")))
    qualification(record)
    booking_panel(record)
    history(record)


def capture():
    st.caption("Scripted LLM extraction · real local scoring and persistence · simulated messages and Google Meet")
    if PUBLIC_DEMO:
        preset = st.container()
    else:
        preset, custom = st.tabs(["Synthetic scenarios", "Custom enquiry"])
    with preset:
        scenario = st.session_state.setdefault("scenario", next(iter(SCENARIOS)))
        with st.container(key="scenarios"):
            options = [("event_available", "consult", "Hot"), ("travel_explore", "vendor", "Warm"),
                       ("school", "student", "Cold"), ("shield", "injection", "Adversarial")]
            for col, name, (symbol, key, kind) in zip(st.columns(4), SCENARIOS, options):
                with col.container(key=key):
                    st.button(f"**{kind}**  \n{name}", icon=f":material/{symbol}:", width="stretch",
                              type="primary" if scenario == name else "secondary",
                              on_click=st.session_state.update, args=({"scenario": name},))
        channel, name, message = SCENARIOS[scenario]
        ui(card(f'<div class="row">{person({"name": name})}{badge(channel.title())}</div>'
                f'<div class="quote">{escape(message)}</div>', "preview"))
        if st.button("Run scenario", type="primary", icon=":material/play_arrow:"):
            if PUBLIC_DEMO:
                result = api("/scenario/" + scenario, {})
            else:
                source, payload = enquiry(scenario)
                result = api("/webhooks/" + source, payload)
            st.session_state[scenario] = (result["lead"]["id"], result["workflow"])
        if scenario in st.session_state:
            lead_id, workflow = st.session_state[scenario]
            record = api(f"/leads/{lead_id}")
            action = label(workflow.get("action_taken") or workflow["route_taken"])
            ui(card(f'<div class="row">{section(action, "pulse")}{badge(record["status"])}</div>'
                    f'<small>Initial route: {label(workflow["route_taken"])} · Current CRM status shown · {lead_id[:8]}</small>'))
            if workflow["human_review_created"]:
                for t in collect("/human-reviews"):
                    if t["lead_id"] == lead_id:
                        ui(card(section("Human review", "shield") + pair(safe(t["reason"]), badge(t["status"]))))
            booking_panel(record, allow_reply=True)
            qualification(record)
            history(record)
    if PUBLIC_DEMO:
        return
    with custom:
        st.caption("Use synthetic data only. Unmatched enquiries use a scripted clarification unless safety takes precedence.")
        source = st.radio("Simulated channel", ["instagram", "website"], horizontal=True)
        with st.form("capture"):
            identity = st.text_input("Synthetic username" if source == "instagram" else "Synthetic email", key=source)
            message = st.text_area("Enquiry")
            if st.form_submit_button("Submit enquiry", type="primary"):
                if not identity.strip() or not message.strip():
                    st.warning("Enter a synthetic identity and an enquiry.")
                else:
                    response = api("/webhooks/" + source, {"event_id": uuid4().hex, "message": message,
                                   ("username" if source == "instagram" else "email"): identity})
                    st.success(f"Captured: {response['lead']['id']}")


def operations():
    reviews, outbox, errors = collect("/human-reviews"), api("/outbox"), collect("/error-queue")
    pending = {r["id"]: r for r in reviews if r["status"] in ("PENDING", "IN_REVIEW")}
    ui(grid(*[
        card(f'<div class="row"><span class="glyph" style="--tone:{tone}">{icon(symbol)}</span>'
             f'<strong style="font-size:25px">{value}</strong></div><div class="muted">{title}</div>')
        for title, value, symbol, tone in [
            ("Awaiting review", len(pending), "shield", GOLD),
            ("Sent · latest 200", sum(r["status"] == "SENT" for r in outbox), "plane", MINT),
            ("Errors in queue", len(errors), "alert", ROSE),
        ]
    ], extra="queues"))
    tabs = st.tabs([f"Human review · {len(pending)} open", f"Outbox · {len(outbox)}", f"Errors · {len(errors)}"])
    with tabs[0]:
        ui(table(["Ticket", "Lead ID", "Reason", "Priority", "Status", "Owner"], [
            [f'#{t["id"]}', safe(t["lead_id"][:8]), safe(t["reason"].replace("_", " ")), label(t["priority"]),
             badge(t["status"]), safe(t["assigned_to"] or "Unassigned")] for t in reviews],
            "No review tickets. Sensitive enquiries will appear here."))
        if pending:
            ticket = st.selectbox("Review ticket", list(pending),
                                  format_func=lambda k: f'#{k} · Lead {pending[k]["lead_id"][:8]}')
            selected = pending[ticket]
            with st.form(f"review-{ticket}"):
                ui(section("Resolve human review", "shield") + f'<div class="quote">{safe(selected["reason"].replace("_", " "))}</div>')
                notes = "Reviewed in synthetic demo." if PUBLIC_DEMO else st.text_area(
                    "Resolution notes", max_chars=1000, placeholder="Document the decision and next step.")
                st.caption("Resolution records a decision. It does not grant consent to contact the customer.")
                if st.form_submit_button("Resolve ticket", type="primary"):
                    if not notes.strip():
                        st.warning("Resolution notes are required.")
                    else:
                        api(f"/human-reviews/{ticket}/resolve", {"resolution_notes": notes.strip()})
                        st.rerun()
        elif reviews:
            st.success("No open tickets remain.")
    with tabs[1]:
        st.caption("Latest 200 local deliveries. Sent means simulated, not received by an external provider.")
        ui(table(["ID", "Lead ID", "Action", "Status", "Retries", "Next retry · UTC"], [
            [r["id"], safe(r["lead_id"][:8]), label(r["action_type"]), badge(r["status"]),
             r["retry_count"], stamp(r["next_retry_at"])] for r in outbox], "No deliveries have been queued."))
    with tabs[2]:
        ui(table(["ID", "Stage", "Issue", "Status", "Retries", "Next retry · UTC"], [
            [r["id"], label(r["stage"]), safe(r["error_type"]), badge(r["status"]),
             r["retry_count"], stamp(r["next_retry_at"])] for r in errors], "No errors in the queue."))


st.set_page_config(page_title="LeadPilot AI", page_icon=":material/near_me:", layout="wide")
st.html(ROOT / "dashboard/style.css")
view = navigation()
if PUBLIC_DEMO:
    st.caption("Private synthetic session · 16 actions · expires after 10 minutes of inactivity. Reloading starts over.")
offline = view == "Evaluation" or api("/demo-mode").get("offline") is True
mode = "Saved results" if view == "Evaluation" else "Offline demo" if offline else "Connected API"
ui(f'<div class="head"><div><div class="title" role="heading" aria-level="1">{view}</div>'
   f'<div class="muted">{PAGES[view][1]}</div></div>'
   f'<span class="badge mode"><i class="dot"></i>{mode}</span></div>')
if view == "Evaluation":
    evaluation(ROOT / "evaluation/results")
else:
    if view == "Capture" and not offline:
        st.error("Connect the offline demo API to continue.")
        st.stop()
    if view == "Overview":
        overview(collect("/leads"))
    elif view == "Lead CRM":
        crm(collect("/leads"))
    elif view == "Capture":
        capture()
    else:
        operations()
