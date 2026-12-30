"""Turns a confirmed signal issue (Leak story, Tone score or Other signal) into a row of data/signals.csv.

How an entry gets in
--------------------
1. An issue is opened from one of the three signal forms, either by you or by the
   daily news agent as a draft (label `draft`).
2. You check it, fix any field, and add the label `confirmed`.
3. The "Log signal" workflow runs this module: it checks the person who added the
   label is on config/forecasters.yaml, parses the form, and appends ONE row to
   data/signals.csv, then the bot commits it.

Which time is recorded
----------------------
`observed_at_utc` is when the information became PUBLIC (the time on the story or
release, typed in Japan time and converted to UTC), not when the issue was opened
or confirmed. `boj/update.py` only lets a signal count for snapshots taken after
that time, and forecasts already in data/forecasts.csv are never rewritten, so a
late entry cannot change a forecast that was already logged. Lateness is still
written into the note (issue opened and confirmed times), so it can be audited.

Value conventions (must match config/rulebook_v1.yaml)
------------------------------------------------------
* Leak story -> signal `press_leak`: +1 leaning to hike at the next meeting,
  -1 leaning to hold / no rush. (A story pointing to a cut is logged as -1 with
  a note; the rulebook has no cut leak signal yet.)
* Tone score -> `ueda_speech`, `deputy_governor_speech` or `summary_of_opinions`:
  +1 more hawkish than the previous comparable item, 0 no change, -1 more dovish.
* Other signal -> any rulebook signal, with the number typed on its own scale.
"""
import argparse
import csv
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from boj.config import REPO_ROOT, load_yaml
from boj.forecast_log import _output, _sections, _ts
from boj.update import SIGNAL_COLUMNS

SIGNALS_CSV = REPO_ROOT / "data" / "signals.csv"
RULEBOOK = "rulebook_v1.yaml"
JST = timezone(timedelta(hours=9))
CONFIRM_LABEL = "confirmed"

# Form label -> internal key, per form. Must match .github/ISSUE_TEMPLATE/signal_*.yml.
LEAK_LABELS = {
    "Published (Japan time)": "published",
    "Outlet": "outlet",
    "Link": "link",
    "Headline in your own words": "headline",
    "Meeting it is about": "meeting",
    "Direction": "direction",
    "Strength of wording": "strength",
    "Pushback": "pushback",
}
TONE_LABELS = {
    "Published (Japan time)": "published",
    "What it is": "kind",
    "Link": "link",
    "Score": "score",
    "One-line reason": "reason",
    "Scored before the market reaction": "blind",
}
OTHER_LABELS = {
    "Published (Japan time)": "published",
    "Signal": "signal_id",
    "Value": "value",
    "Link": "link",
    "Note": "note",
}

LEAK_DIRECTION = {"leaning to hike": 1, "leaning to hold": -1, "leaning to cut": -1}
TONE_KIND = {
    "ueda": "ueda_speech",
    "deputy governor": "deputy_governor_speech",
    "summary of opinions": "summary_of_opinions",
}
TONE_SCORE = {"more hawkish": 1, "no change": 0, "more dovish": -1}

FORMS = {  # title prefix -> (labels, builder name)
    "Leak:": "leak",
    "Tone:": "tone",
    "Signal:": "other",
}


class SignalRejected(ValueError):
    pass


def form_kind(title: str) -> str | None:
    for prefix, kind in FORMS.items():
        if (title or "").strip().startswith(prefix):
            return kind
    return None


def parse_published(text: str) -> datetime:
    """'2026-12-15 07:30' (Japan time) -> aware UTC datetime."""
    m = re.match(r"\s*(\d{4}-\d{2}-\d{2})[ T](\d{1,2}:\d{2})", text or "")
    if not m:
        raise SignalRejected(f"published time must look like 2026-12-15 07:30 (Japan time), got {text!r}")
    local = datetime.strptime(f"{m.group(1)} {m.group(2)}", "%Y-%m-%d %H:%M").replace(tzinfo=JST)
    return local.astimezone(timezone.utc)


def _pick(text: str, table: dict, field: str):
    t = (text or "").strip().lower()
    for key, val in table.items():
        if t.startswith(key):
            return val
    raise SignalRejected(f"{field}: {text!r} is not one of the form's options")


def one_line(*parts: str) -> str:
    return " | ".join(" ".join(p.split()) for p in parts if p and p.strip() and p.strip() != "_No response_")


def _url(text: str) -> str:
    u = (text or "").strip()
    if not re.match(r"https?://\S+$", u):
        raise SignalRejected(f"link must be a single http(s) URL, got {u!r}")
    return u


