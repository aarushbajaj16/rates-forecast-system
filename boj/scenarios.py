"""How much weight the market puts on each scenario (layers 2 and 3).

Plain-language maths (longer, with a worked example: docs/scenarios_maths.md)
=============================================================================

1. Each scenario implies a price
   In scenario k the BoJ follows a known path, so we can work out what every
   futures contract would be worth: its average overnight rate, F_ik for contract i.

2. The market price is a weighted average
   If the market believes a mix w_1, ..., w_K of the scenarios, contract i should trade at
       sum_k w_k F_ik        with every w_k >= 0 and sum_k w_k = 1.

3. Find the mix that comes closest to the real prices y_i:
       minimise  sum_i ((sum_k w_k F_ik - y_i) / s_f)^2
               + sum_j ((sum_k w_k m_jk - pm_j) / s_p)^2
   The second line does the same for the expected move at each meeting covered by
   Kalshi and Polymarket (pm_j), where scenario k moves by m_jk. It steadies the answer.
   This is called constrained least squares on the simplex.

4. Solving it
   Without "w_k >= 0" there is a formula (least squares with one constraint). The only
   question is which weights are exactly 0. With 4 or 5 scenarios we try every
   possible set of non-zero ones (15 or 31 of them), solve each by formula, drop
   answers with a negative weight, and keep the best. Exact, with no black-box optimiser.

Fitting prices directly means no rule is needed for splitting a contract between its
two meetings: each scenario already says which meeting moves.

What the weights are NOT
------------------------
* Not true probabilities. They depend on which scenarios you wrote, and prices carry
  a risk premium.
* Not a full picture. Futures only reveal averages, so "certain +25bp" and "half
  +50bp, half nothing" look the same.
* Not exact. `wobble` says how many points each weight typically moves if every
  futures price is off by about 1bp. Changes smaller than that are noise.
"""
from dataclasses import dataclass, field
from datetime import date
from itertools import combinations

import numpy as np

from boj.calendar import Meeting
from boj.curve import model_prices, policy_rate_on, usable_contracts


class ScenarioError(ValueError):
    pass


def check_scenarios(cfg: dict, meetings: list[Meeting]) -> None:
    if cfg.get("status") not in ("draft", "frozen"):
        raise ScenarioError("scenarios file: status must be draft or frozen")
    if (cfg["status"] == "frozen") != bool(cfg.get("frozen_on")):
        raise ScenarioError("scenarios file: set frozen_on when, and only when, status is frozen")
    scen = cfg["scenarios"]
    if not 2 <= len(scen) <= 6:
        raise ScenarioError("scenarios file: use 2 to 6 scenarios (4 or 5 is best)")
    for s in scen.values():
        missing = [m.id for m in meetings if m.id not in s["path"]]
        if missing:
            raise ScenarioError(f"{s['name']}: no rate for meeting(s) {missing}")
        bad = [r for r in s["path"].values() if not isinstance(r, (int, float)) or not -1 <= r <= 10]
        if bad:
            raise ScenarioError(f"{s['name']}: rates must be in %, like 1.75; got {bad}")
    for (ka, a), (kb, b) in combinations(scen.items(), 2):
        gap = 100 * np.mean([abs(a["path"][m.id] - b["path"][m.id]) for m in meetings])
        if gap < cfg["fit"]["min_distance_bp"]:
            raise ScenarioError(f"scenarios {ka} and {kb} are almost the same path "
                                f"({gap:.1f}bp apart on average): merge them")


def scenario_path(s: dict, meetings: list[Meeting]) -> np.ndarray:
    return np.array([s["path"][m.id] for m in meetings], dtype=float)


def mix_path(cfg: dict, weights: dict[str, float], meetings: list[Meeting]) -> list[float]:
    """Expected policy rate after each meeting under these weights, %."""
    return [float(v) for v in sum(w * scenario_path(cfg["scenarios"][n], meetings) for n, w in weights.items())]


