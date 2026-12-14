"""Daily snapshot of BoJ prediction-market prices (layer 1, market baseline).

What it does
------------
Fetches every open BoJ rate-decision market on Kalshi and Polymarket and writes
one CSV row per (venue, meeting, outcome). Each row keeps the venue's raw
prices for the YES side of that outcome, in dollars per $1 payout:

    yes_bid, yes_ask, last_price      (both venues)
    quoted_price                      (Polymarket's displayed price; blank for Kalshi)

What it deliberately does NOT do
--------------------------------
It does not turn prices into probabilities. A price of 0.97 is not "97%":
there is a bid-ask spread, the YES prices across outcomes need not sum to 1,
thin markets have stale last prices, and prices are risk-neutral (they include
any premium traders demand). Choosing how to convert (mid? last? renormalise?)
is a modelling choice that will be made explicitly, and documented, in a later
slice. Keeping the raw prices means that choice can be changed and re-run.

Timing: `fetched_at_utc` is the runner's UTC clock at the start of the run.
GitHub's scheduler can start late, so always use this column, not the cron time.
The commit made by GitHub Actions is the server-side evidence of when it ran.
"""
import argparse
import csv
import json
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

import requests

from boj.calendar import Meeting, load_meetings, meeting_for_kalshi_event, meeting_for_polymarket_event
from boj.config import REPO_ROOT, load_yaml

KALSHI_URL = "https://api.elections.kalshi.com/trade-api/v2/markets"
KALSHI_SERIES = "KXCBDECISIONJAPAN"
POLYMARKET_GAMMA = "https://gamma-api.polymarket.com"
TIMEOUT = 30
USER_AGENT = "rates-forecast-system snapshot (github actions)"

SNAPSHOT_COLUMNS = [
    "fetched_at_utc", "trigger", "venue", "meeting_id", "meeting_decision_date", "calendar_match",
    "venue_event_id", "venue_event_title", "venue_market_id", "outcome_label_raw", "outcome",
    "yes_bid", "yes_ask", "last_price", "quoted_price", "volume", "open_interest", "venue_status",
]
FETCH_LOG_COLUMNS = ["fetched_at_utc", "trigger", "venue", "status", "n_rows", "error", "snapshot_file"]


# ---------- parsing (pure functions, tested on synthetic data) ----------

def _outcome(venue: str, label: str) -> str:
    mapping = {k.strip().lower(): v for k, v in load_yaml("outcomes.yaml")[venue].items()}
    return mapping.get((label or "").strip().lower(), "unmapped")


def _num(x) -> float | None:
    if x is None or x == "":
        return None
    return float(x)


def _kalshi_price(m: dict, name: str) -> float | None:
    """Kalshi gives prices either in cents (yes_bid=97) or as dollar strings
    (yes_bid_dollars="0.9700"). Prefer the dollar field when present."""
    if m.get(f"{name}_dollars") not in (None, ""):
        return round(float(m[f"{name}_dollars"]), 6)
    if m.get(name) is not None:
        return round(m[name] / 100, 6)
    return None


def _meeting_cols(meeting: Meeting | None) -> dict:
    return {
        "meeting_id": meeting.id if meeting else "",
        "meeting_decision_date": meeting.decision.isoformat() if meeting else "",
        "calendar_match": meeting is not None,
    }


def parse_kalshi(markets: list[dict], meetings: dict[str, Meeting]) -> list[dict]:
    rows = []
    for m in markets:
        meeting = meeting_for_kalshi_event(m.get("event_ticker", ""), meetings)
        label = m.get("yes_sub_title") or m.get("subtitle") or ""
        rows.append({
            "venue": "kalshi",
            **_meeting_cols(meeting),
            "venue_event_id": m.get("event_ticker", ""),
            "venue_event_title": m.get("title", ""),
            "venue_market_id": m.get("ticker", ""),
            "outcome_label_raw": label,
            "outcome": _outcome("kalshi", label),
            "yes_bid": _kalshi_price(m, "yes_bid"),
            "yes_ask": _kalshi_price(m, "yes_ask"),
            "last_price": _kalshi_price(m, "last_price"),
            "quoted_price": None,
            "volume": _num(m.get("volume_fp", m.get("volume"))),
            "open_interest": _num(m.get("open_interest_fp", m.get("open_interest"))),
            "venue_status": m.get("status", ""),
        })
    return rows


def parse_polymarket_event(event: dict, meetings: dict[str, Meeting]) -> list[dict]:
    meeting = meeting_for_polymarket_event(event.get("title", ""), event.get("endDate", ""), meetings)
    rows = []
    for m in event.get("markets", []):
        outcomes = json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else m.get("outcomes") or []
        prices = json.loads(m["outcomePrices"]) if isinstance(m.get("outcomePrices"), str) else m.get("outcomePrices") or []
        yes_idx = outcomes.index("Yes") if "Yes" in outcomes else None
        label = m.get("groupItemTitle") or m.get("question") or ""
        rows.append({
            "venue": "polymarket",
            **_meeting_cols(meeting),
            "venue_event_id": event.get("slug", ""),
            "venue_event_title": event.get("title", ""),
            "venue_market_id": str(m.get("id", "")),
            "outcome_label_raw": label,
            "outcome": _outcome("polymarket", label),
            "yes_bid": _num(m.get("bestBid")),
            "yes_ask": _num(m.get("bestAsk")),
            "last_price": _num(m.get("lastTradePrice")),
            "quoted_price": _num(prices[yes_idx]) if yes_idx is not None and yes_idx < len(prices) else None,
            "volume": _num(m.get("volumeNum", m.get("volume"))),
            "open_interest": None,
            "venue_status": "closed" if m.get("closed") else "open",
        })
    return rows