def parse_issue(issue: dict, rulebook_signals: set[str]) -> dict:
    """Returns the signals.csv row for this issue (without the audit suffix)."""
    kind = form_kind(issue.get("title", ""))
    if kind is None:
        raise SignalRejected("title must start with 'Leak:', 'Tone:' or 'Signal:'")
    labels = {"leak": LEAK_LABELS, "tone": TONE_LABELS, "other": OTHER_LABELS}[kind]
    raw = {labels[k]: v for k, v in _sections(issue.get("body", "")).items() if k in labels}
    published = parse_published(raw.get("published", ""))
    link = _url(raw.get("link", ""))

    if kind == "leak":
        direction = raw.get("direction", "")
        value = _pick(direction, LEAK_DIRECTION, "Direction")
        signal_id = "press_leak"
        note = one_line(raw.get("outlet", ""), raw.get("strength", ""), direction,
                         f"meeting {raw.get('meeting', '').split(' ')[0]}",
                         f"pushback: {raw.get('pushback', '')}", raw.get("headline", ""))
    elif kind == "tone":
        signal_id = _pick(raw.get("kind", ""), TONE_KIND, "What it is")
        value = _pick(raw.get("score", ""), TONE_SCORE, "Score")
        blind = bool(re.search(r"-\s*\[[xX]\]", raw.get("blind", "")))
        note = one_line(raw.get("kind", ""), raw.get("reason", ""),
                         "scored blind" if blind else "NOT scored blind")
    else:
        signal_id = (raw.get("signal_id", "").split() or [""])[0]
        try:
            value = float(raw.get("value", "").strip())
        except ValueError:
            raise SignalRejected(f"Value must be a number, got {raw.get('value', '')!r}") from None
        note = one_line(raw.get("note", ""))

    if signal_id not in rulebook_signals:
        raise SignalRejected(f"signal {signal_id!r} is not in config/{RULEBOOK}")
    return {"observed_at_utc": _ts(published), "signal_id": signal_id,
            "value": value, "source_url": link, "note": note, "_published": published}


def check_confirmer(login: str) -> None:
    allowed = load_yaml("forecasters.yaml")["allowed_github_users"]
    if login not in allowed:
        raise SignalRejected(f"{login} is not on config/forecasters.yaml, so their confirmation does not count")


def build_row(issue: dict, confirmer: str, confirmed_at: datetime, rulebook_signals: set[str]) -> dict:
    check_confirmer(confirmer)
    row = parse_issue(issue, rulebook_signals)
    published = row.pop("_published")
    if published > confirmed_at:
        raise SignalRejected(f"published time {_ts(published)} is after the confirmation time {_ts(confirmed_at)}")
    opened = datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00"))
    lag_h = (opened - published).total_seconds() / 3600
    audit = f"issue #{issue['number']} opened {_ts(opened)} ({lag_h:.0f}h after publication), confirmed {_ts(confirmed_at)} by {confirmer}"
    row["note"] = one_line(row["note"], audit)
    row.update(graded_by=f"human:{confirmer}", method="issue form", logged_at_utc=_ts(confirmed_at))
    return row


def append_row(path: Path, row: dict) -> bool:
    """Append-only. False if this (signal_id, source_url) is already logged.

    One exception, for spot checks: a person's row is added even if an automatic one exists.
    Both rows stay in the file, and boj/update.py uses the later row, i.e. the person's."""
    if path.exists():
        with path.open() as f:
            same = [r for r in csv.DictReader(f)
                    if r["signal_id"] == row["signal_id"] and r["source_url"] == row["source_url"]]
        human = row["graded_by"].startswith("human:")
        if any(r["graded_by"].startswith("human:") or not human for r in same):
            return False
    new = not path.exists() or path.stat().st_size == 0
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=SIGNAL_COLUMNS)
        if new:
            w.writeheader()
        w.writerow(row)
    return True


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Log a confirmed signal issue to data/signals.csv")
    p.add_argument("--event-path", required=True, help="GitHub event JSON (issues.labeled)")
    p.add_argument("--csv", default=str(SIGNALS_CSV))
    args = p.parse_args(argv)
    event = json.loads(Path(args.event_path).read_text())
    issue = event["issue"]
    if (event.get("label") or {}).get("name") != CONFIRM_LABEL or form_kind(issue.get("title", "")) is None:
        _output(status="ignored", message="not a confirmed signal issue")
        return 0
    signals = set(load_yaml(RULEBOOK).get("signals") or {})
    try:
        row = build_row(issue, event["sender"]["login"], datetime.now(timezone.utc), signals)
    except SignalRejected as e:
        _output(status="rejected", message=str(e))
        return 0
    written = append_row(Path(args.csv), row)
    _output(status="logged" if written else "duplicate",
            message=f"{row['signal_id']} = {row['value']:g} at {row['observed_at_utc']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
