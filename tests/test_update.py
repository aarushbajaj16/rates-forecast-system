"""Synthetic-data tests for the market prior, the log-odds update and versions A/B."""
import copy
import csv
import math
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from boj.market_prior import market_prior, row_price
from boj.model_forecast import build, main as model_main
from boj.update import (Observation, RulebookError, check_rulebook, counted_signals, load_signals,
                        log_odds_update, update_meeting)

OUTCOMES = ["cut_any", "hold", "hike25", "hike_gt25"]
REPO = Path(__file__).resolve().parent.parent
T0 = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
SETTINGS = {"venues": ["kalshi", "polymarket"], "combine": "mean", "sum_tolerance": 0.1, "prob_floor": 0.0}


def rulebook(**signal_lrs):
    """A synthetic rulebook. signal_lrs: name -> (cluster, {outcome: beta}, meetings_ahead, expires)."""
    rb = {"version": 9, "status": "frozen", "market_prior": dict(SETTINGS, prob_floor=0.002),
          "update": {"reference_outcome": "hold", "cap_log_odds": 10.0},
          "clusters": {"c1": "", "c2": ""}, "signals": {}}
    for name, (cluster, lr, ahead, exp) in signal_lrs.items():
        rb["signals"][name] = {"cluster": cluster, "log_lr": lr, "meetings_ahead": ahead, "expires_after_days": exp}
    check_rulebook(rb, OUTCOMES)
    return rb


def snap_row(venue, meeting, outcome, bid, ask, last="", t=T0, decision="2027-03-18"):
    return {"fetched_at_utc": t.strftime("%Y-%m-%dT%H:%M:%SZ"), "venue": venue, "meeting_id": meeting,
            "meeting_decision_date": decision, "calendar_match": "True", "outcome": outcome,
            "yes_bid": bid, "yes_ask": ask, "last_price": last, "quoted_price": ""}


# ---------- market prior ----------

def test_price_is_mid_then_last():
    assert row_price({"yes_bid": "0.4", "yes_ask": "0.5", "last_price": "0.9"}) == pytest.approx(0.45)
    assert row_price({"yes_bid": "", "yes_ask": "0.5", "last_price": "0.3"}) == pytest.approx(0.3)


def test_prior_collapses_cuts_renormalises_and_averages_venues():
    rows = [snap_row("kalshi", "2027-03", "cut25", 0.04, 0.06), snap_row("kalshi", "2027-03", "cut_gt25", 0.0, 0.0),
            snap_row("kalshi", "2027-03", "hold", 0.50, 0.60), snap_row("kalshi", "2027-03", "hike25", 0.40, 0.40),
            snap_row("kalshi", "2027-03", "hike_gt25", 0.0, 0.0),
            snap_row("polymarket", "2027-03", "cut_any", 0.0, 0.0), snap_row("polymarket", "2027-03", "hold", 0.6, 0.6),
            snap_row("polymarket", "2027-03", "hike25", 0.4, 0.4), snap_row("polymarket", "2027-03", "hike_gt25", 0, 0)]
    p = market_prior(rows, SETTINGS, OUTCOMES)["2027-03"]
    # kalshi: 0.05, 0.55, 0.40, 0 -> sum 1.00 ; polymarket: 0, 0.6, 0.4, 0
    assert p.probs["cut_any"] == pytest.approx(0.025)
    assert p.probs["hold"] == pytest.approx(0.575)
    assert sum(p.probs.values()) == pytest.approx(1.0)
    assert p.venues_used == ["kalshi", "polymarket"]


def test_venue_with_missing_leg_is_skipped_not_guessed():
    rows = [snap_row("kalshi", "2027-03", "hold", 0.5, 0.5),          # hike leg missing: sums to 0.5
            snap_row("polymarket", "2027-03", "hold", 0.6, 0.6), snap_row("polymarket", "2027-03", "hike25", 0.4, 0.4)]
    p = market_prior(rows, SETTINGS, OUTCOMES)["2027-03"]
    assert p.venues_used == ["polymarket"] and "kalshi" in p.skipped
    assert p.probs["hold"] == pytest.approx(0.6)


def test_floor_keeps_every_outcome_movable():
    rows = [snap_row("polymarket", "2027-03", "hold", 1.0, 1.0)]
    p = market_prior(rows, dict(SETTINGS, prob_floor=0.01), OUTCOMES)["2027-03"]
    assert min(p.probs.values()) >= 0.0095 and sum(p.probs.values()) == pytest.approx(1.0)


# ---------- the update maths ----------