# ---------- fetching (network; tested live in CI, not here) ----------

def _get(url: str, params: dict | None = None):
    r = requests.get(url, params=params, timeout=TIMEOUT, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r.json()


def fetch_kalshi() -> list[dict]:
    markets, cursor = [], None
    for _ in range(20):
        params = {"series_ticker": KALSHI_SERIES, "status": "open", "limit": 1000}
        if cursor:
            params["cursor"] = cursor
        data = _get(KALSHI_URL, params)
        markets += data.get("markets", [])
        cursor = data.get("cursor")
        if not cursor:
            break
    return markets


def _is_boj_decision_event(e: dict) -> bool:
    t = (e.get("title") or "").lower()
    return "bank of japan" in t and not e.get("closed", False)


def fetch_polymarket_events() -> list[dict]:
    """Find open 'Bank of Japan decision' events. Uses Polymarket's public
    search; falls back to paging through open events if search fails."""
    slugs: list[str] = []
    try:
        data = _get(f"{POLYMARKET_GAMMA}/public-search", {"q": "Bank of Japan", "events_status": "active"})
        slugs = [e["slug"] for e in data.get("events", []) if _is_boj_decision_event(e)]
    except requests.RequestException:
        pass
    if not slugs:
        for offset in range(0, 5000, 500):
            page = _get(f"{POLYMARKET_GAMMA}/events", {"closed": "false", "limit": 500, "offset": offset})
            slugs += [e["slug"] for e in page if _is_boj_decision_event(e)]
            if len(page) < 500:
                break
    events = []
    for slug in dict.fromkeys(slugs):
        events += _get(f"{POLYMARKET_GAMMA}/events", {"slug": slug})
    return events


def _kalshi_rows(meetings):
    return parse_kalshi(fetch_kalshi(), meetings)


def _polymarket_rows(meetings):
    return [r for e in fetch_polymarket_events() for r in parse_polymarket_event(e, meetings)]


DEFAULT_FETCHERS = {"kalshi": _kalshi_rows, "polymarket": _polymarket_rows}


# ---------- orchestration ----------

@dataclass
class SnapshotResult:
    path: Path | None
    rows: list[dict]
    errors: dict[str, str] = field(default_factory=dict)


def _fmt_ts(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def take_snapshot(out_dir: Path, trigger: str, now: datetime | None = None,
                  fetchers: dict[str, Callable] | None = None) -> SnapshotResult:
    """Run every venue fetcher, write one CSV for this run, and append one line
    per venue to fetch_log.csv. A failing venue is logged, not fatal, so one
    broken API never stops the other venue being recorded.

    `fetchers` maps venue -> callable(meetings) returning parsed rows."""
    now = now or datetime.now(timezone.utc)
    meetings = load_meetings()
    fetchers = fetchers or DEFAULT_FETCHERS
    ts = _fmt_ts(now)
    rows, errors, counts = [], {}, {}
    for venue, fn in fetchers.items():
        try:
            got = fn(meetings)
            counts[venue] = len(got)
            rows += [{"fetched_at_utc": ts, "trigger": trigger, **r} for r in got]
        except Exception as e:  # noqa: BLE001 - record any venue failure
            errors[venue] = f"{type(e).__name__}: {e}"
            counts[venue] = 0

    path = None
    if rows:
        path = out_dir / now.strftime("%Y") / f"{now.strftime('%Y-%m-%dT%H%M%SZ')}_{trigger}.csv"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=SNAPSHOT_COLUMNS)
            w.writeheader()
            w.writerows({k: ("" if r.get(k) is None else r.get(k)) for k in SNAPSHOT_COLUMNS} for r in rows)

    log_path = out_dir / "fetch_log.csv"
    new = not log_path.exists()
    out_dir.mkdir(parents=True, exist_ok=True)
    with log_path.open("a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FETCH_LOG_COLUMNS)
        if new:
            w.writeheader()
        for venue in fetchers:
            w.writerow({"fetched_at_utc": ts, "trigger": trigger, "venue": venue,
                        "status": "error" if venue in errors else "ok", "n_rows": counts[venue],
                        "error": errors.get(venue, ""),
                        "snapshot_file": path.relative_to(out_dir).as_posix() if path else ""})
    return SnapshotResult(path, rows, errors)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--trigger", default="manual", help="scheduled | manual | forecast-<issue> | ci-dry-run")
    p.add_argument("--out-dir", default=str(REPO_ROOT / "data" / "snapshots"))
    p.add_argument("--print", action="store_true", help="print rows (used by the CI dry run)")
    args = p.parse_args(argv)
    res = take_snapshot(Path(args.out_dir), trigger=args.trigger)
    shown = ""
    if res.path:
        shown = (res.path.resolve().relative_to(REPO_ROOT).as_posix()
                 if res.path.resolve().is_relative_to(REPO_ROOT) else str(res.path))
    print(f"snapshot_file={shown}")
    print(f"rows={len(res.rows)} errors={res.errors}", file=sys.stderr)
    if args.print:
        for r in res.rows:
            print({k: r.get(k) for k in SNAPSHOT_COLUMNS if k not in ("fetched_at_utc", "trigger")}, file=sys.stderr)
    unmatched = [r for r in res.rows if not r["calendar_match"] or r["outcome"] == "unmapped"]
    if unmatched:
        print(f"WARNING: {len(unmatched)} rows not matched to an official meeting or outcome code", file=sys.stderr)
    return 1 if res.errors else 0


if __name__ == "__main__":
    sys.exit(main())
