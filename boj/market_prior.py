"""Market prior: turn one snapshot file into a probability distribution per meeting.

This is version A of the forecast ("market only") and the starting point of
version B. Every choice below is a method choice, set in the rulebook YAML
(`market_prior:` block), not a probability. The steps, for each meeting:

1. Price of each outcome on each venue
   mid = (yes_bid + yes_ask) / 2 when both quotes exist, otherwise last_price,
   otherwise Polymarket's quoted_price. The mid is used because the last trade
   can be hours old in a thin market.

2. Collapse to the forecast outcomes
   The forecast outcomes are config/outcomes.yaml `forecast_outcomes`
   (cut_any, hold, hike25, hike_gt25). Kalshi's cut25 and cut_gt25 are added
   together into cut_any.

3. Sanity check, then renormalise
   The YES prices of mutually exclusive outcomes should add up to about 1.
   If a venue's prices for a meeting add up to something outside
   1 +/- sum_tolerance, that venue is skipped for that meeting (a missing or
   stale leg). A venue with a label we do not recognise is skipped too, because a
   small missing leg can slip past the sum check. Otherwise each price is divided by the total, so the numbers
   add to exactly 1. This spreads the venue's margin (the "overround")
   proportionally over the outcomes: a simple, standard choice, not the only one.

4. Combine venues
   combine = mean: the average of the renormalised venue distributions.
   combine = first: the first venue in `venues` that passed step 3.

5. Floor
   Each probability is raised to at least prob_floor and the vector is
   renormalised (so a floored outcome ends up just under prob_floor). Without this, an outcome priced at exactly 0 could never be
   moved by any signal (0 times anything is 0), and log scores would be -inf.

Caveats to state whenever this is used: prediction-market prices are
risk-neutral and thinly traded; this is a benchmark, not "the truth".
"""
import csv
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from boj.config import load_yaml
from boj.snapshot import _outcome

CUT_CODES = {"cut25", "cut_gt25", "cut_any"}


@dataclass
class MeetingPrior:
    meeting_id: str
    meeting_decision_date: str
    probs: dict[str, float]                    # forecast outcome -> probability, sums to 1
    venues_used: list[str]
    skipped: dict[str, str] = field(default_factory=dict)   # venue -> reason


def _f(x) -> float | None:
    try:
        return None if x in ("", None) else float(x)
    except ValueError:
        return None


def row_price(r: dict) -> float | None:
    bid, ask = _f(r.get("yes_bid")), _f(r.get("yes_ask"))
    if bid is not None and ask is not None:
        return (bid + ask) / 2
    for k in ("last_price", "quoted_price"):
        if _f(r.get(k)) is not None:
            return _f(r.get(k))
    return None


def _collapse(outcome: str) -> str:
    return "cut_any" if outcome in CUT_CODES else outcome


def read_snapshot(path: Path) -> list[dict]:
    """The rows of one snapshot. The file itself is never edited; a label that was unknown when
    it was written is looked up again here, so a mapping added later applies to old files too."""
    with Path(path).open() as f:
        rows = list(csv.DictReader(f))
    for r in rows:
        if r["outcome"] == "unmapped":
            r["outcome"] = _outcome(r["venue"], r.get("outcome_label_raw", ""))
    return rows


def unknown_labels(rows: list[dict]) -> list[str]:
    """Venue labels we cannot place, on real meetings: 'kalshi 2027-01: Hike 1-25bps'."""
    return [f"{r['venue']} {r['meeting_id']}: {r.get('outcome_label_raw', '')}" for r in rows
            if r["outcome"] == "unmapped" and r.get("meeting_id")]


def snapshot_time(rows: list[dict]) -> datetime:
    return datetime.fromisoformat(rows[0]["fetched_at_utc"].replace("Z", "+00:00"))


def venue_distribution(rows: list[dict], outcomes: list[str], tol: float) -> tuple[dict | None, str]:
    """Renormalised distribution for one venue and one meeting, or (None, reason)."""
    unknown = [r.get("outcome_label_raw", "") for r in rows if r["outcome"] == "unmapped"]
    if unknown:
        return None, f"unknown outcome label(s) {unknown}: add them to config/outcomes.yaml"
    raw = {o: 0.0 for o in outcomes}
    for r in rows:
        code = _collapse(r["outcome"])
        if code not in raw:
            continue
        p = row_price(r)
        if p is not None:
            raw[code] += p
    total = sum(raw.values())
    if not (1 - tol <= total <= 1 + tol):
        return None, f"prices sum to {total:.3f}, outside 1 +/- {tol}"
    return {o: v / total for o, v in raw.items()}, ""


def apply_floor(probs: dict[str, float], floor: float) -> dict[str, float]:
    lifted = {o: max(p, floor) for o, p in probs.items()}
    s = sum(lifted.values())
    return {o: p / s for o, p in lifted.items()}


def market_prior(rows: list[dict], settings: dict, outcomes: list[str] | None = None) -> dict[str, MeetingPrior]:
    """meeting_id -> MeetingPrior, from the rows of one snapshot file."""
    outcomes = outcomes or load_yaml("outcomes.yaml")["forecast_outcomes"]
    venues, combine = settings["venues"], settings["combine"]
    tol, floor = float(settings["sum_tolerance"]), float(settings["prob_floor"])
    if combine not in ("mean", "first"):
        raise ValueError(f"market_prior.combine must be 'mean' or 'first', got {combine!r}")

    by_meeting: dict[str, list[dict]] = {}
    for r in rows:
        if r.get("calendar_match") in ("True", True) and r.get("meeting_id"):
            by_meeting.setdefault(r["meeting_id"], []).append(r)

    out = {}
    for mid, mrows in sorted(by_meeting.items()):
        dists, used, skipped = [], [], {}
        for v in venues:
            vrows = [r for r in mrows if r["venue"] == v]
            if not vrows:
                continue
            d, why = venue_distribution(vrows, outcomes, tol)
            if d is None:
                skipped[v] = why
                continue
            dists.append(d)
            used.append(v)
            if combine == "first":
                break
        if not dists:
            continue
        avg = {o: sum(d[o] for d in dists) / len(dists) for o in outcomes}
        out[mid] = MeetingPrior(mid, mrows[0]["meeting_decision_date"], apply_floor(avg, floor), used, skipped)
    return out
