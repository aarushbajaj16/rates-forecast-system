"""The one-page weekly brief: market path, scenario weights, your view, the gap, and last time's result.

    python -m boj.weekly_page                       # rewrite data/reports/latest.md
    python -m boj.weekly_page --copy issue-20       # also keep a dated copy (when a view is logged)

The gap, in one line of maths
-----------------------------
Your path minus the market's path = sum over scenarios of
    (your weight - market weight) x (that scenario's rate).
Only the points you moved matter. A scenario mix never fits prices perfectly, and this
way the leftover misfit is not mistaken for a view.

"How the last view did" compares the futures rate on the view's date with today's, on the
contract where the gap was biggest. One week's move is mostly noise: it is a log, not a score.
"""
import argparse
import html
import sys
from pathlib import Path

from boj.config import load_yaml
from boj.curve import contract_period, implied_path, tona_spread
from boj.futures import DATA, latest_snapshot, market_inputs, read_csv
from boj.scenario_log import SCENARIOS_FILE
from boj.scenarios import fit_weights


def _safe(text: str) -> str:
    """Typed text goes on one line, with no HTML and no table breaks."""
    return html.escape(" ".join(str(text).split()), quote=False).replace("|", "/")


def _window(contract: str) -> str:
    a, b = contract_period(contract)
    return f"{a:%B %Y} to {b:%B %Y}"


def contract_gaps(view: list[dict], scenario_rates: dict[str, dict[str, float]]) -> dict[str, float]:
    """contract -> your average rate minus the market's, in bp."""
    return {c: 100 * sum((float(r["weight"]) - float(r["market_weight"])) * rates[r["scenario"]] for r in view)
            for c, rates in scenario_rates.items()}


def _group(views: list[dict]) -> list[list[dict]]:
    by_id: dict[str, list[dict]] = {}
    for r in views:
        by_id.setdefault(r["view_id"], []).append(r)
    return sorted(by_id.values(), key=lambda v: v[0]["created_at_utc"])


def previous_view(views: list[dict], day: str) -> list[dict] | None:
    """The latest view that was made on prices older than `day`."""
    old = [v for v in _group(views) if v[0]["settlement_date"] < day]
    return old[-1] if old else None


def _rate(settlements: list[dict], day: str, contract: str) -> float | None:
    return next((100 - float(r["settlement_price"]) for r in settlements
                 if r["settlement_date"] == day and r["contract_month"] == contract), None)


def since_then(view: list[dict], gaps: dict[str, float], settlements: list[dict], day: str) -> str:
    v = view[0]
    if max(map(abs, gaps.values())) < 0.05:
        return f"The view of {v['created_at_utc'][:10]} agreed with the market, so there is nothing to compare."
    c = max(gaps, key=lambda k: abs(gaps[k]))
    then, now = _rate(settlements, v["settlement_date"], c), _rate(settlements, day, c)
    if then is None or now is None:
        return f"The view of {v['created_at_utc'][:10]} was about a contract that no longer trades."
    move = (now - then) * 100
    if abs(move) < 0.05:
        verdict = "It has not moved"
    else:
        verdict = f"It is now {abs(move):.1f}bp {'higher' if move > 0 else 'lower'}, {'towards' if move * gaps[c] > 0 else 'away from'} that view"
    return (f"On {v['created_at_utc'][:10]}, {_safe(v['forecaster'])} expected rates {abs(gaps[c]):.1f}bp "
            f"{'above' if gaps[c] > 0 else 'below'} the market for {_window(c)}. {verdict}. "
            f"Reason given: {_safe(v['reason'])}. One move like this is mostly noise.")


def _fit(settlements, fixings, cfg, snapshot):
    i = market_inputs(settlements, fixings, snapshot)
    return i, fit_weights(i.prices, cfg, i.meetings, i.fixings, i.rates, tona_spread(i.fixings, i.rates, i.cfg["spread"]), i.pm_bp)