def test_no_shift_means_b_equals_a():
    prior = {"cut_any": 0.05, "hold": 0.55, "hike25": 0.35, "hike_gt25": 0.05}
    post, _ = log_odds_update(prior, {}, "hold", cap=1.0)
    assert post == pytest.approx(prior)


def test_update_is_bayes_rule_in_odds_form():
    """Two outcomes, prior 50/50, LR 3 for hike: posterior odds 3, so p = 0.75."""
    prior = {"hold": 0.5, "hike25": 0.5}
    post, _ = log_odds_update(prior, {"hike25": math.log(3)}, "hold", cap=10)
    assert post["hike25"] == pytest.approx(0.75)
    # four outcomes: odds of each k against hold multiply by exp(s_k)
    prior = {"cut_any": 0.1, "hold": 0.6, "hike25": 0.2, "hike_gt25": 0.1}
    s = {"cut_any": -0.5, "hike25": 0.7, "hike_gt25": 0.2}
    post, _ = log_odds_update(prior, s, "hold", cap=10)
    for k in s:
        assert math.log(post[k] / post["hold"]) == pytest.approx(math.log(prior[k] / prior["hold"]) + s[k])


def test_cap_clips_each_log_odds_shift():
    prior = {"hold": 0.5, "hike25": 0.5}
    post, capped = log_odds_update(prior, {"hike25": 5.0}, "hold", cap=1.0)
    assert capped["hike25"] == 1.0
    assert post["hike25"] == pytest.approx(math.e / (1 + math.e))   # 0.731


def test_contributions_scale_with_value_and_add_across_clusters():
    rb = rulebook(a=("c1", {"hike25": 0.4}, None, 30), b=("c2", {"hike25": 0.1}, None, 30))
    obs = [Observation(T0 - timedelta(days=1), "a", 2.0), Observation(T0 - timedelta(days=1), "b", -1.0)]
    res = update_meeting({"hold": 0.5, "hike25": 0.5}, counted_signals(obs, rb, T0, 1), rb)
    assert res.shift["hike25"] == pytest.approx(2.0 * 0.4 - 0.1)


def test_one_vote_per_cluster_largest_effect_wins():
    rb = rulebook(ueda=("c1", {"hike25": 0.3}, None, 30), deputy=("c1", {"hike25": 0.5}, None, 30))
    obs = [Observation(T0 - timedelta(days=2), "ueda", 1.0), Observation(T0 - timedelta(days=1), "deputy", 1.0)]
    counted = counted_signals(obs, rb, T0, 1)
    assert [c.signal_id for c in counted] == ["deputy"]          # not 0.3 + 0.5


def test_latest_observation_of_a_signal_replaces_earlier_ones():
    rb = rulebook(leak=("c1", {"hike25": 1.0}, None, 30))
    obs = [Observation(T0 - timedelta(days=5), "leak", 1.0), Observation(T0 - timedelta(days=1), "leak", -1.0)]
    assert [c.value for c in counted_signals(obs, rb, T0, 1)] == [-1.0]


def test_no_hindsight_future_observations_ignored():
    rb = rulebook(leak=("c1", {"hike25": 1.0}, None, 30))
    obs = [Observation(T0 + timedelta(minutes=1), "leak", 1.0)]
    assert counted_signals(obs, rb, T0, 1) == []


def test_expiry_and_meetings_ahead():
    rb = rulebook(leak=("c1", {"hike25": 1.0}, 1, 21))
    assert counted_signals([Observation(T0 - timedelta(days=22), "leak", 1.0)], rb, T0, 1) == []
    fresh = [Observation(T0 - timedelta(days=1), "leak", 1.0)]
    assert len(counted_signals(fresh, rb, T0, 1)) == 1
    assert counted_signals(fresh, rb, T0, 2) == []               # next meeting only


def test_rulebook_rejects_unknown_cluster_and_lr_on_reference():
    rb = rulebook(a=("c1", {"hike25": 0.1}, None, 30))
    bad = copy.deepcopy(rb); bad["signals"]["a"]["cluster"] = "nope"
    with pytest.raises(RulebookError, match="cluster"):
        check_rulebook(bad, OUTCOMES)
    bad = copy.deepcopy(rb); bad["signals"]["a"]["log_lr"] = {"hold": 0.2}
    with pytest.raises(RulebookError, match="log_lr"):
        check_rulebook(bad, OUTCOMES)


def test_shipped_template_is_valid_and_all_effects_are_zero():
    rb = yaml.safe_load((REPO / "config" / "rulebook_v1.yaml").read_text())
    check_rulebook(rb, OUTCOMES)
    assert rb["status"] == "placeholder"
    assert all(v == 0 for s in rb["signals"].values() for v in s["log_lr"].values())


