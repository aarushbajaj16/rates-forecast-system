"""Signal issues -> data/signals.csv, on made-up issues rendered the way GitHub renders issue forms."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from boj.config import load_yaml
from boj.signal_log import (LEAK_LABELS, OTHER_LABELS, TONE_LABELS, SignalRejected, append_row,
                            build_row, main, parse_published)
from boj.update import load_rulebook, load_signals

ROOT = Path(__file__).parent.parent
RULEBOOK = load_yaml("rulebook_v1.yaml")
SIGNALS = set(RULEBOOK["signals"])
NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def render(fields: dict) -> str:
    return "\n\n".join(f"### {k}\n\n{v}" for k, v in fields.items())


def issue(title, fields, number=7, created="2026-12-15T01:00:00Z"):
    return {"title": title, "body": render(fields), "number": number, "created_at": created,
            "user": {"login": "aarushbajaj16"}, "html_url": f"https://github.com/x/y/issues/{number}"}


LEAK = {
    "Published (Japan time)": "2026-12-15 07:30",
    "Outlet": "Nikkei",
    "Link": "https://example.com/nikkei-story",
    "Headline in your own words": "BoJ leaning towards January hike, sources say",
    "Meeting it is about": "2027-01 (decision 22 Jan 2027)",
    "Direction": "Leaning to hike",
    "Strength of wording": "likely / leaning",
    "Pushback": "None seen",
}
TONE = {
    "Published (Japan time)": "2026-12-14 15:30",
    "What it is": "Ueda: speech, press conference or Diet answer",
    "Link": "https://www.boj.or.jp/en/about/press/example.htm",
    "Score": "More dovish than last time",
    "One-line reason": "Stressed overseas uncertainty, dropped 'without delay'",
    "Scored before the market reaction": "- [X] I scored this before looking at how yen, OIS or prediction markets moved",
}
OTHER = {
    "Published (Japan time)": "2026-12-14 10:00",
    "Signal": "last_meeting_dissent (+1 one or more ...)",
    "Value": "1",
    "Link": "https://www.boj.or.jp/en/mopo/example.pdf",
    "Note": "Takata dissented, proposing a hike",
}


def test_japan_time_is_converted_to_utc():
    assert parse_published("2026-12-15 07:30") == datetime(2026, 12, 14, 22, 30, tzinfo=timezone.utc)


def test_leak_story_becomes_press_leak_plus_one():
    row = build_row(issue("Leak: Nikkei Jan hike", LEAK), "aarushbajaj16", NOW, SIGNALS)
    assert row["signal_id"] == "press_leak" and row["value"] == 1
    assert row["observed_at_utc"] == "2026-12-14T22:30:00Z"   # publication time, not issue time
    assert "Nikkei" in row["note"] and "meeting 2027-01" in row["note"] and "issue #7" in row["note"]


@pytest.mark.parametrize("direction,value", [("Leaning to hold (no rush)", -1), ("Leaning to cut", -1)])
def test_leak_hold_or_cut_is_minus_one(direction, value):
    row = build_row(issue("Leak: x", {**LEAK, "Direction": direction}), "aarushbajaj16", NOW, SIGNALS)
    assert row["value"] == value


def test_tone_score_maps_to_rulebook_signal():
    row = build_row(issue("Tone: Ueda presser", TONE), "aarushbajaj16", NOW, SIGNALS)
    assert row["signal_id"] == "ueda_speech" and row["value"] == -1
    assert "scored blind" in row["note"]


def test_tone_not_blind_is_flagged_in_note():
    fields = {**TONE, "Scored before the market reaction": "- [ ] I scored this before ..."}
    row = build_row(issue("Tone: x", fields), "aarushbajaj16", NOW, SIGNALS)
    assert "NOT scored blind" in row["note"]


def test_other_signal():
    row = build_row(issue("Signal: dissent", OTHER), "aarushbajaj16", NOW, SIGNALS)
    assert row["signal_id"] == "last_meeting_dissent" and row["value"] == 1.0


@pytest.mark.parametrize("fields,msg", [
    ({**LEAK, "Published (Japan time)": "15 Dec 7:30"}, "published time"),
    ({**LEAK, "Link": "see Nikkei"}, "link"),
    ({**LEAK, "Direction": "Up"}, "Direction"),
    ({**LEAK, "Published (Japan time)": "2026-12-20 07:30"}, "after the confirmation"),
])
def test_bad_leak_is_rejected(fields, msg):
    with pytest.raises(SignalRejected, match=msg):
        build_row(issue("Leak: x", fields), "aarushbajaj16", NOW, SIGNALS)


def test_unknown_signal_rejected():
    with pytest.raises(SignalRejected, match="not in config"):
        build_row(issue("Signal: x", {**OTHER, "Signal": "made_up"}), "aarushbajaj16", NOW, SIGNALS)


def test_confirmation_by_stranger_does_not_count():
    with pytest.raises(SignalRejected, match="forecasters.yaml"):
        build_row(issue("Leak: x", LEAK), "random-person", NOW, SIGNALS)


def test_append_is_deduplicated_and_readable_by_update(tmp_path):
    path = tmp_path / "signals.csv"
    path.write_text("observed_at_utc,signal_id,value,source_url,note\n")   # header only, as committed
    row = build_row(issue("Leak: x", LEAK), "aarushbajaj16", NOW, SIGNALS)
    assert append_row(path, dict(row)) is True
    assert append_row(path, dict(row)) is False
    outcomes = load_yaml("outcomes.yaml")["forecast_outcomes"]
    obs = load_signals(path, load_rulebook(ROOT / "config/rulebook_v1.yaml", outcomes))
    assert len(obs) == 1 and obs[0].signal_id == "press_leak" and obs[0].value == 1


def test_main_only_acts_on_confirmed_label(tmp_path):
    path = tmp_path / "signals.csv"
    ev = {"issue": issue("Leak: x", LEAK), "sender": {"login": "aarushbajaj16"}, "label": {"name": "draft"}}
    (tmp_path / "e.json").write_text(json.dumps(ev))
    main(["--event-path", str(tmp_path / "e.json"), "--csv", str(path)])
    assert not path.exists()
    ev["label"]["name"] = "confirmed"
    (tmp_path / "e.json").write_text(json.dumps(ev))
    main(["--event-path", str(tmp_path / "e.json"), "--csv", str(path)])
    assert "press_leak" in path.read_text()


# ---- forms and parser must agree ----

def _form(name):
    f = yaml.safe_load((ROOT / f".github/ISSUE_TEMPLATE/{name}.yml").read_text())
    return f, [x for x in f["body"] if x["type"] != "markdown"]


@pytest.mark.parametrize("name,labels,prefix", [
    ("signal_leak", LEAK_LABELS, "Leak:"), ("signal_tone", TONE_LABELS, "Tone:"), ("signal_other", OTHER_LABELS, "Signal:")])
def test_form_labels_match_parser(name, labels, prefix):
    form, fields = _form(name)
    assert {f["attributes"]["label"] for f in fields} == set(labels)
    assert form["title"].startswith(prefix)


def test_every_dropdown_option_parses():
    for name, fixture, title in [("signal_leak", LEAK, "Leak: x"), ("signal_tone", TONE, "Tone: x"),
                                 ("signal_other", OTHER, "Signal: x")]:
        _, fields = _form(name)
        for f in fields:
            if f["type"] != "dropdown":
                continue
            for opt in f["attributes"]["options"]:
                build_row(issue(title, {**fixture, f["attributes"]["label"]: opt}), "aarushbajaj16", NOW, SIGNALS)


def test_other_form_lists_every_remaining_rulebook_signal():
    _, fields = _form("signal_other")
    menu = {o.split()[0] for o in next(f for f in fields if f["id"] == "signal_id")["attributes"]["options"]}
    covered = {"press_leak", "ueda_speech", "deputy_governor_speech", "summary_of_opinions"}
    assert menu == SIGNALS - covered
