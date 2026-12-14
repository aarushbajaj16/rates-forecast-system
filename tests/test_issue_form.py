"""The issue form and the parser must agree, or forecasts silently fail to parse."""
from pathlib import Path

import yaml

from boj.calendar import load_meetings
from boj.forecast_log import LABELS

FORM = yaml.safe_load((Path(__file__).parent.parent / ".github/ISSUE_TEMPLATE/forecast.yml").read_text())
FIELDS = [f for f in FORM["body"] if f["type"] != "markdown"]


def test_every_form_label_is_parsed():
    assert {f["attributes"]["label"] for f in FIELDS} == set(LABELS)


def test_every_meeting_option_is_on_the_official_calendar():
    meetings = load_meetings()
    menu = next(f for f in FIELDS if f["id"] == "meeting")["attributes"]["options"]
    assert all(opt.split()[0] in meetings for opt in menu)
    for opt in menu:
        assert meetings[opt.split()[0]].decision.strftime("%d %b %Y").lstrip("0") in opt


def test_form_has_no_version_field():
    assert not any("version" in f["attributes"]["label"].lower() for f in FIELDS)
