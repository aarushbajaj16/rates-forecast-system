"""Correct version A rows that our own code got wrong, without touching the originals.

    python -m boj.correct --reason "why"          # print only
    python -m boj.correct --reason "why" --log    # append to forecasts.csv

Version A is a fixed function of a saved snapshot, so when the fault was in our
code (not in the prices) the right number can be recomputed exactly. New rows
get the id A-<snapshot time>-c1, then -c2, ... and only for meetings whose
numbers changed.

These rows are reconstructions, not live forecasts, and say so in `reason`.
That is acceptable for version A only: it holds no judgement and no signal, so
knowing what happened later cannot leak into it. Never use this for B or C.
"""
import argparse
import csv
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from boj.config import REPO_ROOT, load_yaml
from boj.forecast_log import FORECASTS_CSV, append_rows
from boj.market_prior import market_prior, read_snapshot, snapshot_time
from boj.model_forecast import _ts

TOLERANCE = 2e-6     # stored probabilities are rounded to 6 decimals


def correction_rows(logged: list[dict], settings: dict, why: str, now: datetime,
                    root: Path = REPO_ROOT) -> list[dict]:
    """logged: rows of forecasts.csv. Returns the rows to append."""
    latest: dict[tuple[str, str], tuple[int, str, dict]] = {}   # (base id, meeting) -> (n, file, probs)
    for r in logged:
        m = re.fullmatch(r"(A-[^-]+-\d\d-\w+)(?:-c(\d+))?", r["forecast_id"])
        if r["version"] != "A" or not m:
            continue
        key, n = (m.group(1), r["meeting_id"]), int(m.group(2) or 0)
        if key not in latest or n > latest[key][0]:
            latest[key] = (n, r["market_snapshot_file"], {})
        if n == latest[key][0]:
            latest[key][2][r["outcome"]] = float(r["prob"])

    # One number per forecast id, so that one id is always written in a single run.
    last_n: dict[str, int] = {}
    for (base, _), (n, _, _) in latest.items():
        last_n[base] = max(n, last_n.get(base, 0))

    out, cache = [], {}
    for (base, meeting), (_, file, old) in latest.items():
        if file not in cache:
            rows = read_snapshot(root / file)
            cache[file] = (_ts(snapshot_time(rows)), market_prior(rows, settings))
        created, priors = cache[file]
        mp = priors.get(meeting)
        if mp is None or all(abs(p - old.get(o, -1)) <= TOLERANCE for o, p in mp.probs.items()):
            continue
        out += [{
            "forecast_id": f"{base}-c{last_n[base] + 1}", "created_at_utc": created, "logged_at_utc": _ts(now),
            "github_user": "", "forecaster": "model", "version": "A", "independent": "",
            "meeting_id": meeting, "meeting_decision_date": mp.meeting_decision_date,
            "outcome": o, "prob": round(p, 6),
            "reason": f"correction, reconstructed from the saved snapshot: {why} (venues: {'+'.join(mp.venues_used)})",
            "market_snapshot_file": file, "issue_url": "",
        } for o, p in mp.probs.items()]
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Append corrected version A rows")
    p.add_argument("--reason", required=True)
    p.add_argument("--csv", default=str(FORECASTS_CSV))
    p.add_argument("--log", action="store_true", help="append to forecasts.csv")
    args = p.parse_args(argv)
    settings = load_yaml("rulebook_v1.yaml")["market_prior"]
    with Path(args.csv).open() as f:
        logged = list(csv.DictReader(f))
    rows = correction_rows(logged, settings, args.reason, datetime.now(timezone.utc))
    old = {(r["forecast_id"], r["meeting_id"], r["outcome"]): r["prob"] for r in logged}
    for r in rows:
        if r["outcome"] == "hike25":
            base = re.sub(r"-c\d+$", "", r["forecast_id"])
            print(f"{r['forecast_id']} {r['meeting_id']} hike25 {old[(base, r['meeting_id'], 'hike25')]} -> {r['prob']}")
    print(f"{append_rows(Path(args.csv), rows) if args.log else 0} rows logged of {len(rows)} to correct", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
