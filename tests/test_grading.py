"""Automatic grades, on made-up documents. Nothing here touches the network."""
import copy
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from boj import documents
from boj.config import load_yaml
from boj.documents import DocumentError, check_url, contains_quote, html_to_text
from boj.grading import (GradeRejected, build_row, load_grade, main, render, tone_score, vote_score)
from boj.signal_log import append_row
from boj.signal_log import build_row as human_row
from boj.update import SIGNAL_COLUMNS, counted_signals, load_rulebook, load_signals

ROOT = Path(__file__).parent.parent
RULES = load_yaml("signal_rules_v1.yaml")
NOW = datetime(2026, 12, 24, 9, 0, tzinfo=timezone.utc)
NEW = "https://www.boj.or.jp/en/new.htm"
OLD = "https://www.boj.or.jp/en/old.htm"
STATEMENT = "https://www.boj.or.jp/en/statement.pdf"
TEXTS = {
    NEW: "The Bank will raise the policy rate without delay.\nWages are rising steadily. Import prices are a concern.",
    OLD: "The Bank will take time to judge whether to raise the rate. Wages are rising steadily.",
    STATEMENT: "The Bank decided, by a 7-2 majority vote, to raise the rate to around 1.0 percent.",
}


def fetch(url):
    return TEXTS[url]


def mark(m="same", new="", old=""):
    return {"mark": m, "new_quote": new, "previous_quote": old, "why": "made-up reason"}


TONE = {
    "type": "tone", "document": "ueda_speech", "published_jst": "2026-12-24 13:06", "link": NEW,
    "previous": {"link": OLD, "published_on": "2026-11-20"},
    "marks": {
        "rate_path": mark("more hawkish", "raise the policy rate without delay", "take time to judge"),
        "inflation": mark("not discussed"), "risks": mark("not discussed"), "yen": mark("not discussed"),
        "wages": mark("same", "Wages are rising steadily", "Wages are rising steadily"),
    },
    "graded_by": "claude-test-1", "prompt": "tone_grader_v1", "saw_market_reaction": False,
}
VOTES = {
    "type": "votes", "meeting_id": "2026-12", "published_jst": "2026-12-18 12:00", "link": STATEMENT,
    "decided_rate": 1.0, "dissents": [{"member": "A", "wanted_rate": 0.75}, {"member": "B", "wanted_rate": 0.75}],
    "quote": "by a 7-2 majority vote", "graded_by": "claude-test-1",
}


def edit(base, **kw):
    g = copy.deepcopy(base)
    g.update(kw)
    return g


def issue(grade, title="Tone grade: x", author="aarushbajaj16", created="2026-12-24T06:00:00Z"):
    return {"title": title, "body": render(grade, RULES), "number": 9, "created_at": created,
            "user": {"login": author}, "labels": []}


# ---- the two scoring rules ----

@pytest.mark.parametrize("hawk,dove,score", [(0, 0, 0), (1, 0, 1), (0, 1, -1), (1, 1, 0), (2, 1, 1), (1, 3, -1)])
def test_tone_score_is_the_sign_of_hawkish_minus_dovish(hawk, dove, score):
    marks = ["more hawkish"] * hawk + ["more dovish"] * dove + ["same"]
    assert tone_score(marks, min_net=1) == score


def test_min_net_two_needs_two_topics():
    assert tone_score(["more hawkish"], min_net=2) == 0
    assert tone_score(["more dovish"] * 2, min_net=2) == -1


@pytest.mark.parametrize("decided,wanted,score", [
    (1.0, [], 0),               # unanimous
    (0.75, [1.0], 1),           # board held, one wanted a hike
    (1.0, [0.75, 0.75], -1),    # board hiked, two wanted to hold
    (0.75, [0.5], -1),          # board held, one wanted a cut
    (1.0, [1.25, 0.75], 0),     # opposite dissents cancel
])
def test_vote_score(decided, wanted, score):
    assert vote_score(decided, wanted, RULES["votes"]) == score


# ---- quotes ----

def test_quote_check_ignores_line_breaks_and_punctuation_but_not_words():
    text = "The Bank will\n  “take time” to judge—carefully."
    assert contains_quote(text, 'will "take time" to judge')
    assert not contains_quote(text, "will not take time to judge")
    assert not contains_quote(text, "The Bank ... judge")       # stitched-together quote
    assert contains_quote("物価の\n基調は高まっている", "基調は高まっている")


