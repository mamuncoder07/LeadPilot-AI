"""Presentation primitives. Escape CRM text before inserting it into markup."""
from datetime import datetime
from html import escape

import streamlit as st

from app.guardrails.security import mask_pii_in_text

MINT, BLUE, GOLD, ROSE, LILAC = "#49e1b6", "#70acff", "#ffc16d", "#ff8588", "#b598ff"
TONES = {
    "Hot": ROSE, "Warm": GOLD, "Cold": BLUE, "Unscored": "#98abc6",
    "HANDED_OVER": LILAC, "OPTED_OUT": ROSE, "PARKED": BLUE, "PENDING": GOLD,
    "IN_REVIEW": LILAC, "FAILED": ROSE, "DEAD_LETTER": ROSE, "INACTIVE": "#b6bfd2",
    "OPEN": GOLD, "CANCELLED": ROSE, "REJECTED_UNAVAILABLE": GOLD,
}
PATHS = {
    "plane": "M3 10 21 3 14 21 10 14 3 10Z M10 14 21 3",
    "people": "M15 21v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2 M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0 M16 4a3.5 3.5 0 0 1 0 7 M17 14q5 1 5 7",
    "fire": "M12 2Q9 8 7 10L6 7Q0 16 8 21Q16 25 20 16Q22 10 15 5L15 10Z M12 13q-6 6 0 9 6-3 0-9Z",
    "check": "M21 11v1a9 9 0 1 1-6-8 M9 11l3 3L21 4",
    "sun": "M17 12a5 5 0 1 1-10 0 5 5 0 1 1 10 0 M12 2v2 M12 20v2 M2 12h2 M20 12h2 M5 5l1.5 1.5 M17.5 17.5 19 19 M5 19l1.5-1.5 M17.5 6.5 19 5",
    "snow": "M12 2v20 M3.34 7l17.32 10 M3.34 17 20.66 7 M9 4l3 3 3-3 M9 20l3-3 3 3 M3 10l4-1-1-4 M21 14l-4 1 1 4 M3 14l4 1-1 4 M21 10l-4-1 1-4",
    "pie": "M10 3a9 9 0 1 0 11 11H10Z M14 2v8h8a9 9 0 0 0-8-8",
    "bars": "M3 4v16h18 M7 15V9 M12 15V4 M17 15v-3",
    "flow": "M3 4h18l-7 9v6l-4 2v-8Z",
    "pulse": "M2 12h5l3-9 4 18 3-9h5",
    "calendar": "M3 5h18v16H3Z M7 3v4 M17 3v4 M3 10h18 M8 15l3 3 5-5",
    "chat": "M4 4h16v13H9l-5 4Z M8 9h8 M8 13h4",
    "shield": "M12 2 4 5v6q0 7 8 11 8-4 8-11V5Z M9 12l2 2 4-5",
    "alert": "M12 3 2 21h20Z M12 10v4 M12 17v.1",
    "globe": "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0 M3 12h18 M12 3q-8 9 0 18 8-9 0-18",
    "camera": "M8 3h8q5 0 5 5v8q0 5-5 5H8q-5 0-5-5V8q0-5 5-5 M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0 M17 7h.2",
}


def icon(name, size=19):
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24" aria-hidden="true" '
            f'fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
            f'stroke-linejoin="round"><path d="{PATHS[name]}"/></svg>')


def ui(body):
    st.markdown(f'<div class="lp">{body}</div>', unsafe_allow_html=True)


def safe(value):
    if value is None:
        return "—"
    # Keep even multi-paragraph input inside the escaped HTML text node.
    return escape(mask_pii_in_text(str(value))).replace("\r", "").replace("\n", "&#10;")


def label(value):
    return safe(str(value).replace("_", " ").capitalize())


def stamp(value):
    return datetime.fromisoformat(value).strftime("%d %b · %H:%M") if value else "—"


def badge(value):
    return (f'<span class="badge" style="--tone:{TONES.get(value, MINT)}">'
            f'<i class="dot"></i>{label(value)}</span>')


def section(title, symbol="pulse"):
    return f'<div class="section">{icon(symbol)}{title}</div>'


def card(content, extra=""):
    return f'<div class="card {extra}">{content}</div>'


def grid(*items, extra=""):
    return f'<div class="grid {extra}">{"".join(items)}</div>'


def empty(text):
    return f'<div class="empty">{text}</div>'


def pair(key, value):
    return f'<div class="pair"><span>{key}</span><b>{value}</b></div>'


def track(name, value, total, color=MINT, suffix=""):
    fraction = 100 * value / total if total else 0
    return (f'<div class="track"><div class="row"><span>{name}</span><b>{value:g}{suffix}</b></div>'
            f'<div class="bar"><i style="--tone:{color};width:{fraction:.3f}%"></i></div></div>')


def donut(parts, total, headline, caption):
    arcs, offset = [], 0
    for name, count, color in parts:
        if not count or not total:
            continue
        pct = 100 * count / total
        gap = min(0.9, pct / 5) if pct < 100 else 0
        title = f"{name}: {count:g} ({pct:.1f}%)"
        arcs.append(f'<circle class="slice" cx="60" cy="60" r="49" stroke="{color}" pathLength="100" '
                    f'stroke-dasharray="{pct-gap} 100" stroke-dashoffset="{-offset}" '
                    f'tabindex="0" aria-label="{title}"><title>{title}</title></circle>')
        offset += pct
    return ('<div class="donut"><svg viewBox="0 0 120 120" fill="none" stroke-width="12">'
            '<g transform="rotate(-90 60 60)"><circle cx="60" cy="60" r="49" stroke="#25364d"/>'
            + "".join(arcs) + f'</g></svg><div class="center"><b>{headline}</b><span>{caption}</span></div></div>')


def table(columns, rows, fallback):
    if not rows:
        return empty(fallback)
    headers = "".join(f"<th>{x}</th>" for x in columns)
    body = "".join("<tr>" + "".join(f'<td class="{cls}">{v}</td>' for v, cls in zip(row, [
        "wrap" if col in ("Reason", "Issue") else "" for col in columns
    ])) + "</tr>" for row in rows)
    return (f'<div class="scroll" tabindex="0"><table class="data"><thead><tr>{headers}</tr>'
            f'</thead><tbody>{body}</tbody></table></div>')


def person(row):
    name = row.get("name") or "Lead " + row["id"][:6]
    return (f'<div class="item"><span class="avatar" style="--tone:{TONES.get(row.get("lead_category"), MINT)}">'
            f'{escape(name[0].upper())}</span><b>{safe(name)}</b></div>')
