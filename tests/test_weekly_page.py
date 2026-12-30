import copy
from datetime import date

import pytest

from boj.config import load_yaml
from boj.weekly_page import build_page, contract_gaps, previous_view, since_then

DRAFT = load_yaml("scenarios_v1.yaml")
FROZEN = {**copy.deepcopy(DRAFT), "status": "frozen", "frozen_on": date(2026, 12, 29)}
SETTLE = {"202612": 98.5225, "202703": 98.315, "202706": 98.145, "202709": 98.075, "202712": 98.0325}
FIX = [{"date": f"2026-12-{d}", "tona": t} for d, t in
       [(16, 1.227), (17, 1.227), (18, 1.227), (21, 1.477), (22, 1.477), (23, 1.477), (24, 1.478), (25, 1.477), (28, 1.477)]]


def settlements(day="2026-12-29", shift=0.0):
    return [{"settlement_date": day, "contract_month": c, "settlement_price": p + shift} for c, p in SETTLE.items()]


def view(day="2026-12-29", vid="issue-20", created="2026-12-29T12:00:00Z", reason="weak US jobs"):
    mk = {"central": 0.4, "fast": 0.3, "late": 0.2, "downturn": 0.1}
    pts = {"central": -10, "fast": 0, "late": 0, "downturn": 10}
    return [{"view_id": vid, "created_at_utc": created, "forecaster": "Aarush", "scenarios_version": "1", "settlement_date": day,
             "scenario": k, "market_weight": w, "points": pts[k], "weight": w + pts[k] / 100, "reason": reason,
             "wrong_if": "strong US jobs"} for k, w in mk.items()]


def test_gap_is_the_moved_weight_times_the_difference_between_scenarios():
    rates = {"202712": {"central": 1.982, "fast": 2.485, "late": 1.731, "downturn": 0.978}}
    assert contract_gaps(view(), rates)["202712"] == pytest.approx(-10.04)


def test_page_shows_the_view_its_gap_and_what_would_prove_it_wrong():
    page = build_page(settlements(), FIX, FROZEN, view(), None)
    assert "-10.0" in page and "weak US jobs" in page and "strong US jobs" in page
    assert "December 2027 to March 2028" in page          # where the gap is biggest
    assert "DRAFT" not in page


def test_draft_page_is_clearly_labelled_and_works_without_a_view():
    page = build_page(settlements(), FIX, DRAFT, [], None)
    assert "DRAFT" in page and "Late and done" in page and "No view logged" in page


def test_previous_view_is_scored_by_whether_the_market_came_towards_it():
    # The view wanted lower rates; futures prices then rose 3bp, so rates fell 3bp.
    s = settlements() + settlements("2027-01-05", 0.03)
    text = since_then(view(), {"202712": -10.0, "202703": -2.5}, s, "2027-01-05")
    assert "3.0bp lower" in text and "towards" in text
    s = settlements() + settlements("2027-01-05", -0.02)
    assert "away from" in since_then(view(), {"202712": -10.0, "202703": -2.5}, s, "2027-01-05")


def test_previous_view_is_the_latest_one_on_older_prices():
    vs = view("2026-12-28", "issue-1", "2026-12-28T12:00:00Z") + view("2026-12-29", "issue-2") + view("2027-01-05", "issue-3", "2027-01-05T12:00:00Z")
    assert previous_view(vs, "2027-01-05")[0]["view_id"] == "issue-2"


def test_reason_text_cannot_break_the_page():
    page = build_page(settlements(), FIX, FROZEN, view(reason="a | b <script>x</script>\n# big"), None)
    assert "<script>" not in page and "\n# big" not in page
