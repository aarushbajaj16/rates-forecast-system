"""Synthetic-data tests: a known rate path is turned into futures prices, then recovered."""
from datetime import date, timedelta

import numpy as np
import pytest

from boj.calendar import load_meetings
from boj.config import load_yaml
from boj.curve import (CurveError, contract_period, expected_move_bp, implied_path, model_prices,
                       policy_rate_on, tona_spread)

CFG = load_yaml("path_v1.yaml")
RATES = [{"effective": date(2026, 6, 17), "rate": 1.00}, {"effective": date(2026, 12, 21), "rate": 1.50}]
AS_OF = date(2026, 12, 29)
MEETINGS = [m for m in load_meetings().values() if m.effective and m.effective > AS_OF]
CONTRACTS = ["202612", "202703", "202706", "202709", "202712"]
SPREAD = -0.023


def fixings(spread=SPREAD, end=date(2026, 12, 28)):
    out, d = {}, date(2026, 12, 16)
    while d <= end:
        if d.weekday() < 5:
            out[d] = policy_rate_on(d, RATES) + spread
        d += timedelta(days=1)
    return out


def prices_for(changes_bp):
    p = model_prices(CONTRACTS, np.array(changes_bp) / 100, MEETINGS, fixings(), RATES, SPREAD)
    return dict(zip(CONTRACTS, p))


def solve(prices, pm=None, fix=None):
    return implied_path(prices, MEETINGS, fix or fixings(), RATES, CFG, pm_bp=pm or {})


def test_contract_runs_between_third_wednesdays():
    assert contract_period("202703") == (date(2027, 3, 17), date(2027, 6, 16))
    assert contract_period("202612") == (date(2026, 12, 16), date(2027, 3, 17))


def test_no_change_priced_means_flat_path():
    r = solve(prices_for([0] * 8))
    assert r.changes_bp == pytest.approx([0] * 8, abs=0.01)
    assert r.rates == pytest.approx([1.5] * 8, abs=1e-4)


def test_price_worked_out_by_hand():
    # Rate certain to stay at 1.50, TONA 1.477: 91 days of daily compounding.
    by_hand = 100 - ((1 + 0.01477 / 365) ** 91 - 1) * 365 / 91 * 100
    assert prices_for([0] * 8)["202706"] == pytest.approx(by_hand, abs=1e-9)


def test_equal_moves_are_recovered_from_futures_alone():
    r = solve(prices_for([5] * 8))
    assert r.changes_bp == pytest.approx([5] * 8, abs=0.05)


def test_uneven_path_is_recovered_when_prediction_markets_agree_with_it():
    truth = [1, 18, 4, 12, 0, 6, 3, 2]
    r = solve(prices_for(truth), pm={m.id: x for m, x in zip(MEETINGS, truth)})
    assert r.changes_bp == pytest.approx(truth, abs=0.3)


def test_futures_are_matched_even_when_prediction_markets_disagree():
    r = solve(prices_for([0, 25, 0, 0, 25, 0, 0, 0]), pm={"2027-03": 0.0})
    assert max(abs(e) for e in r.price_error_bp.values()) < 0.5


def test_splitting_choice_changes_a_meeting_but_not_the_year_end():
    p = prices_for([0, 25, 0, 0, 25, 0, 0, 0])
    a, b = solve(p), solve(p, pm={"2027-03": 25.0, "2027-04": 0.0})
    assert b.changes_bp[1] - a.changes_bp[1] > 5
    assert a.rates[-1] == pytest.approx(b.rates[-1], abs=0.01)


def test_ignoring_the_spread_would_give_a_wrong_hike_chance():
    # The number-one pitfall: a 2.3bp gap misread as policy is worth about 9 points of a 25bp hike.
    p = prices_for([0] * 8)
    wrong = implied_path(p, MEETINGS, fixings(spread=0.0), RATES, CFG, pm_bp={})
    assert wrong.rates[-1] == pytest.approx(1.477, abs=0.002)


def test_spread_uses_only_fixings_since_the_last_change():
    f = fixings()
    f[date(2026, 12, 17)] = 0.5          # odd fixing under the old rate
    assert tona_spread(f, RATES, CFG["spread"]) == pytest.approx(SPREAD)


def test_stale_policy_rate_file_stops_the_run():
    with pytest.raises(CurveError, match="boj_policy_rates"):
        tona_spread(fixings(), RATES[:1], CFG["spread"])


def test_a_contract_with_no_open_meeting_left_does_not_break_the_solve():
    late = date(2027, 3, 8)
    f = {d: 1.477 for d in (date(2026, 12, 21) + timedelta(days=i) for i in range((late - date(2026, 12, 21)).days))}
    f.update({date(2026, 12, 16) + timedelta(days=i): 1.227 for i in range(5)})
    later = [m for m in MEETINGS if m.effective > late]
    p = dict(zip(CONTRACTS, model_prices(CONTRACTS, np.full(7, 0.03), later, f, RATES, SPREAD)))
    r = implied_path(p, later, f, RATES, CFG, pm_bp={})
    assert r.changes_bp == pytest.approx([3] * 7, abs=0.05)


def test_expected_move_from_prediction_market_odds():
    probs = {"cut_any": 0.1, "hold": 0.4, "hike25": 0.4, "hike_gt25": 0.1}
    assert expected_move_bp(probs, CFG["outcome_bp"]) == pytest.approx(12.5)


def test_a_change_decided_but_not_yet_in_force_is_the_starting_rate():
    # Priced on 18 Dec: the hike to 1.50 was announced but applies from 21 Dec.
    f = {date(2026, 12, 11) + timedelta(days=i): 0.977 for i in range(7) if i not in (1, 2)}
    p = dict(zip(CONTRACTS, model_prices(CONTRACTS, np.zeros(8), MEETINGS, f, RATES, SPREAD)))
    r = implied_path(p, MEETINGS, f, RATES, CFG, pm_bp={})
    assert r.start_rate == 1.50 and r.rates == pytest.approx([1.5] * 8, abs=1e-4)


def test_path_is_refused_after_a_decision_nobody_has_entered():
    from boj.curve import check_decisions_entered
    ms = list(load_meetings().values())
    check_decisions_entered(ms, "2026-12", date(2027, 1, 21))
    with pytest.raises(CurveError, match="2027-01"):
        check_decisions_entered(ms, "2026-12", date(2027, 1, 22))