def simplex_least_squares(M: np.ndarray, y: np.ndarray) -> np.ndarray:
    """The w minimising |M w - y|^2 with w >= 0 and sum(w) = 1, found by trying every set of
    non-zero weights. For one set, "sum to 1" is built in by writing the last weight as
    1 minus the others, which leaves ordinary least squares."""
    K = M.shape[1]
    best, best_err = None, np.inf
    for size in range(1, K + 1):
        for on in combinations(range(K), size):
            last, rest = on[-1], list(on[:-1])
            w = np.zeros(K)
            if rest:
                w[rest] = np.linalg.lstsq(M[:, rest] - M[:, [last]], y - M[:, last], rcond=None)[0]
            w[last] = 1 - w[rest].sum()
            if w.min() < -1e-9:
                continue
            err = float(np.sum((M @ w - y) ** 2))
            if err < best_err - 1e-12:
                best, best_err = w, err
    return np.clip(best, 0, None) / np.clip(best, 0, None).sum()


@dataclass
class ScenarioFit:
    weights: dict[str, float]
    wobble: dict[str, float]                 # typical move of each weight for 1bp noise in prices
    price_error_bp: dict[str, float]         # per contract: rate implied by the mix minus the market's
    warnings: list[str] = field(default_factory=list)
    scenario_rates: dict[str, dict[str, float]] = field(default_factory=dict)   # contract -> scenario -> average rate, %


def fit_weights(prices: dict[str, float], cfg: dict, meetings: list[Meeting], fixings: dict[date, float],
                rates: list[dict], spread: float, pm_bp: dict[str, float]) -> ScenarioFit:
    check_scenarios(cfg, meetings)
    names, scen, opt = list(cfg["scenarios"]), cfg["scenarios"], cfg["fit"]
    start = policy_rate_on(max([max(fixings)] + [r["effective"] for r in rates if r["effective"] < meetings[0].effective]), rates)
    contracts = usable_contracts(prices, meetings, max(fixings))
    moves = np.array([np.diff(np.concatenate([[start], scenario_path(scen[n], meetings)])) for n in names]).T   # %, meeting x scenario
    F = np.array([100 - model_prices(contracts, moves[:, k], meetings, fixings, rates, spread) for k in range(len(names))]).T
    y = np.array([100 - prices[c] for c in contracts])
    covered = [j for j, m in enumerate(meetings) if m.id in pm_bp]
    M = np.vstack([F * 100 / opt["futures_bp"], moves[covered] * 100 / opt["prediction_markets_bp"]])
    pm = [pm_bp[meetings[j].id] / opt["prediction_markets_bp"] for j in covered]

    def solve(rate):
        return simplex_least_squares(M, np.concatenate([rate * 100 / opt["futures_bp"], pm]))

    w = solve(y)
    nudged = [np.mean([(solve(y + sign * 0.01 * e) - w) ** 2 for sign in (1, -1)], axis=0) for e in np.eye(len(y))]
    wobble = np.sqrt(np.sum(nudged, axis=0))
    err = (F @ w - y) * 100

    warnings = []
    before = max((i for s in scen.values() for i in s["path"] if i < meetings[0].id), default=None)
    if before:
        for s in scen.values():
            was = s["path"].get(before, start)
            if abs(was - start) > 0.01:
                warnings.append(f"{s['name']} assumed {was:.2f}% after {before}, but the rate is {start:.2f}%: write a new version")
    if max(abs(err)) > opt["poor_fit_bp"]:
        worst = contracts[int(np.argmax(abs(err)))]
        warnings.append(f"no mix of these scenarios fits the market: off by {max(abs(err)):.1f}bp on contract {worst}. A scenario may be missing")
    if max(wobble) * 100 > opt["unstable_points"]:
        warnings.append(f"weights are unstable: 1bp of price noise moves {scen[names[int(np.argmax(wobble))]]['name']} "
                        f"by about {max(wobble) * 100:.0f} points")
    return ScenarioFit(dict(zip(names, map(float, w))), dict(zip(names, map(float, wobble))),
                       dict(zip(contracts, map(float, err))), warnings,
                       {c: dict(zip(names, map(float, row))) for c, row in zip(contracts, F)})
