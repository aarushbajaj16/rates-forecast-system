"""Automatic grades: BoJ tone against the previous document, and board votes.

Plain-language maths (longer version: docs/tone_grading.md)
===========================================================
Tone. Claude compares a new BoJ document with the previous one of the same type on
five fixed topics, and marks each topic more hawkish (h), same, or more dovish (d).
Claude does NOT pick the final score. This file does:

    net   = (number of topics marked h) - (number marked d)
    score = +1 if net >= m,   -1 if net <= -m,   otherwise 0          (m = min_net)

Votes. Each board member who dissented on the rate wanted a rate w_i, and the board
decided r. Each dissenter counts +1 if w_i > r and -1 if w_i < r:

    score = sign( sum_i sign(w_i - r) )

So voting to hold when the board hikes counts -1, just like voting to cut when it holds.

The switches (m, and what each dissent counts) are in config/signal_rules_v1.yaml.
The score is only the signal's VALUE. How far it moves a forecast is value x log_lr
from the rulebook (boj/update.py), and every log_lr is still 0.

What is checked before a grade is logged
----------------------------------------
No person approves each grade, so the workflow checks what a machine can check:
* the issue was opened, and labelled `claude-graded`, by a login in forecasters.yaml;
* both documents are downloaded again from the BoJ site and every quote must be in the
  right one, word for word;
* a topic marked hawkish or dovish has at least one quote;
* the previous document is older, and the new one was already public.
Anything that fails is not logged. What this can NOT check: whether the judgement on a
quote is sensible, or whether Claude truly had not seen the market reaction.

    python -m boj.grading render grade.json            # check quotes, print the issue body
    python -m boj.grading log --event-path event.json  # used by .github/workflows/grade.yml
"""
import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from boj import documents
from boj.calendar import load_meetings
from boj.config import REPO_ROOT, load_yaml
from boj.documents import DocumentError, check_url, contains_quote, normalise
from boj.forecast_log import _output, _ts
from boj.signal_log import (JST, SIGNALS_CSV, SignalRejected, append_row, check_confirmer, one_line,
                            parse_published)

RULES_FILE = "signal_rules_v1.yaml"
EVIDENCE_DIR = REPO_ROOT / "data" / "grades"
LABEL = "claude-graded"
MIN_QUOTE = 6            # letters or digits: shorter snippets prove nothing
MAX_QUOTE = 400          # characters: short quotes only, not copies of the document

DOCUMENTS = {            # document type -> rulebook signal. Compare like with like.
    "ueda_speech": "ueda_speech",
    "ueda_press_conference": "ueda_speech",
    "ueda_diet_answer": "ueda_speech",
    "deputy_governor_speech": "deputy_governor_speech",
    "summary_of_opinions": "summary_of_opinions",
}
HAWKISH, DOVISH = "more hawkish", "more dovish"
MARKS = (HAWKISH, "same", DOVISH, "not discussed")
WORDS = {1: "More hawkish", 0: "No change", -1: "More dovish"}


class GradeRejected(SignalRejected):
    pass


# ---------- the two scoring rules ----------

def _sign(x: float) -> int:
    return (x > 0) - (x < 0)


def tone_score(marks: list[str], min_net: int) -> int:
    net = marks.count(HAWKISH) - marks.count(DOVISH)
    return _sign(net) if abs(net) >= min_net else 0


def vote_score(decided: float, wanted: list[float], rule: dict) -> int:
    return _sign(sum(rule["wanted_higher"] if w > decided else rule["wanted_lower"] for w in wanted))


def score_of(grade: dict, rules: dict) -> int:
    if grade["type"] == "tone":
        return tone_score([m["mark"] for m in grade["marks"].values()], rules["tone"]["min_net"])
    return vote_score(grade["decided_rate"], [d["wanted_rate"] for d in grade["dissents"]], rules["votes"])


# ---------- checking ----------

def _need(ok, message: str) -> None:
    if not ok:
        raise GradeRejected(message)


def _check_quote(quote, text: str, where: str) -> None:
    _need(isinstance(quote, str), f"{where}: quote must be text")
    if not quote.strip():
        return
    _need(len(normalise(quote)) >= MIN_QUOTE, f"{where}: quote is too short: {quote!r}")
    _need(len(quote) <= MAX_QUOTE, f"{where}: quote is over {MAX_QUOTE} characters")
    _need(contains_quote(text, quote), f"{where}: quote not found in the document: {quote!r}")