@pytest.mark.parametrize("url", ["https://evil.example/www.boj.or.jp", "http://www.boj.or.jp/x",
                                 "https://www.boj.or.jp@evil.example/x", "file:///etc/passwd"])
def test_only_the_boj_site_is_fetched(url):
    with pytest.raises(DocumentError):
        check_url(url)


def test_html_text_drops_scripts():
    assert html_to_text("<p>Rate <b>path</b></p><script>var x</script>").split() == ["Rate", "path"]


# ---- from issue to row ----

def test_tone_grade_becomes_a_row_that_says_who_graded_it():
    row, evidence = build_row(issue(TONE), "aarushbajaj16", NOW, RULES, fetch)
    assert (row["signal_id"], row["value"]) == ("ueda_speech", 1)
    assert row["observed_at_utc"] == "2026-12-24T04:06:00Z"
    assert row["logged_at_utc"] == "2026-12-24T09:00:00Z"
    assert row["graded_by"] == "claude:claude-test-1" and row["method"] == "tone_grader_v1+signal_rules_v1"
    assert "LATE" not in row["note"]
    assert set(row) == set(SIGNAL_COLUMNS)
    assert evidence["grade"]["marks"] == TONE["marks"] and len(evidence["text_sha256"][NEW]) == 64


def test_late_grade_is_marked_late():
    row, _ = build_row(issue(TONE, created="2026-12-30T01:00:00Z"), "aarushbajaj16",
                       datetime(2026, 12, 30, 2, tzinfo=timezone.utc), RULES, fetch)
    assert "LATE" in row["note"]


def test_votes_row_uses_the_code_rule():
    row, _ = build_row(issue(VOTES, "Votes: Dec"), "aarushbajaj16", NOW, RULES, fetch)
    assert (row["signal_id"], row["value"]) == ("last_meeting_dissent", -1)
    assert row["graded_by"] == "rule:votes, read by claude-test-1"


def bad_marks(**kw):
    return edit(TONE, marks={**TONE["marks"], **kw})


@pytest.mark.parametrize("grade,msg", [
    (bad_marks(rate_path=mark("more hawkish", "hike in January for sure")), "not found"),
    (bad_marks(rate_path=mark("more hawkish")), "quote"),
    (bad_marks(rate_path=mark("very hawkish", "without delay")), "mark"),
    (bad_marks(rate_path=mark("more hawkish", "raise")), "short"),
    (edit(TONE, marks={"rate_path": mark("same")}), "topics"),
    (edit(TONE, saw_market_reaction=True), "market reaction"),
    (edit(TONE, prompt="my_own_prompt"), "prompt"),
    (edit(TONE, document="blog"), "document"),
    (edit(TONE, previous={"link": OLD, "published_on": "2026-12-25"}), "before"),
    (edit(TONE, previous={"link": NEW, "published_on": "2026-11-20"}), "itself"),
    (edit(TONE, previous={"link": OLD, "published_on": "last month"}), "YYYY-MM-DD"),
    (edit(TONE, published_jst="2026-12-30 10:00"), "after"),
    (edit(TONE, graded_by="aarush"), "graded_by"),
    (edit(VOTES, quote="by a unanimous vote"), "not found"),
    (edit(VOTES, meeting_id="2026-11"), "meeting"),
    (edit(VOTES, published_jst="2026-12-17 12:00"), "decision day"),
    (edit(VOTES, dissents=[{"member": "A", "wanted_rate": 1.0}]), "same as the decision"),
])
def test_bad_grades_are_refused(grade, msg):
    body = "```json\n" + json.dumps(grade) + "\n```"
    with pytest.raises(GradeRejected, match=msg):
        build_row({**issue(TONE), "body": body}, "aarushbajaj16", NOW, RULES, fetch)


@pytest.mark.parametrize("author,sender", [("stranger", "aarushbajaj16"), ("aarushbajaj16", "stranger")])
def test_strangers_cannot_log_grades(author, sender):
    with pytest.raises(GradeRejected, match="forecasters.yaml"):
        build_row(issue(TONE, author=author), sender, NOW, RULES, fetch)


def test_render_round_trips_and_shows_the_quotes():
    body = render(TONE, RULES)
    assert load_grade(body) == TONE
    assert "**More hawkish**" in body and "take time to judge" in body.split("```json")[0]


# ---- spot checks: a person can overrule Claude, never the reverse ----