def test_signals_csv_must_name_rulebook_signals(tmp_path):
    rb = rulebook(leak=("c1", {"hike25": 1.0}, None, 30))
    f = tmp_path / "signals.csv"
    f.write_text("observed_at_utc,signal_id,value,source_url,note\n2026-12-10T01:00:00Z,leek,1,,typo\n")
    with pytest.raises(RulebookError, match="not in the rulebook"):
        load_signals(f, rb)


def test_synthetic_world_correct_residual_lr_beats_market():
    """Simulated world where the market under-reacts to a signal by a known amount.
    Using that residual log-LR, B should beat A on average log score; using 0, B = A."""
    rng = random.Random(42)
    beta = 0.8
    score_a = score_b = 0.0
    rb = rulebook(sig=("c1", {"hike25": beta}, None, 30))
    for _ in range(4000):
        m = rng.uniform(0.1, 0.9)                     # market P(hike)
        x = rng.choice([-1.0, 1.0])                   # signal the market has not fully priced
        lo = math.log(m / (1 - m)) + beta * x         # true log-odds = market + residual
        hike = rng.random() < 1 / (1 + math.exp(-lo))
        obs = [Observation(T0 - timedelta(days=1), "sig", x)]
        res = update_meeting({"hold": 1 - m, "hike25": m}, counted_signals(obs, rb, T0, 1), rb)
        k = "hike25" if hike else "hold"
        score_a += math.log(res.prior[k])
        score_b += math.log(res.posterior[k])
    assert score_b > score_a


# ---------- versions A and B end to end ----------

def _snapshot_file(tmp_path):
    rows = [snap_row("polymarket", "2027-03", o, p, p) for o, p in
            [("cut_any", 0.02, ), ("hold", 0.5), ("hike25", 0.46), ("hike_gt25", 0.02)]]
    rows += [snap_row("polymarket", "2026-12", "hike25", 0.98, 0.98, decision="2026-12-18"),
             snap_row("polymarket", "2026-12", "hold", 0.02, 0.02, decision="2026-12-18")]
    f = tmp_path / "snap.csv"
    with f.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0]))
        w.writeheader(); w.writerows(rows)
    return f, rows


def test_build_writes_long_rows_for_open_meetings_only(tmp_path):
    _, rows = _snapshot_file(tmp_path)
    late = [dict(r, fetched_at_utc="2026-12-18T01:00:00Z") for r in rows]   # after Dec cutoff
    out = build(late, rulebook(), [], "snap.csv", T0, OUTCOMES)
    assert {r["meeting_id"] for r in out["A"]} == {"2027-03"}
    assert {r["version"] for r in out["A"]} == {"A"} and len(out["A"]) == 4
    assert out["A"][0]["forecast_id"] == "A-2026-12-18T010000Z"
    assert out["A"][0]["created_at_utc"] == "2026-12-18T01:00:00Z"       # forecast time = snapshot time


def test_placeholder_rulebook_never_logs_version_b(tmp_path):
    snap, _ = _snapshot_file(tmp_path)
    forecasts = tmp_path / "forecasts.csv"
    model_main(["--snapshot-file", str(snap), "--rulebook", str(REPO / "config" / "rulebook_v1.yaml"),
                "--signals", str(tmp_path / "none.csv"), "--csv", str(forecasts), "--log"])
    versions = {r["version"] for r in csv.DictReader(forecasts.open())}
    assert versions == {"A"}


def test_frozen_rulebook_logs_b(tmp_path):
    snap, _ = _snapshot_file(tmp_path)
    rb_file = tmp_path / "rb.yaml"
    rb_file.write_text(yaml.safe_dump(rulebook()))
    forecasts = tmp_path / "forecasts.csv"
    model_main(["--snapshot-file", str(snap), "--rulebook", str(rb_file),
                "--signals", str(tmp_path / "none.csv"), "--csv", str(forecasts), "--log"])
    assert {r["version"] for r in csv.DictReader(forecasts.open())} == {"A", "B"}


# ---------- unknown venue labels, and correcting what they broke ----------

def _kalshi_row(label, outcome, bid, ask):
    return {"fetched_at_utc": "2026-12-29T15:37:39Z", "venue": "kalshi", "meeting_id": "2027-01",
            "meeting_decision_date": "2027-01-22", "calendar_match": "True", "outcome_label_raw": label,
            "outcome": outcome, "yes_bid": bid, "yes_ask": ask, "last_price": "", "quoted_price": ""}