def _is_rate(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check_tone(g: dict, rules: dict, published: datetime, fetch) -> dict[str, str]:
    _need(g.get("document") in DOCUMENTS, f"document must be one of {sorted(DOCUMENTS)}")
    _need(g.get("prompt") == rules["tone"]["prompt"], f"prompt must be {rules['tone']['prompt']}")
    _need(g.get("saw_market_reaction") is False, "the grader saw the market reaction, so this grade cannot count")
    prev = g.get("previous") or {}
    _need(prev.get("link") != g["link"], "a document cannot be compared with itself")
    on = str(prev.get("published_on", ""))
    _need(re.fullmatch(r"\d{4}-\d{2}-\d{2}", on), "previous.published_on must be a YYYY-MM-DD date")
    _need(on < published.astimezone(JST).date().isoformat(), "previous document must be from before the new one")
    marks = g.get("marks")
    topics = rules["tone"]["topics"]
    _need(isinstance(marks, dict) and set(marks) == set(topics), f"marks must cover exactly these topics: {topics}")
    texts = {url: fetch(check_url(url)) for url in (g["link"], prev.get("link"))}
    for topic in topics:
        m = marks[topic]
        _need(isinstance(m, dict) and m.get("mark") in MARKS, f"{topic}: mark must be one of {MARKS}")
        new, old = m.get("new_quote", ""), m.get("previous_quote", "")
        _check_quote(new, texts[g["link"]], f"{topic}, new document")
        _check_quote(old, texts[prev["link"]], f"{topic}, previous document")
        if m["mark"] in (HAWKISH, DOVISH):
            _need(new.strip() or old.strip(), f"{topic}: a change needs at least one quote")
    return texts


def _check_votes(g: dict, published: datetime, fetch) -> dict[str, str]:
    meeting = load_meetings().get(g.get("meeting_id"))
    _need(meeting, f"meeting_id {g.get('meeting_id')!r} is not a meeting on the official calendar")
    _need(g["published_jst"].strip()[:10] == meeting.decision.isoformat(), "the vote must be dated the meeting's decision day")
    _need(_is_rate(g.get("decided_rate")), "decided_rate must be a number, in percent")
    _need(isinstance(g.get("dissents"), list), "dissents must be a list (empty if nobody dissented)")
    for d in g["dissents"]:
        _need(isinstance(d, dict) and d.get("member") and _is_rate(d.get("wanted_rate")),
              "each dissent needs a member and a wanted_rate in percent")
        _need(d["wanted_rate"] != g["decided_rate"], f"{d['member']}: wanted rate is the same as the decision, so not a rate dissent")
    text = fetch(check_url(g["link"]))
    _need((g.get("quote") or "").strip(), "a quote giving the vote count is needed")
    _check_quote(g["quote"], text, "vote count")
    return {g["link"]: text}


def check_grade(g: dict, rules: dict, now: datetime, fetch=None) -> tuple[datetime, dict[str, str]]:
    """Raises GradeRejected, or returns (publication time, the texts the quotes were found in)."""
    fetch = fetch or documents.fetch_text
    _need(isinstance(g, dict) and g.get("type") in ("tone", "votes"), "type must be 'tone' or 'votes'")
    _need(re.fullmatch(r"claude-[a-z0-9.\-]{1,60}", str(g.get("graded_by"))), "graded_by must be the Claude model's id")
    try:
        published = parse_published(g.get("published_jst", ""))
        _need(published <= now, f"published time {_ts(published)} is after now ({_ts(now)})")
        texts = _check_tone(g, rules, published, fetch) if g["type"] == "tone" else _check_votes(g, published, fetch)
    except GradeRejected:
        raise
    except (SignalRejected, DocumentError, KeyError, TypeError, AttributeError) as e:
        raise GradeRejected(f"{type(e).__name__}: {e}") from e
    return published, texts


# ---------- issue body ----------

def load_grade(body: str) -> dict:
    blocks = re.findall(r"^```json\s*\n(.*?)^```", (body or "").replace("\r\n", "\n"), re.S | re.M)
    _need(len(blocks) == 1, "the issue must contain exactly one json block")
    try:
        return json.loads(blocks[0])
    except json.JSONDecodeError as e:
        raise GradeRejected(f"the json block is not valid: {e}") from e


def _cell(text) -> str:
    return " ".join(str(text or "-").split()).replace("|", "/")


def render(g: dict, rules: dict) -> str:
    """The issue body: a table a person can spot-check, then the same data for the bot."""
    score = score_of(g, rules)
    if g["type"] == "tone":
        lines = [f"**{WORDS[score]}** than the previous comparable document (score {score:+d}).", "",
                 f"New: {g['link']} ({g['published_jst']} Japan time)  ",
                 f"Previous: {g['previous']['link']} ({g['previous']['published_on']})", "",
                 "| Topic | Mark | New wording | Previous wording | Why |", "|---|---|---|---|---|"]
        if score == 0:
            lines[0] = "**No change** overall from the previous comparable document (score 0)."
        lines += [f"| {t} | {m['mark']} | {_cell(m['new_quote'])} | {_cell(m['previous_quote'])} | {_cell(m['why'])} |"
                  for t, m in g["marks"].items()]
    else:
        who = "; ".join(f"{d['member']} wanted {d['wanted_rate']:g}%" for d in g["dissents"]) or "nobody dissented on the rate"
        lines = [f"**Vote score {score:+d}.** The board set {g['decided_rate']:g}%; {who}.", "",
                 f"Statement: {g['link']}  ", f"Vote count: \"{_cell(g['quote'])}\""]
    lines += ["", "Graded automatically by Claude, not approved by a person. Disagree? Open a **Tone score** or "
              "**Other signal** issue with the same link and your own score: yours replaces this one.",
              "Source of quotes: Bank of Japan.", "", "```json", json.dumps(g, indent=1, ensure_ascii=False), "```"]
    return "\n".join(lines)


# ---------- issue -> row ----------

def build_row(issue: dict, sender: str, now: datetime, rules: dict, fetch=None) -> tuple[dict, dict]:
    """(signals.csv row, evidence record)."""
    try:
        check_confirmer(sender)
        check_confirmer(issue["user"]["login"])
    except SignalRejected as e:
        raise GradeRejected(str(e)) from e
    g = load_grade(issue.get("body", ""))
    published, texts = check_grade(g, rules, now, fetch)
    score = score_of(g, rules)
    opened = datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00"))
    lag = opened - published
    late = lag > timedelta(hours=rules["late_after_hours"])
    if g["type"] == "tone":
        signal_id, graded_by = DOCUMENTS[g["document"]], f"claude:{g['graded_by']}"
        method = f"{g['prompt']}+signal_rules_v{rules['version']}"
        detail = one_line(g["document"], ", ".join(f"{t} {m['mark']}" for t, m in g["marks"].items()),
                          f"vs {g['previous']['link']}")
    else:
        signal_id, graded_by = "last_meeting_dissent", f"rule:votes, read by {g['graded_by']}"
        method = f"signal_rules_v{rules['version']}"
        detail = one_line(f"meeting {g['meeting_id']}", f"{len(g['dissents'])} rate dissents", g["quote"])
    note = one_line("LATE" if late else "", detail,
                    f"issue #{issue['number']} opened {_ts(opened)} ({lag.total_seconds() / 3600:.0f}h after publication)")
    row = {"observed_at_utc": _ts(published), "signal_id": signal_id, "value": score, "source_url": g["link"],
           "note": note, "graded_by": graded_by, "method": method, "logged_at_utc": _ts(now)}
    evidence = {"issue": issue["number"], "score": score, "late": late, "logged_at_utc": _ts(now), "grade": g,
                "text_sha256": {u: hashlib.sha256(t.encode()).hexdigest() for u, t in texts.items()},
                "credit": "Quotes: Bank of Japan"}
    return row, evidence


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Automatic tone and vote grades")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("render", help="check a grade file against the documents and print the issue body")
    r.add_argument("file")
    lg = sub.add_parser("log", help="check a labelled issue and append it to signals.csv")
    lg.add_argument("--event-path", required=True, help="GitHub event JSON (issues.labeled)")
    lg.add_argument("--csv", default=str(SIGNALS_CSV))
    lg.add_argument("--evidence-dir", default=str(EVIDENCE_DIR))
    args = p.parse_args(argv)
    rules, now = load_yaml(RULES_FILE), datetime.now(timezone.utc)

    if args.cmd == "render":
        grade = json.loads(Path(args.file).read_text())
        try:
            check_grade(grade, rules, now)
        except GradeRejected as e:
            print(f"Not valid: {e}", file=sys.stderr)
            return 1
        print(render(grade, rules))
        return 0

    event = json.loads(Path(args.event_path).read_text())
    if (event.get("label") or {}).get("name") != LABEL:
        _output(status="ignored", message=f"label is not {LABEL}")
        return 0
    issue = event["issue"]
    try:
        row, evidence = build_row(issue, event["sender"]["login"], now, rules)
    except GradeRejected as e:
        _output(status="rejected", message=str(e))
        return 0
    written = append_row(Path(args.csv), row)
    if written:
        out = Path(args.evidence_dir) / f"issue-{issue['number']}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(evidence, indent=1, ensure_ascii=False) + "\n")
    _output(status="logged" if written else "duplicate", message=f"{row['signal_id']} = {row['value']} at {row['observed_at_utc']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