def build_page(settlements: list[dict], fixings: list[dict], cfg: dict, views: list[dict], snapshot: Path | None) -> str:
    i, fit = _fit(settlements, fixings, cfg, snapshot)
    path = implied_path(i.prices, i.meetings, i.fixings, i.rates, i.cfg, i.pm_bp)
    alone = implied_path(i.prices, i.meetings, i.fixings, i.rates, i.cfg, {})
    day, scen, draft = i.as_of.isoformat(), cfg["scenarios"], cfg["status"] != "frozen"
    current = [v for v in _group(views) if str(v[0]["scenarios_version"]) == str(cfg["version"])]
    view = current[-1] if current else None
    moved = {r["scenario"]: float(r["weight"]) - float(r["market_weight"]) for r in view or []}

    out = [f"# BoJ weekly page: prices of {i.as_of.day} {i.as_of:%B %Y}", ""]
    if draft:
        out += ["> **DRAFT.** The scenarios have not been approved, so the weights below are a preview and are not recorded.", ""]
    out += [f"The market expects the BoJ's rate to go from {path.start_rate:.2f}% to about {path.rates[-1]:.2f}% "
            f"by {i.meetings[-1].decision:%B %Y}.", ""]
    out += [f"> ⚠️ {_safe(w)}" for w in fit.warnings] + ([""] if fit.warnings else [])

    out += ["## Which future is priced", "", "| Scenario | What happens | Market weight | Noise | Your weight |", "|---|---|---|---|---|"]
    for k, w in fit.weights.items():
        mine = f"{float(next(r['weight'] for r in view if r['scenario'] == k)) * 100:.0f}% ({moved[k] * 100:+.0f})" if view else "-"
        out.append(f"| {_safe(scen[k]['name'])} | {_safe(scen[k]['reasoning'])} | {w * 100:.0f}% | ±{fit.wobble[k] * 100:.0f} | {mine} |")
    out += ["", "Noise is how many points a weight moves if prices are off by 1bp (0.01%). Ignore changes smaller than that."]
    if view and view[0]["settlement_date"] != day:
        out += ["", f"Your weights were set from the market's weights of {view[0]['settlement_date']}, so they may not line up with today's."]

    out += ["", "## Your view", ""]
    if view:
        gaps = contract_gaps(view, fit.scenario_rates)
        c = max(gaps, key=lambda k: abs(gaps[k]))
        out.append(f"**Biggest gap:** {gaps[c]:+.1f}bp against the market, in the contract covering {_window(c)}." if abs(gaps[c]) >= 0.05
                   else "**No gap:** your weights equal the market's.")
        out += [f"**Why:** {_safe(view[0]['reason'])}  ", f"**What would prove it wrong:** {_safe(view[0]['wrong_if'])}  ",
                f"Logged {view[0]['created_at_utc']} by {_safe(view[0]['forecaster'])} ({view[0]['view_id']})."]
        out[-4] += "  "
    else:
        out.append("No view logged. " + ("Views open once the scenarios are frozen." if draft else
                   "Open a **View** issue to move points between scenarios."))

    out += ["", "## Rate path by meeting", "", "| Meeting | Market rate after, % | Market move, bp | Futures alone, bp | Your gap, bp |", "|---|---|---|---|---|"]
    for j, m in enumerate(i.meetings):
        gap = f"{round(100 * sum(d * scen[k]['path'][m.id] for k, d in moved.items()), 1) + 0.0:+.1f}" if view else "-"   # + 0.0 turns -0.0 into 0.0
        out.append(f"| {m.decision.day} {m.decision:%b %Y} | {path.rates[j]:.2f} | {path.changes_bp[j]:+.1f} | {alone.changes_bp[j]:+.1f} | {gap} |")
    out += ["", "Each futures contract covers about two meetings. Where the two move columns differ, the timing is a judgement, not market data."]

    prev = previous_view(views, day)
    out += ["", "## How the last view did", ""]
    if prev:
        old_day, version = prev[0]["settlement_date"], prev[0]["scenarios_version"]
        old_cfg = cfg if str(version) == str(cfg["version"]) else load_yaml(f"scenarios_v{version}.yaml")
        _, old_fit = _fit([r for r in settlements if r["settlement_date"] <= old_day], fixings, old_cfg, None)
        out.append(since_then(prev, contract_gaps(prev, old_fit.scenario_rates), settlements, day))
    else:
        out.append("Nothing to compare yet.")

    out += ["", "---", "", "Weights show which mix of these scenarios fits futures prices. They are not true probabilities: other scenarios would give "
            "other weights, and prices include a risk premium. Sources: JPX settlement prices, Bank of Japan (TONA), Kalshi, Polymarket.", ""]
    return "\n".join(out)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Write the weekly page")
    p.add_argument("--copy", default="", help="also write a dated copy with this name, e.g. issue-20")
    args = p.parse_args(argv)
    settlements, fixings = (read_csv(DATA / "futures" / f"tona_{x}.csv") for x in ("settlements", "fixings"))
    if not settlements:
        print("no saved futures prices yet: nothing to do")
        return 0
    page = build_page(settlements, fixings, load_yaml(SCENARIOS_FILE), read_csv(DATA / "views.csv"), latest_snapshot())
    reports = DATA / "reports"
    reports.mkdir(exist_ok=True)
    (reports / "latest.md").write_text(page)
    if args.copy:
        day = max(r["settlement_date"] for r in settlements)
        copy = reports / f"{day}-{args.copy}.md"
        if not copy.exists():
            copy.write_text(page)
    print(page)
    return 0


if __name__ == "__main__":
    sys.exit(main())