def test_human_override_wins_and_claude_cannot_overwrite(tmp_path):
    path = tmp_path / "signals.csv"
    row, _ = build_row(issue(TONE), "aarushbajaj16", NOW, RULES, fetch)
    assert append_row(path, row) and not append_row(path, row)
    form = {"Published (Japan time)": "2026-12-24 13:06", "What it is": "Ueda: speech", "Link": NEW,
            "Score": "No change", "One-line reason": "spot check"}
    human = human_row({"title": "Tone: x", "number": 10, "created_at": "2026-12-24T08:00:00Z",
                       "body": "\n\n".join(f"### {k}\n\n{v}" for k, v in form.items())},
                      "aarushbajaj16", NOW, {"ueda_speech"})
    assert human["graded_by"] == "human:aarushbajaj16"
    assert append_row(path, human) and not append_row(path, human)
    assert not append_row(path, row)
    rb = load_rulebook(ROOT / "config/rulebook_v1.yaml", load_yaml("outcomes.yaml")["forecast_outcomes"])
    counted = counted_signals(load_signals(path, rb), rb, NOW, 1)
    assert [c.value for c in counted] == [0]


# ---- the command the workflow runs ----

def run_main(tmp_path, monkeypatch, label="claude-graded", text=fetch):
    monkeypatch.setattr(documents, "fetch_text", text)
    ev = {"issue": issue(TONE), "sender": {"login": "aarushbajaj16"}, "label": {"name": label}}
    (tmp_path / "e.json").write_text(json.dumps(ev))
    out = tmp_path / "out.txt"
    out.write_text("")
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    main(["log", "--event-path", str(tmp_path / "e.json"), "--csv", str(tmp_path / "s.csv"),
          "--evidence-dir", str(tmp_path / "grades")])
    return out.read_text()


def test_main_logs_row_and_evidence(tmp_path, monkeypatch):
    assert "status=logged" in run_main(tmp_path, monkeypatch)
    assert next(csv.DictReader((tmp_path / "s.csv").open()))["value"] == "1"
    assert json.loads((tmp_path / "grades/issue-9.json").read_text())["score"] == 1


def test_main_ignores_other_labels(tmp_path, monkeypatch):
    assert "status=ignored" in run_main(tmp_path, monkeypatch, label="draft")
    assert not (tmp_path / "s.csv").exists()


def test_unreadable_document_is_refused_not_logged(tmp_path, monkeypatch):
    def broken(url):
        raise DocumentError("BoJ site returned 503")
    out = run_main(tmp_path, monkeypatch, text=broken)
    assert "status=rejected" in out and "503" in out
    assert not (tmp_path / "s.csv").exists()


def test_committed_csv_header_matches_the_schema():
    assert (ROOT / "data/signals.csv").read_text().splitlines()[0].split(",") == SIGNAL_COLUMNS


def test_prompt_file_named_in_the_rules_exists_and_lists_the_topics():
    text = (ROOT / f"docs/agents/{RULES['tone']['prompt']}.md").read_text()
    assert all(t in text for t in RULES["tone"]["topics"])


# ---- speech pages on the BoJ site are only a cover: the text is in a linked PDF ----

def test_full_text_pdf_link_is_found():
    page = '<a href="/en/a/other.pdf">Chart</a><a href="data/ko1.pdf">Full Text <b>[PDF 339KB]</b></a>'
    assert documents.full_text_link(page, "https://www.boj.or.jp/en/x/ko1.htm") == "https://www.boj.or.jp/en/x/data/ko1.pdf"
    assert documents.full_text_link('<a href="a.pdf">Chart</a>', "https://www.boj.or.jp/en/x/ko1.htm") is None


def test_speech_page_is_read_from_its_pdf(monkeypatch):
    page = b'<p>' + b'menu ' * 100 + b'</p><a href="data/ko1.pdf">Full Text [PDF]</a>'
    pages = {"https://www.boj.or.jp/en/ko1.htm": page, "https://www.boj.or.jp/en/data/ko1.pdf": b"%PDF-fake"}
    monkeypatch.setattr(documents, "_download", lambda u: (pages[u], "text/html", ""))
    monkeypatch.setattr(documents, "pdf_to_text", lambda d: "The whole speech. " * 30)
    text = documents.fetch_text("https://www.boj.or.jp/en/ko1.htm")
    assert "The whole speech" in text and "menu" not in text
