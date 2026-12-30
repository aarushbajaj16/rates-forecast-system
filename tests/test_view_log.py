import copy
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
import yaml

from boj.config import load_yaml
from boj.view_log import LABELS, ViewRejected, build_view_rows, parse_moves

CFG = copy.deepcopy(load_yaml("scenarios_v1.yaml"))
CFG.update(status="frozen", frozen_on=date(2027, 1, 3))
NOW = datetime(2027, 1, 5, 12, 0, tzinfo=timezone.utc)
WEIGHTS = [{"settlement_date": d, "scenarios_version": "1", "scenario": k, "weight": w, "computed_at_utc": f"{d}T09:00:00Z"}
           for d, ws in {"2027-01-04": (".5", ".2", ".2", ".1"), "2027-01-05": (".4", ".3", ".2", ".1")}.items()
           for k, w in zip(("central", "fast", "late", "downturn"), ws)]


def issue(moves="downturn +10\ncentral -10", reason="US jobs report was very weak", wrong="Next US jobs report is strong",
          created="2027-01-05T11:00:00Z", login="aarushbajaj16"):
    body = f"### Forecaster\n\nAarush\n\n### Points to move\n\n{moves}\n\n### Reason\n\n{reason}\n\n### What would prove me wrong\n\n{wrong}\n"
    return {"number": 20, "title": "View: ", "body": body, "created_at": created, "user": {"login": login}, "html_url": "u"}


def rows(**kw):
    return {r["scenario"]: r for r in build_view_rows(issue(**kw), CFG, WEIGHTS, NOW)}


def test_view_starts_from_the_latest_market_weights_and_moves_points():
    r = rows()
    assert float(r["central"]["weight"]) == pytest.approx(0.3) and float(r["downturn"]["weight"]) == pytest.approx(0.2)
    assert r["fast"]["weight"] == r["fast"]["market_weight"] == 0.3
    assert r["fast"]["settlement_date"] == "2027-01-05" and r["fast"]["view_id"] == "issue-20"
    assert sum(x["weight"] for x in r.values()) == pytest.approx(1)


def test_only_market_weights_public_before_the_issue_are_used():
    assert rows(created="2027-01-05T08:00:00Z")["central"]["settlement_date"] == "2027-01-04"


def test_agreeing_with_the_market_needs_no_moves():
    assert all(r["points"] == 0 for r in rows(moves="_No response_").values())


@pytest.mark.parametrize("kw,msg", [
    (dict(moves="downturn +10"), "add up to 0"),
    (dict(moves="recession +10\ncentral -10"), "recession"),
    (dict(moves="fast +20\ndownturn -20"), "below 0"),
    (dict(moves="central ten"), "central ten"),
    (dict(moves="central +5\ncentral -5"), "twice"),
    (dict(reason="_No response_"), "reason"),
    (dict(wrong=""), "prove"),
    (dict(login="stranger"), "stranger"),
])
def test_bad_views_are_rejected_with_a_clear_message(kw, msg):
    with pytest.raises(ViewRejected, match=msg):
        rows(**kw)


def test_no_view_is_logged_on_draft_scenarios():
    with pytest.raises(ViewRejected, match="draft"):
        build_view_rows(issue(), load_yaml("scenarios_v1.yaml"), WEIGHTS, NOW)


def test_scenario_names_work_as_well_as_keys():
    assert parse_moves("Late and done: +5\n- Central -5", CFG["scenarios"]) == {"late": 5.0, "central": -5.0}


def test_form_and_parser_agree():
    form = yaml.safe_load((Path(__file__).parent.parent / ".github/ISSUE_TEMPLATE/view.yml").read_text())
    assert {f["attributes"]["label"] for f in form["body"] if f["type"] != "markdown"} == set(LABELS)
    assert form["title"].startswith("View:")
