"""Version B: move the market prior by pre-registered signal likelihood ratios.

Plain-language maths (a longer, worked version is in docs/update_maths.md)
=========================================================================

Start: for one meeting, the market prior p_k over outcomes k in
{cut_any, hold, hike25, hike_gt25} (boj/market_prior.py). With no signals,
version B equals version A exactly: you start from the market.

Bayes' rule in odds form
------------------------
Pick a reference outcome r (hold). For any outcome k, the odds of k against r
after seeing evidence E are

    posterior odds = prior odds x likelihood ratio
    p'_k / p'_r    = (p_k / p_r) x  P(E | k) / P(E | r)

Taking logs turns the product into a sum, which is why we work in log-odds:

    log(p'_k / p'_r) = log(p_k / p_r) + s_k,      s_k = log LR_k

and the posterior is recovered by normalising:

    p'_k = p_k exp(s_k) / sum_j p_j exp(s_j)       (with s_r = 0)

Where s_k comes from
--------------------
Each signal i in the rulebook has a number beta_ik per outcome (its log
likelihood ratio of k against hold, per unit of the signal), and each
observation has a value x_i (e.g. +1 for a hawkish leak, or a CPI surprise of
+0.3pp). Its contribution is x_i * beta_ik, and contributions add up:

    s_k = sum over counted signals i of x_i * beta_ik

The key point: beta is a RESIDUAL likelihood ratio. The market has usually
already priced a public signal by the time we snapshot it. If beta were the
raw informativeness of the signal, we would count the same news twice (once in
the market price, once here). beta must measure how far the market under- or
over-reacts, which is what the later estimation slice (estimate.py: logistic
regression with logit(market) as an offset, shrunk towards zero) produces.
Until then every beta in the template is 0, so B = A.

Rules that stop double counting (all set in the YAML)
-----------------------------------------------------
* Only observations public at or before the snapshot time count (no hindsight).
* An observation stops counting expires_after_days after it was published.
* If one signal is observed several times, only the latest counts.
* Signals in the same cluster (e.g. Ueda speech, deputy governor speech and a
  source story all reflect one board view) share ONE vote: only the active
  signal with the largest effect max_k |x_i beta_ik| counts.
* meetings_ahead: a leak about the next meeting says nothing direct about the
  one after; meetings_ahead: 1 applies a signal to the next meeting only.

The cap
-------
After adding up, each s_k is clipped to [-cap, +cap]. A cap of 1.0 means no
outcome's odds against hold can move by more than a factor e = 2.72 from the
market. From a 50/50 market that is at most 73%; from 10%, at most 23%. This
bounds the damage if the rulebook is wrong, which with a handful of contested
BoJ meetings it easily can be.

Known limitation: each meeting is updated on its own, so the path need not be
internally consistent (a higher chance of hiking in January should lower the
chance of hiking again in March). The scenario layer fixes that later.
"""
import csv
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import yaml

SIGNAL_COLUMNS = ["observed_at_utc", "signal_id", "value", "source_url", "note",
                  "graded_by", "method", "logged_at_utc"]
RULEBOOK_STATUSES = ("placeholder", "frozen")


class RulebookError(ValueError):
    pass


# ---------- loading and checking ----------

def load_rulebook(path: Path, outcomes: list[str]) -> dict:
    rb = yaml.safe_load(Path(path).read_text())
    check_rulebook(rb, outcomes)
    return rb


def check_rulebook(rb: dict, outcomes: list[str]) -> None:
    if rb.get("status") not in RULEBOOK_STATUSES:
        raise RulebookError(f"status must be one of {RULEBOOK_STATUSES}")
    up = rb.get("update") or {}
    ref = up.get("reference_outcome")
    if ref not in outcomes:
        raise RulebookError(f"update.reference_outcome {ref!r} is not a forecast outcome {outcomes}")
    cap = up.get("cap_log_odds")
    if not isinstance(cap, (int, float)) or cap < 0:
        raise RulebookError("update.cap_log_odds must be a number >= 0")
    clusters = set(rb.get("clusters") or {})
    for sid, s in (rb.get("signals") or {}).items():
        if s.get("cluster") not in clusters:
            raise RulebookError(f"signal {sid}: cluster {s.get('cluster')!r} is not defined under clusters:")
        bad = set(s.get("log_lr") or {}) - (set(outcomes) - {ref})
        if bad:
            raise RulebookError(f"signal {sid}: log_lr has {sorted(bad)}; allowed: outcomes other than {ref}")
        for k, v in (s.get("log_lr") or {}).items():
            if not isinstance(v, (int, float)):
                raise RulebookError(f"signal {sid}: log_lr.{k} must be a number")
        ma = s.get("meetings_ahead")
        if ma is not None and (not isinstance(ma, int) or ma < 1):
            raise RulebookError(f"signal {sid}: meetings_ahead must be a whole number >= 1, or null for all")
        if not isinstance(s.get("expires_after_days"), (int, float)):
            raise RulebookError(f"signal {sid}: expires_after_days must be a number")


