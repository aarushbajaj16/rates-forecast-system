"""Code-generated forecasts: version A (market only) and version B (rules).

Run after each snapshot (the daily workflow does this):

    python -m boj.model_forecast --snapshot-file data/snapshots/2026/<file>.csv          # print only
    python -m boj.model_forecast --snapshot-file ... --log                               # also append to forecasts.csv

* The forecast time is the snapshot's fetched_at_utc, so the forecast and the
  market it is compared with are taken at the same moment.
* Only meetings whose forecast cutoff (00:00 Tokyo on decision day) is after
  that time get a forecast.
* Version A is always logged. Version B is only logged when the rulebook's
  status is `frozen`; while it is `placeholder` it is printed, never logged,
  so no made-up number enters the track record.
* Rows are the same long format as typed forecasts (docs/data_schema.md),
  forecast_id A-<snapshot time> / B-<snapshot time>. Signals added to
  signals.csv later cannot change a row already logged: that is what makes
  version B's track record live rather than reconstructed.
"""
import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path

from boj.calendar import forecast_cutoff_utc, load_meetings
from boj.config import CONFIG_DIR, REPO_ROOT, load_yaml
from boj.forecast_log import FORECASTS_CSV, append_rows
from boj.market_prior import market_prior, read_snapshot, snapshot_time, unknown_labels
from boj.update import counted_signals, load_rulebook, load_signals, update_meeting

DEFAULT_RULEBOOK = CONFIG_DIR / "rulebook_v1.yaml"
SIGNALS_CSV = REPO_ROOT / "data" / "signals.csv"


def _ts(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build(snapshot_rows: list[dict], rulebook: dict, observations: list, snapshot_file: str,
          logged_at: datetime, outcomes: list[str] | None = None) -> dict:
    """Returns {'A': rows, 'B': rows, 'results': {meeting_id: (MeetingPrior, UpdateResult)}}."""
    outcomes = outcomes or load_yaml("outcomes.yaml")["forecast_outcomes"]
    as_of = snapshot_time(snapshot_rows)
    meetings = load_meetings()
    priors = market_prior(snapshot_rows, rulebook["market_prior"], outcomes)
    open_ids = sorted((m.id for m in meetings.values() if forecast_cutoff_utc(m) > as_of),
                      key=lambda i: meetings[i].decision)
    stamp = as_of.strftime("%Y-%m-%dT%H%M%SZ")
    rb_name = f"rulebook_v{rulebook['version']} ({rulebook['status']})"
    out = {"A": [], "B": [], "results": {}}
    for idx, mid in enumerate(open_ids, start=1):
        if mid not in priors:
            continue
        mp = priors[mid]
        res = update_meeting(mp.probs, counted_signals(observations, rulebook, as_of, idx), rulebook)
        out["results"][mid] = (mp, res)
        used = ",".join(c.signal_id for c in res.counted) or "none"
        reasons = {
            "A": f"market prior: {rulebook['market_prior']['combine']} of {'+'.join(mp.venues_used)} mid, renormalised",
            "B": f"{rb_name}; signals counted: {used}",
        }
        for version, probs in (("A", mp.probs), ("B", res.posterior)):
            out[version] += [{
                "forecast_id": f"{version}-{stamp}", "created_at_utc": _ts(as_of), "logged_at_utc": _ts(logged_at),
                "github_user": "", "forecaster": "model", "version": version, "independent": "",
                "meeting_id": mid, "meeting_decision_date": mp.meeting_decision_date,
                "outcome": o, "prob": round(probs[o], 6), "reason": reasons[version],
                "market_snapshot_file": snapshot_file, "issue_url": "",
            } for o in outcomes]
    return out


def _print(results: dict, outcomes: list[str]) -> None:
    print(f"{'meeting':8} {'ver':3} " + " ".join(f"{o:>9}" for o in outcomes) + "  signals")
    for mid, (mp, res) in results.items():
        print(f"{mid:8} {'A':3} " + " ".join(f"{mp.probs[o]:9.3f}" for o in outcomes) + f"  venues={'+'.join(mp.venues_used)}")
        sig = "; ".join(f"{c.signal_id}={c.value:g}" for c in res.counted) or "-"
        print(f"{'':8} {'B':3} " + " ".join(f"{res.posterior[o]:9.3f}" for o in outcomes) + f"  {sig}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Version A and B forecasts from a snapshot")
    p.add_argument("--snapshot-file", required=True)
    p.add_argument("--rulebook", default=str(DEFAULT_RULEBOOK))
    p.add_argument("--signals", default=str(SIGNALS_CSV))
    p.add_argument("--csv", default=str(FORECASTS_CSV))
    p.add_argument("--log", action="store_true", help="append to forecasts.csv")
    args = p.parse_args(argv)
    if not args.snapshot_file:
        print("no snapshot file (fetch failed?): nothing to do", file=sys.stderr)
        return 0
    outcomes = load_yaml("outcomes.yaml")["forecast_outcomes"]
    rb = load_rulebook(Path(args.rulebook), outcomes)
    obs = load_signals(Path(args.signals), rb)
    snap = Path(args.snapshot_file)
    rel = snap.resolve().relative_to(REPO_ROOT).as_posix() if snap.resolve().is_relative_to(REPO_ROOT) else str(snap)
    rows = read_snapshot(snap)
    out = build(rows, rb, obs, rel, datetime.now(timezone.utc), outcomes)
    _print(out["results"], outcomes)
    if args.log:
        n = append_rows(Path(args.csv), out["A"])
        msg = f"logged {n} version A rows"
        if rb["status"] == "frozen":
            msg += f", {append_rows(Path(args.csv), out['B'])} version B rows"
        else:
            msg += "; version B not logged (rulebook status is placeholder)"
        print(msg, file=sys.stderr)
    unknown = unknown_labels(rows)
    if unknown:   # everything usable is logged first; then fail so that somebody notices
        print("ERROR: unknown outcome labels, venue skipped: " + "; ".join(unknown), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