JAN_29_DEC = [_kalshi_row("Maintain current rate", "hold", 0.94, 0.97),
              _kalshi_row("Hike more than 25bps", "hike_gt25", 0.0, 0.01),
              _kalshi_row("Hike 1-25bps", "unmapped", 0.01, 0.06),
              _kalshi_row("Cut more than 25bps", "cut_gt25", 0.0, 0.01),
              _kalshi_row("Cut 1-25bps", "unmapped", 0.0, 0.02)]


def _write_snapshot(path, rows):
    import csv
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    return path


def test_venue_with_an_unknown_label_is_skipped_even_if_the_rest_sums_to_about_one():
    # The live error of 16-29 Dec 2026: the unknown leg was small, so the sum check passed
    # and P(hike25) was silently set to 0 for Kalshi.
    rows = [dict(r, outcome_label_raw="Brand new bracket") if r["outcome"] == "unmapped" else r for r in JAN_29_DEC]
    settings = {"venues": ["kalshi"], "combine": "mean", "sum_tolerance": 0.10, "prob_floor": 0.0}
    assert market_prior(rows, settings) == {}


def test_reading_an_old_snapshot_maps_labels_learned_since(tmp_path):
    from boj.market_prior import read_snapshot
    rows = read_snapshot(_write_snapshot(tmp_path / "s.csv", JAN_29_DEC))
    assert [r["outcome"] for r in rows] == ["hold", "hike_gt25", "hike25", "cut_gt25", "cut25"]


def test_model_run_fails_loudly_on_an_unknown_label_but_still_logs(tmp_path):
    rows = JAN_29_DEC + [dict(r, venue="polymarket", outcome_label_raw="?", outcome=o, yes_bid=p, yes_ask=p)
                         for r, o, p in zip(JAN_29_DEC, ["hold", "hike25", "hike_gt25", "cut25"], [0.95, 0.03, 0.01, 0.01])]
    rows[2] = dict(rows[2], outcome_label_raw="Brand new bracket")
    snap, out = _write_snapshot(tmp_path / "s.csv", rows), tmp_path / "f.csv"
    assert model_main(["--snapshot-file", str(snap), "--csv", str(out), "--signals", str(tmp_path / "none.csv"), "--log"]) == 2
    assert "polymarket" in out.read_text() and "kalshi" not in out.read_text()


def _logged(prob, fid="A-2026-12-29T153739Z", meeting="2027-01"):
    others = {"hold": 1 - prob, "cut_any": 0.0, "hike_gt25": 0.0}
    return [{"forecast_id": fid, "version": "A", "meeting_id": meeting, "outcome": o, "prob": str(p),
             "market_snapshot_file": "s.csv"} for o, p in {"hike25": prob, **others}.items()]


def test_correction_adds_new_rows_only_for_the_meeting_that_was_wrong(tmp_path):
    from datetime import datetime, timezone
    from boj.correct import correction_rows
    _write_snapshot(tmp_path / "s.csv", JAN_29_DEC)
    now = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)
    settings = {"venues": ["kalshi"], "combine": "mean", "sum_tolerance": 0.10, "prob_floor": 0.0}
    rows = correction_rows(_logged(0.0) + _logged(0.7, meeting="2027-03"), settings, "label fix", now, root=tmp_path)
    assert {r["forecast_id"] for r in rows} == {"A-2026-12-29T153739Z-c1"}
    assert {r["meeting_id"] for r in rows} == {"2027-01"}
    assert next(r["prob"] for r in rows if r["outcome"] == "hike25") == pytest.approx(0.035 / 1.01, abs=1e-6)
    assert rows[0]["created_at_utc"] == "2026-12-29T15:37:39Z"      # the market it describes
    assert rows[0]["logged_at_utc"] == "2026-12-30T02:00:00Z"       # when it was really written
    assert "label fix" in rows[0]["reason"] and "reconstruct" in rows[0]["reason"]


def test_correcting_twice_adds_nothing(tmp_path):
    from datetime import datetime, timezone
    from boj.correct import correction_rows
    _write_snapshot(tmp_path / "s.csv", JAN_29_DEC)
    now = datetime(2026, 12, 30, 2, 0, tzinfo=timezone.utc)
    settings = {"venues": ["kalshi"], "combine": "mean", "sum_tolerance": 0.10, "prob_floor": 0.0}
    logged = _logged(0.0)
    first = correction_rows(logged, settings, "label fix", now, root=tmp_path)
    assert first and correction_rows(logged + first, settings, "label fix", now, root=tmp_path) == []