@dataclass(frozen=True)
class Observation:
    observed_at: datetime
    signal_id: str
    value: float
    source_url: str = ""
    note: str = ""


def load_signals(path: Path, rulebook: dict) -> list[Observation]:
    if not Path(path).exists():
        return []
    known = set(rulebook.get("signals") or {})
    out = []
    with Path(path).open() as f:
        for i, r in enumerate(csv.DictReader(f), start=2):
            if r["signal_id"] not in known:
                raise RulebookError(f"signals.csv line {i}: {r['signal_id']!r} is not in the rulebook")
            out.append(Observation(datetime.fromisoformat(r["observed_at_utc"].replace("Z", "+00:00")),
                                   r["signal_id"], float(r["value"]), r.get("source_url", ""), r.get("note", "")))
    return out


# ---------- which observations count ----------

@dataclass
class Counted:
    signal_id: str
    cluster: str
    value: float
    observed_at: datetime
    contribution: dict[str, float]     # outcome -> x * beta


def counted_signals(obs: list[Observation], rulebook: dict, as_of: datetime, meetings_ahead_index: int) -> list[Counted]:
    """The observations that count for one meeting, after every rule in the docstring.
    meetings_ahead_index: 1 for the next meeting still open for forecasts, 2 for the one after, ..."""
    sigs = rulebook.get("signals") or {}
    latest: dict[str, Observation] = {}
    for o in obs:
        s = sigs[o.signal_id]
        if o.observed_at > as_of:
            continue                                  # not yet public: no hindsight
        if as_of - o.observed_at > timedelta(days=s["expires_after_days"]):
            continue                                  # stale
        ma = s.get("meetings_ahead")
        if ma is not None and meetings_ahead_index > ma:
            continue                                  # does not reach this meeting
        if o.signal_id not in latest or o.observed_at >= latest[o.signal_id].observed_at:
            latest[o.signal_id] = o                   # latest observation of a signal wins

    best: dict[str, Counted] = {}
    for sid, o in latest.items():
        s = sigs[sid]
        contrib = {k: o.value * float(b) for k, b in (s.get("log_lr") or {}).items()}
        c = Counted(sid, s["cluster"], o.value, o.observed_at, contrib)
        size = max((abs(v) for v in contrib.values()), default=0.0)
        prev = best.get(s["cluster"])
        if prev is None or size > max((abs(v) for v in prev.contribution.values()), default=0.0):
            best[s["cluster"]] = c                    # one vote per cluster
    return sorted(best.values(), key=lambda c: c.cluster)


# ---------- the update itself ----------

@dataclass
class UpdateResult:
    prior: dict[str, float]
    posterior: dict[str, float]
    shift: dict[str, float]            # s_k after the cap
    shift_uncapped: dict[str, float]
    counted: list[Counted] = field(default_factory=list)


def log_odds_update(prior: dict[str, float], shift: dict[str, float], reference: str, cap: float) -> tuple[dict, dict]:
    """p'_k proportional to p_k * exp(clip(s_k, -cap, cap)), with s_reference = 0."""
    if prior[reference] <= 0:
        raise ValueError("the reference outcome needs a positive prior probability (see prob_floor)")
    capped = {k: 0.0 if k == reference else max(-cap, min(cap, shift.get(k, 0.0))) for k in prior}
    w = {k: p * math.exp(capped[k]) for k, p in prior.items()}
    z = sum(w.values())
    return {k: v / z for k, v in w.items()}, capped


def update_meeting(prior: dict[str, float], counted: list[Counted], rulebook: dict) -> UpdateResult:
    ref = rulebook["update"]["reference_outcome"]
    cap = float(rulebook["update"]["cap_log_odds"])
    raw = {k: 0.0 for k in prior if k != ref}
    for c in counted:
        for k, v in c.contribution.items():
            raw[k] += v
    post, capped = log_odds_update(prior, raw, ref, cap)
    return UpdateResult(prior, post, capped, raw, counted)
