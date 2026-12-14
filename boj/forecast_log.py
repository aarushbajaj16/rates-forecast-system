"""Turns a 'Forecast' GitHub issue into rows of data/forecasts.csv.

How the timestamp is made trustworthy
-------------------------------------
The time of a forecast is the issue's `created_at`, set by GitHub's servers
when the issue is opened; it cannot be backdated. A workflow then copies the
issue's content into forecasts.csv straight away and commits it as the Actions
bot. Later edits to the issue are ignored: a correction is a new issue, so a
new row with a new timestamp. Nothing is ever overwritten.

Format: long, one row per (forecast, meeting, outcome)
------------------------------------------------------
A forecast today covers one meeting and four outcomes, so it is four rows.
When forecasts become a path (a distribution for each of several meetings),
the same table just gets more rows per forecast_id; no column changes.

Version
-------
Every typed forecast is version C (your judgement). Versions A (market only)
and B (rules) will be written by code in later slices, never typed in.

Checks before a forecast is accepted
------------------------------------
* the author is on config/forecasters.yaml (the repo is public);
* the meeting is on the official calendar;
* each probability is a number between 0 and 100, and they sum to 100 (+/- 0.1);
* the issue was opened before the cutoff: 00:00 Tokyo time on decision day.
Probabilities are stored as typed, divided by 100. They are not renormalised.
"""
import argparse
import csv
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from boj.calendar import forecast_cutoff_utc, load_meetings
from boj.config import REPO_ROOT, load_yaml

FORECASTS_CSV = REPO_ROOT / "data" / "forecasts.csv"
SUM_TOLERANCE_PCT = 0.1
VERSION = "C"

FORECAST_COLUMNS = [
    "forecast_id", "created_at_utc", "logged_at_utc", "github_user", "forecaster", "version",
    "independent", "meeting_id", "meeting_decision_date", "outcome", "prob", "reason",
    "market_snapshot_file", "issue_url",
]

# Issue-form field label -> internal key. Must match .github/ISSUE_TEMPLATE/forecast.yml.
LABELS = {
    "Meeting": "meeting",
    "Forecaster": "forecaster",
    "P(cut, any size) %": "cut_any",
    "P(hold) %": "hold",
    "P(hike 25bp) %": "hike25",
    "P(hike more than 25bp) %": "hike_gt25",
    "One-line reason": "reason",
    "Independence": "independence",
}


class ForecastRejected(ValueError):
    pass


def _sections(body: str) -> dict[str, str]:
    """GitHub renders an issue form as '### <label>' headings followed by the answer."""
    out, current = {}, None
    for line in (body or "").splitlines():
        h = re.match(r"^###\s+(.*\S)\s*$", line)
        if h:
            current = h.group(1)
            out[current] = []
        elif current is not None:
            out[current].append(line)
    return {k: "\n".join(v).strip() for k, v in out.items()}


def parse_issue_body(body: str) -> dict:
    raw = {LABELS[k]: v for k, v in _sections(body).items() if k in LABELS}
    outcomes = load_yaml("outcomes.yaml")["forecast_outcomes"]
    probs = {}
    for o in outcomes:
        text = raw.get(o, "").strip().rstrip("%").strip()
        try:
            probs[o] = float(text)
        except ValueError:
            raise ForecastRejected(f"P({o}) must be a number, got {text!r}") from None
    meeting = re.match(r"\s*(\d{4}-\d{2})", raw.get("meeting", ""))
    return {
        "meeting_id": meeting.group(1) if meeting else "",
        "forecaster": raw.get("forecaster", "").strip(),
        "reason": " ".join(raw.get("reason", "").split()),
        "independent": bool(re.search(r"-\s*\[[xX]\]", raw.get("independence", ""))),
        "probs_pct": probs,
    }


def _ts(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def check_author(issue: dict) -> None:
    allowed = load_yaml("forecasters.yaml")["allowed_github_users"]
    if issue["user"]["login"] not in allowed:
        raise ForecastRejected(f"{issue['user']['login']} is not on the forecaster list (config/forecasters.yaml)")


def build_forecast_rows(issue: dict, snapshot_file: str, logged_at: datetime) -> list[dict]:
    check_author(issue)
    f = parse_issue_body(issue["body"])
    meetings = load_meetings()
    meeting = meetings.get(f["meeting_id"])
    if meeting is None:
        raise ForecastRejected(f"meeting {f['meeting_id']!r} is not on the official calendar")
    for o, p in f["probs_pct"].items():
        if not 0 <= p <= 100:
            raise ForecastRejected(f"P({o}) = {p} must be between 0 and 100")
    total = sum(f["probs_pct"].values())
    if abs(total - 100) > SUM_TOLERANCE_PCT:
        raise ForecastRejected(f"probabilities sum to {total:g}%, not 100%")
    created = datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00"))
    cutoff = forecast_cutoff_utc(meeting)
    if created >= cutoff:
        raise ForecastRejected(f"opened at {_ts(created)}, after the cutoff {_ts(cutoff)} for meeting {meeting.id}")
    return [{
        "forecast_id": f"issue-{issue['number']}",
        "created_at_utc": _ts(created),
        "logged_at_utc": _ts(logged_at),
        "github_user": issue["user"]["login"],
        "forecaster": f["forecaster"],
        "version": VERSION,
        "independent": f["independent"],
        "meeting_id": meeting.id,
        "meeting_decision_date": meeting.decision.isoformat(),
        "outcome": o,
        "prob": round(p / 100, 6),
        "reason": f["reason"],
        "market_snapshot_file": snapshot_file,
        "issue_url": issue["html_url"],
    } for o, p in f["probs_pct"].items()]


def append_rows(path: Path, rows: list[dict]) -> int:
    """Append-only. Returns rows written; 0 if this forecast_id is already logged."""
    existing = set()
    if path.exists():
        with path.open() as f:
            existing = {r["forecast_id"] for r in csv.DictReader(f)}
    rows = [r for r in rows if r["forecast_id"] not in existing]
    if not rows:
        return 0
    new = not path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FORECAST_COLUMNS)
        if new:
            w.writeheader()
        w.writerows(rows)
    return len(rows)


def _output(**kv):
    """Write key=value pairs for later workflow steps (GITHUB_OUTPUT) and stdout."""
    gh = os.environ.get("GITHUB_OUTPUT")
    for k, v in kv.items():
        line = f"{k}={str(v).replace(chr(10), ' ')}"
        print(line)
        if gh:
            with open(gh, "a") as f:
                f.write(line + "\n")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Log a forecast issue")
    p.add_argument("--event-path", required=True, help="GitHub event JSON (issues.opened)")
    p.add_argument("--check-only", action="store_true", help="validate without writing")
    p.add_argument("--snapshot-file", default="")
    p.add_argument("--csv", default=str(FORECASTS_CSV))
    args = p.parse_args(argv)
    issue = json.loads(Path(args.event_path).read_text())["issue"]
    try:
        check_author(issue)
    except ForecastRejected as e:
        _output(status="ignored", message=str(e))
        return 0
    try:
        rows = build_forecast_rows(issue, args.snapshot_file, datetime.now(timezone.utc))
    except ForecastRejected as e:
        _output(status="rejected", message=str(e))
        return 0
    if args.check_only:
        _output(status="valid", message="ok")
        return 0
    n = append_rows(Path(args.csv), rows)
    _output(status="logged" if n else "duplicate", message=f"{n} rows written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
