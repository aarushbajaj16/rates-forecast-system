"""The market's BoJ rate path, worked out from TONA futures (layer 1).

Plain-language maths (longer, with a worked example: docs/curve_maths.md)
=========================================================================

1. What a price says
   A 3-month TONA future settles at 100 minus the average overnight rate
   (compounded daily) over its three months. So
       expected average rate = 100 - price.

2. From policy rate to TONA
   TONA trades slightly below the policy rate: TONA = policy rate + spread, with
   spread about -2bp now. The spread is measured, not assumed:
   the average of (TONA - policy rate) over the last few fixings since the last
   change. Getting it wrong by 2bp moves a 25bp hike probability by 8 points.

3. One equation per contract
   Let x_j be the market's expected change at meeting j. It counts in contract i
   only for the days after it takes effect, a share A_ij of the contract:
       (100 - price_i) - (rate if nothing changes)_i  =  sum_j A_ij x_j
   A move before the contract starts counts for all of it (A_ij = 1).

4. Too few equations
   There are about two meetings per contract, so many paths fit the prices
   equally well. We choose the path that makes this sum smallest:
       sum_i (futures miss_i / s_f)^2
     + sum_j (x_j - prediction-market move_j)^2 / s_p^2     (meetings they cover)
     + sum_j (x_{j+1} - x_j)^2 / s_s^2                       (similar neighbours)
   Each s is "how many bp off this source may be" (config/path_v1.yaml).
   s_f is tiny, so futures are matched almost exactly and the other two only
   decide the split. It is ordinary least squares: stack the equations, each
   divided by its s, and solve.

Honest limits
-------------
* x_j is an average. +12.5bp can mean a 50% chance of a hike, or a mix of cuts
  and big hikes; futures cannot tell these apart.
* The split between two meetings in one contract is a choice, not market data.
  `implied_path` with no prediction markets shows how much it matters.
* Prices include a risk premium that grows with distance. This is a benchmark,
  not a true probability.
* The last contract also covers early 2028; no 2028 move is modelled, so part of
  any 2028 move priced in is credited to late 2027.
* Every calendar day is compounded (weekends use the last rate). The exchange
  compounds business days; the difference is under 0.01bp.
"""
from dataclasses import dataclass, field
from datetime import date, timedelta

import numpy as np

from boj.calendar import Meeting


class CurveError(ValueError):
    pass


def _third_wednesday(year: int, month: int) -> date:
    first = date(year, month, 1)
    return first + timedelta(days=(2 - first.weekday()) % 7 + 14)


def contract_period(contract_month: str) -> tuple[date, date]:
    """First day, and the day after the last day, of the three months a contract averages."""
    y, m = int(contract_month[:4]), int(contract_month[4:])
    end = (y, m + 3) if m <= 9 else (y + 1, m - 9)
    return _third_wednesday(y, m), _third_wednesday(*end)


def policy_rate_on(day: date, rates: list[dict]) -> float:
    past = [r for r in rates if r["effective"] <= day]
    if not past:
        raise CurveError(f"no policy rate listed for {day}: add it to config/boj_policy_rates.yaml")
    return max(past, key=lambda r: r["effective"])["rate"]


def tona_spread(fixings: dict[date, float], rates: list[dict], cfg: dict) -> float:
    """Average (TONA - policy rate), in %, over recent fixings since the rate last changed.
    Right after a change there are none yet; then the fixings just before it are used,
    each against the rate that applied on its own day."""
    days = sorted(fixings)
    if not days:
        raise CurveError("no TONA fixings")
    known = [d for d in days if any(r["effective"] <= d for r in rates)]
    if not known:
        raise CurveError("no TONA fixing falls under a rate in config/boj_policy_rates.yaml")
    last_change = max(r["effective"] for r in rates if r["effective"] <= known[-1])
    use = [d for d in known if d >= last_change][-cfg["lookback_fixings"]:]
    s = float(np.mean([fixings[d] - policy_rate_on(d, rates) for d in use]))
    if abs(s) * 100 > cfg["max_abs_bp"]:
        raise CurveError(f"TONA is {s * 100:+.1f}bp from the listed policy rate: is config/boj_policy_rates.yaml up to date?")
    return s


