"""Work out today's scenario weights from saved prices, print them, and save them once frozen.

    python -m boj.scenario_log

While config/scenarios_v1.yaml is a draft the weights are printed as DRAFT and
never saved, so unfinished scenarios cannot enter the track record. Once frozen,
only settlement dates on or after `frozen_on` are saved: weights for earlier days
would be a reconstruction, made after choosing the scenarios.
"""
import sys
from datetime import date, datetime, timezone

from boj.config import REPO_ROOT, load_yaml
from boj.curve import tona_spread
from boj.futures import DATA, latest_snapshot, market_inputs, read_csv, save_new
from boj.scenarios import ScenarioFit, fit_weights

SCENARIOS_FILE = "scenarios_v1.yaml"


def is_live(cfg: dict, as_of: date) -> bool:
    return cfg["status"] == "frozen" and as_of >= cfg["frozen_on"]


def print_fit(cfg: dict, as_of: date, fit: ScenarioFit) -> None:
    label = "" if cfg["status"] == "frozen" else " (DRAFT scenarios, not saved)"
    print(f"Scenario weights, v{cfg['version']}, settlement prices of {as_of}{label}")
    for k, w in fit.weights.items():
        print(f"  {cfg['scenarios'][k]['name']:15} {w * 100:5.1f}%   +/- {fit.wobble[k] * 100:.0f} points for 1bp of price noise")
    print(f"  worst price mismatch {max(map(abs, fit.price_error_bp.values())):.1f}bp")
    for w in fit.warnings:
        print(f"  WARNING: {w}")


def run(cfg: dict) -> int:
    settlements, fixings = read_csv(DATA / "futures" / "tona_settlements.csv"), read_csv(DATA / "futures" / "tona_fixings.csv")
    if not settlements:
        print("no saved futures prices yet: nothing to do")
        return 0
    snap = latest_snapshot()
    i = market_inputs(settlements, fixings, snap)
    fit = fit_weights(i.prices, cfg, i.meetings, i.fixings, i.rates, tona_spread(i.fixings, i.rates, i.cfg["spread"]), i.pm_bp)
    print_fit(cfg, i.as_of, fit)
    if is_live(cfg, i.as_of):
        now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = [{"settlement_date": i.as_of.isoformat(), "computed_at_utc": now, "scenarios_version": cfg["version"],
                 "scenario": k, "weight": round(w, 6), "wobble": round(fit.wobble[k], 4),
                 "max_price_error_bp": round(max(map(abs, fit.price_error_bp.values())), 3), "warnings": "; ".join(fit.warnings),
                 "market_snapshot_file": snap.relative_to(REPO_ROOT).as_posix() if snap else ""}
                for k, w in fit.weights.items()]
        n = save_new(DATA / "scenario_weights.csv", rows, ["settlement_date", "scenarios_version", "scenario"])
        print(f"{n} weight rows saved", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(run(load_yaml(SCENARIOS_FILE)))
