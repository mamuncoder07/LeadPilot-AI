"""Saved evidence only: never import or invoke the live evaluation runner."""
import json

import altair as alt
import streamlit as st

from dashboard.components import BLUE, MINT, badge, card, grid, icon, pair, section, track, ui
from dashboard.data import benchmark_rows


def matrix(version, stats):
    labels = ["Hot", "Warm", "Cold", "Unscored"]
    cells = '<div class="matrix"><small>Actual ↓</small>' + "".join(f'<b>{s}</b>' for s in labels)
    for name, row in zip(labels, stats["matrix"]):
        cells += f'<b>{name}</b>'
        for pred, count in zip(labels, row):
            color = "39,193,161" if name == pred else "226,100,112"
            intensity = min(.54, .16 + count / max(sum(row), 1) * .38)
            bg = f"rgba({color},{intensity})" if count else "#19273b"
            cells += (f'<div class="cell" style="background:{bg}" '
                      f'title="Actual {name}, predicted {pred}: {count}">{count}</div>')
    return card(section(f"{version} · Confusion matrix", "bars") +
                '<small>Columns show predictions · counts, not percentages</small>' + cells + '</div>')


def evaluation(directory):
    path = next((p / "metrics.json" for p in (directory / "controlled", directory / "partial", directory)
                 if (p / "metrics.json").exists()), None)
    if path is None:
        st.info("No saved benchmark available.")
        return
    data = json.loads(path.read_text(encoding="utf-8"))
    complete = sum(s["complete"] for s in data.values())
    planned = sum(s["planned"] for s in data.values())
    failed = sum(s["failed"] for s in data.values())
    if complete < planned:
        ui(f'<div class="warning">{icon("alert")}<span><b>Partial benchmark</b> · {failed} failed and '
           f'{planned-complete-failed} unattempted evaluations excluded from quality metrics. '
           'Unequal coverage does not establish a winner.</span></div>')
    ui(card(track("Benchmark coverage", complete, planned, MINT,
                  f" / {planned} · {complete/planned:.1%}" if planned else "") +
            '<small>Historical Gemini predictions only. Demo runs are excluded. Safety-only cases have no category label.</small>'))
    paired = path.with_name("paired.json")
    if paired.exists() and st.toggle("Compare matched completions only"):
        data = json.loads(paired.read_text(encoding="utf-8"))
    cards, rows, matrices = [], [], []
    for (version, stats), color in zip(data.items(), (MINT, BLUE)):
        heading = (f'<div class="row">{section("Prompt " + version, "bars")}'
                   f'{badge(str(stats["complete"]) + " / " + str(stats["planned"]) + " completed")}</div>')
        details = ""
        for metric, (hits, total) in benchmark_rows(stats).items():
            rate = hits / total if total else None
            pct = f"{rate:.1%}" if total else "N/A"
            if metric in ("Accuracy", "Hot recall", "Correct action"):
                details += pair(metric, f'<small>{hits} / {total}</small> &nbsp; <strong style="color:{color}">{pct}</strong>')
            if total:
                rows.append(dict(prompt=version, metric=metric, rate=rate, cases=f"{hits} / {total}"))
        cards.append(card(heading + details))
        matrices.append(matrix(version, stats))
    ui(grid(*cards))
    ui(section("Quality comparison", "bars"))
    if rows:
        hover = alt.selection_point(fields=["metric"], on="pointerover", clear="pointerout")
        chart = alt.Chart(alt.Data(values=rows)).mark_bar(cornerRadiusTopLeft=5, cornerRadiusTopRight=5).encode(
            x=alt.X("metric:N", sort=None, title=None, axis=alt.Axis(
                labelAngle=0, labelLimit=110,
                labelExpr="datum.label === 'Correct action' ? 'Action' : "
                          "datum.label === 'Field matches' ? 'Fields' : datum.label",
            )),
            xOffset="prompt:N",
            y=alt.Y("rate:Q", title=None, scale=alt.Scale(domain=[0, 1]), axis=alt.Axis(format=".0%", tickCount=5)),
            color=alt.Color("prompt:N", scale=alt.Scale(range=[MINT, BLUE]), legend=alt.Legend(title=None, orient="top")),
            opacity=alt.condition(hover, alt.value(1), alt.value(.55)),
            tooltip=["prompt:N", "metric:N", "cases:N", alt.Tooltip("rate:Q", format=".1%")],
        ).add_params(hover).properties(height=185, background="transparent").configure_axis(
            gridColor="#25344a", labelColor="#b7c8dc", domain=False, tickSize=0, labelPadding=8
        ).configure_legend(labelColor="#e0eafe").configure_view(stroke=None)
        st.altair_chart(chart, width="stretch", theme=None)
    ui(grid(*matrices))
    ui(card(section("Failure analysis and limits", "alert") +
            '<p>Cases 8 (v1) and 10 (v2) missed Hot after budget and authority evidence was lost. '
            'In case 3 both prompts identified Hot but asked for clarification instead of offering slots.</p>'
            '<div class="muted">Cold support is insufficient for a reliable comparison. Field matches cover budget and authority only. '
            'Timing includes pacing and retries. Billed cost per lead is unavailable.</div>'))