def model_prices(contracts: list[str], changes: np.ndarray, meetings: list[Meeting],
                 fixings: dict[date, float], rates: list[dict], spread: float) -> np.ndarray:
    """Futures prices if the policy rate moved by exactly `changes` (in %) at each meeting.
    Days already fixed use the real TONA; later days use policy rate + spread."""
    last_fix = max(fixings)
    now = policy_rate_on(last_fix, rates)
    known_changes = [(r["effective"], r["rate"]) for r in rates if r["effective"] > last_fix]
    out = []
    for c in contracts:
        start, end = contract_period(c)
        growth, held = 1.0, None
        # start a few days early so that a weekend at the start knows its last fixing
        for i in range(-7, (end - start).days):
            d = start + timedelta(days=i)
            if d <= last_fix:
                held = fixings.get(d, held)
                r = held
            else:
                base = max([k for k in known_changes if k[0] <= d], default=(None, now))[1]
                r = base + spread + sum(x for x, m in zip(changes, meetings) if m.effective <= d)
            if i < 0:
                continue
            if r is None:
                raise CurveError(f"no TONA fixing for {d}, needed for contract {c}")
            growth *= 1 + r / 36500
        out.append(100 - (growth - 1) * 36500 / (end - start).days)
    return np.array(out)


def expected_move_bp(probs: dict[str, float], outcome_bp: dict[str, float]) -> float:
    return sum(p * outcome_bp[o] for o, p in probs.items())


def check_decisions_entered(meetings: list[Meeting], checked_through: str, as_of: date) -> None:
    """Stop if a meeting has happened that boj_policy_rates.yaml does not cover yet. Without this,
    a hike would be priced from the old rate and credited to the wrong meeting."""
    missed = [m.id for m in meetings if m.decision <= as_of and m.id > checked_through]
    if missed:
        raise CurveError(f"decision(s) {missed} not entered: update config/boj_policy_rates.yaml "
                         "(add a rate if it changed, and move checked_through_meeting on either way)")


@dataclass
class ImpliedPath:
    meetings: list[Meeting]
    contracts: list[str]
    start_rate: float                       # policy rate before the first meeting, %
    spread: float                           # TONA - policy rate, %
    changes_bp: list[float]                 # expected change at each meeting
    rates: list[float]                      # expected policy rate after each meeting, %
    price_error_bp: dict[str, float] = field(default_factory=dict)   # model minus market, per contract


def usable_contracts(prices: dict[str, float], meetings: list[Meeting], as_of: date) -> list[str]:
    """Contracts still running or ahead, up to the one covering the last published meeting."""
    last = max(m.effective for m in meetings)
    return [c for c in sorted(prices) if contract_period(c)[1] > as_of and contract_period(c)[0] <= last]


def share_matrix(contracts, x, meetings, fixings, rates, spread) -> tuple[np.ndarray, np.ndarray]:
    """(rate of each contract at path x, share A_ij), in %. Shares are measured by nudging
    each meeting's change by 1bp and seeing how far each contract's rate moves."""
    base = 100 - model_prices(contracts, x, meetings, fixings, rates, spread)
    cols = []
    for j in range(len(meetings)):
        nudged = x.copy()
        nudged[j] += 0.01
        cols.append((100 - model_prices(contracts, nudged, meetings, fixings, rates, spread) - base) / 0.01)
    return base, np.array(cols).T


def implied_path(prices: dict[str, float], meetings: list[Meeting], fixings: dict[date, float],
                 rates: list[dict], cfg: dict, pm_bp: dict[str, float]) -> ImpliedPath:
    """prices: contract month -> settlement price. meetings: the ones still to come, in order.
    pm_bp: meeting id -> expected move from prediction markets, in bp (may be empty)."""
    if not meetings:
        raise CurveError("no meetings ahead: add next year's dates to config/boj_meetings.yaml")
    spread = tona_spread(fixings, rates, cfg["spread"])
    contracts = usable_contracts(prices, meetings, max(fixings))
    target = np.array([100 - prices[c] for c in contracts])
    s_f, s_p, s_s = (cfg["split"][k] / 100 for k in ("futures_bp", "prediction_markets_bp", "smoothness_bp"))
    n = len(meetings)
    covered = [j for j, m in enumerate(meetings) if m.id in pm_bp]
    pick = np.eye(n)[covered]                                # rows that select x_j
    diff = np.diff(np.eye(n), axis=0)                        # rows that give x_{j+1} - x_j

    x = np.zeros(n)
    for _ in range(3):       # shares barely depend on the path (compounding), so this settles at once
        rate, A = share_matrix(contracts, x, meetings, fixings, rates, spread)
        lhs = np.vstack([A / s_f, pick / s_p, diff / s_s])
        rhs = np.concatenate([(target - rate + A @ x) / s_f,
                              [pm_bp[meetings[j].id] / 100 / s_p for j in covered], np.zeros(n - 1)])
        x = np.linalg.lstsq(lhs, rhs, rcond=None)[0]

    start = policy_rate_on(meetings[0].effective - timedelta(days=1), rates)   # includes a change announced but not yet in force
    fitted = model_prices(contracts, x, meetings, fixings, rates, spread)
    err = {c: float((prices[c] - p) * 100) for c, p in zip(contracts, fitted)}
    return ImpliedPath(meetings, contracts, start, spread, [float(v) * 100 for v in x],
                       [float(v) for v in start + np.cumsum(x)], err)
