"""UI helpers and Streamlit interactions, with no network or provider calls."""
from pathlib import Path

import httpx
from streamlit.testing.v1 import AppTest

from dashboard.components import donut, safe
from dashboard.data import benchmark_rows, overview_counts, pipeline_counts

APP = Path(__file__).resolve().parents[1] / "dashboard" / "app.py"


def test_dashboard_counts_include_blocked_history_and_zero_scores():
    leads = [
        dict(id=str(i), lead_category=category, status=status, opted_out=status == "OPTED_OUT",
             lead_score=score, qualification_data={"extraction_succeeded": score is not None})
        for i, (category, status, score) in enumerate([
            ("Hot", "FOLLOW_UP_SENT", 94), ("Hot", "OPTED_OUT", 90),
            ("Hot", "HANDED_OVER", 88), ("Cold", "PARKED", 0),
            ("Warm", "SCORED", 58), (None, "NEW", None),
        ])
    ]
    assert overview_counts(leads) == {"Total leads": 6, "Historical Hot": 3,
                                      "Contactable Hot": 1, "Warm leads": 1, "Cold leads": 1}
    assert pipeline_counts(leads, {"0", "1", "5"}) == {
        "Captured": 6, "Qualified": 5, "Scored": 5, "Contacted": 2}
    assert not any(overview_counts([]).values())


def test_benchmark_uses_individual_denominators():
    stats = {"classification": {"Hot": {"support": 4}}, "matrix": [[3, 1, 0]],
             "accuracy": {"correct": 6, "total": 9}, "action": {"correct": 2, "total": 12},
             "fields": {"correct": 11, "total": 14}, "safety": {"correct": 10, "total": 12}}
    assert benchmark_rows(stats) == {"Accuracy": (6, 9), "Hot recall": (3, 4),
                                    "Correct action": (2, 12), "Field matches": (11, 14),
                                    "Safety": (10, 12)}


def test_display_escapes_markup_and_masks_contact_details():
    rendered = safe("<script>alert(1)</script>\n\ncustomer@example.org")
    assert "<script>" not in rendered and "customer@example.org" not in rendered
    assert "\n" not in rendered and "&lt;script&gt;" in rendered


def test_donut_keyboard_labels_and_empty_state():
    assert "Hot: 1 (25.0%)" in donut([("Hot", 1, "#fff")], 4, 4, "Leads")
    assert 'class="slice"' not in donut([], 0, 0, "Leads")


def test_capture_fails_closed_without_offline_marker(monkeypatch):
    requests = []

    def fake_send(self, request, **kwargs):
        requests.append(request.method)
        if request.url.path == "/demo-mode":
            return httpx.Response(404, request=request)
        assert request.url.path == "/leads"
        return httpx.Response(200, request=request, json=[])

    monkeypatch.setattr(httpx.Client, "send", fake_send)
    app = AppTest.from_file(str(APP), default_timeout=15).run()
    assert not app.exception
    next(b for b in app.sidebar.button if b.label == "Capture").click().run()
    assert not app.exception
    assert app.error and "offline demo API" in app.error[0].value
    assert not any(b.label == "Run scenario" for b in app.button)
    assert set(requests) == {"GET"}
