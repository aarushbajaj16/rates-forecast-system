"""Synthetic-data tests: mix known scenarios, price the mix, recover the weights."""
import copy
from datetime import date, timedelta

import numpy as np
import pytest

from boj.calendar import load_meetings
from boj.config import load_yaml
from boj.curve import model_prices, policy_rate_on
from boj.scenarios import ScenarioError, check_scenarios, fit_weights, mix_path, simplex_least_squares

CFG = load_yaml("scenarios_v1.yaml")
RATES = [{"effective": date(2026, 12, 21), "rate": 1.50}]
MEETINGS = [m for m in load_meetings().values() if m.effective and m.effective > date(2026, 12, 29)]
CONTRACTS = ["202612", "202703", "202706", "202709", "202712"]
SPREAD = -0.023
NAMES = list(CFG["scenarios"])


def fixings():
    old = {date(2026, 12, 16) + timedelta(days=i): 1.227 for i in range(5)}
    return old | {date(2026, 12, 21) + timedelta(days=i): 1.477 for i in range(8)}


def mixed_prices(weights):
    """Price of a contract = average of its prices in each world, weighted."""
    total = np.zeros(len(CONTRACTS))
    for n, w in zip(NAMES, weights):
        path = [CFG["scenarios"][n]["path"][m.id] for m in MEETINGS]
        total += w * model_prices(CONTRACTS, np.diff([1.5] + path), MEETINGS, fixings(), RATES, SPREAD)
    return dict(zip(CONTRACTS, total))


def fit(prices, pm=None, cfg=CFG):
    return fit_weights(prices, cfg, MEETINGS, fixings(), RATES, SPREAD, pm or {})


def test_simplex_solution_by_hand():
    # Closest point to 0.3 on a line between 0 and 1: weights 70/30.
    assert simplex_least_squares(np.array([[0.0, 1.0]]), np.array([0.3])) == pytest.approx([0.7, 0.3])
    # A target beyond the end cannot need more than 100% of one scenario.
    assert simplex_least_squares(np.array([[0.0, 1.0]]), np.array([1.4])) == pytest.approx([0.0, 1.0])


def test_simplex_solution_beats_every_grid_point():
    rng = np.random.default_rng(0)
    for _ in range(20):
        M, y = rng.normal(size=(5, 3)), rng.normal(size=5)
        w = simplex_least_squares(M, y)
        assert w.min() >= 0 and w.sum() == pytest.approx(1)
        grid = [np.array([a, b, 20 - a - b]) / 20 for a in range(21) for b in range(21 - a)]
        assert np.sum((M @ w - y) ** 2) <= min(np.sum((M @ g - y) ** 2) for g in grid) + 1e-12


@pytest.mark.parametrize("truth", [[.4, .3, .2, .1], [1, 0, 0, 0], [0, .5, 0, .5], [.25] * 4])
def test_known_mix_is_recovered_from_futures_prices(truth):
    r = fit(mixed_prices(truth))
    assert [r.weights[n] for n in NAMES] == pytest.approx(truth, abs=0.01)
    assert max(map(abs, r.price_error_bp.values())) < 0.05


def test_prediction_markets_steady_the_weights():
    p = mixed_prices([.4, .3, .2, .1])
    path = mix_path(CFG, dict(zip(NAMES, [.4, .3, .2, .1])), MEETINGS)
    moves = np.diff([1.5] + path)[:3] * 100
    pm = {m.id: float(x) for m, x in zip(MEETINGS, moves)}
    assert max(fit(p, pm).wobble.values()) < max(fit(p).wobble.values())


def test_two_lookalike_paths_are_refused():
    cfg = copy.deepcopy(CFG)
    cfg["scenarios"]["twin"] = copy.deepcopy(cfg["scenarios"]["central"])
    cfg["scenarios"]["twin"]["path"]["2027-12"] = 2.25          # differs only at the very last meeting
    with pytest.raises(ScenarioError, match="central.*twin"):
        fit(mixed_prices([1, 0, 0, 0]), cfg=cfg)


def test_market_outside_every_scenario_gets_a_poor_fit_warning():
    p = {c: v - 1.5 for c, v in mixed_prices([0, 1, 0, 0]).items()}     # 150bp higher than even Fast
    assert any("no mix" in w for w in fit(p).warnings)
    assert not any("no mix" in w for w in fit(mixed_prices([.4, .3, .2, .1])).warnings)


def test_paths_must_cover_the_published_meetings_in_real_steps():
    check_scenarios(CFG, MEETINGS)
    for change, msg in ((lambda p: p.pop("2027-06"), "2027-06"), (lambda p: p.update({"2027-06": 175}), "175")):
        cfg = copy.deepcopy(CFG)
        change(cfg["scenarios"]["fast"]["path"])
        with pytest.raises(ScenarioError, match=msg):
            check_scenarios(cfg, MEETINGS)


def test_shipped_file_is_labelled_draft():
    assert CFG["status"] == "draft" and CFG["frozen_on"] is None


def test_real_prices_of_29_december():
    p = {"202612": 98.5225, "202703": 98.315, "202706": 98.145, "202709": 98.075, "202712": 98.0325}
    r = fit(p, {"2027-01": 1.3, "2027-03": 19.3, "2027-04": 7.6})
    assert sum(r.weights.values()) == pytest.approx(1)
    assert max(r.weights, key=r.weights.get) == "central" and 0.05 < r.weights["downturn"] < 0.2


def test_scenario_overtaken_by_events_is_flagged():
    # The BoJ held in March, so Central and Fast (both hiked in March) are out of date.
    after_march = [m for m in MEETINGS if m.id > "2027-03"]
    fix = {date(2026, 12, 21) + timedelta(days=i): 1.477 for i in range(95)}
    p = dict(zip(CONTRACTS[1:], model_prices(CONTRACTS[1:], np.zeros(6), after_march, fix, RATES, SPREAD)))
    w = " ".join(fit_weights(p, CFG, after_march, fix, RATES, SPREAD, {}).warnings)
    assert "Central" in w and "Fast" in w and "Late and done assumed" not in w
