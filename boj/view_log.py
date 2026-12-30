"""Turns a 'View' GitHub issue into rows of data/views.csv: your scenario weights.

You type moves, not weights: "downturn +10, central -10". The starting point is always
the market's latest weights that were saved before the issue was opened, so with no
moves your view equals the market's. Every move needs a reason and something that
would prove it wrong.

A view is refused if the scenarios file is still a draft: weights on scenarios that
can still change mean nothing later. The issue's creation time, set by GitHub, is the
time of the view. Nothing is overwritten.
"""
import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from boj.config import REPO_ROOT, load_yaml
from boj.forecast_log import _output, _sections, _ts
from boj.futures import read_csv, save_new
from boj.scenario_log import SCENARIOS_FILE

VIEWS_CSV = REPO_ROOT / "data" / "views.csv"
WEIGHTS_CSV = REPO_ROOT / "data" / "scenario_weights.csv"
LABELS = {"Forecaster": "forecaster", "Points to move": "moves", "Reason": "reason", "What would prove me wrong": "wrong_if"}


class ViewRejected(ValueError):
    pass


def _clean(text: str | None) -> str:
    text = " ".join((text or "").split())
    return "" if text == "_No response_" else text


def parse_moves(text: str, scenarios: dict) -> dict[str, float]:
    """'downturn +10' per line -> {'downturn': 10.0}. The scenario's key or its full name both work."""
    names = {k.lower(): k for k in scenarios} | {s["name"].lower(): k for k, s in scenarios.items()}
    out: dict[str, float] = {}
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line == "_No response_":
            continue
        m = re.fullmatch(r"[-*]?\s*([A-Za-z][\w ]*?)\s*[:=]?\s*([+-]?\d+(?:\.\d+)?)\s*(?:points?|pts?|%)?", line)
        if not m:
            raise ViewRejected(f"could not read {line!r}: write one scenario per line, like 'downturn +10'")
        key = names.get(m.group(1).lower())
        if key is None:
            raise ViewRejected(f"{m.group(1)!r} is not a scenario: use one of {sorted(scenarios)}")
        if key in out:
            raise ViewRejected(f"{key} is listed twice")
        out[key] = float(m.group(2))
    if abs(sum(out.values())) > 0.05:
        raise ViewRejected(f"the moves must add up to 0, but they add up to {sum(out.values()):+g}")
    return out


def build_view_rows(issue: dict, cfg: dict, weight_rows: list[dict], now: datetime) -> list[dict]:
    login = issue["user"]["login"]
    if login not in load_yaml("forecasters.yaml")["allowed_github_users"]:
        raise ViewRejected(f"{login} is not on the forecaster list (config/forecasters.yaml)")
    if cfg["status"] != "frozen":
        raise ViewRejected("the scenarios are still a draft. Edit config/scenarios_v1.yaml and freeze it first")
    raw = {LABELS[k]: v for k, v in _sections(issue["body"]).items() if k in LABELS}
    reason, wrong_if = _clean(raw.get("reason")), _clean(raw.get("wrong_if"))
    if not reason:
        raise ViewRejected("a reason is needed (or 'agree with market')")
    if not wrong_if:
        raise ViewRejected("say what would prove you wrong")
    moves = parse_moves(raw.get("moves", ""), cfg["scenarios"])

    created = _ts(datetime.fromisoformat(issue["created_at"].replace("Z", "+00:00")))
    seen = [r for r in weight_rows if r["scenarios_version"] == str(cfg["version"]) and r["computed_at_utc"] <= created]
    if not seen:
        raise ViewRejected("no market weights saved yet for these scenarios: try again after the next daily run")
    day = max(r["settlement_date"] for r in seen)
    market = {r["scenario"]: float(r["weight"]) for r in seen if r["settlement_date"] == day}
    out = []
    for k, w in market.items():
        points = moves.get(k, 0.0)
        mine = w + points / 100
        if mine < -1e-9 or mine > 1 + 1e-9:
            raise ViewRejected(f"{k}: {w * 100:.0f}% {points:+g} points would go {'below 0' if mine < 0 else 'above 100'}%")
        out.append({
            "view_id": f"issue-{issue['number']}", "created_at_utc": created, "logged_at_utc": _ts(now),
            "github_user": login, "forecaster": _clean(raw.get("forecaster")), "scenarios_version": cfg["version"],
            "settlement_date": day, "scenario": k, "market_weight": w, "points": points, "weight": round(max(mine, 0.0), 6),
            "reason": reason, "wrong_if": wrong_if, "issue_url": issue["html_url"]})
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Log a View issue")
    p.add_argument("--event-path", required=True, help="GitHub event JSON (issues.opened)")
    args = p.parse_args(argv)
    issue = json.loads(Path(args.event_path).read_text())["issue"]
    if issue["user"]["login"] not in load_yaml("forecasters.yaml")["allowed_github_users"]:
        _output(status="ignored", message="author is not on the forecaster list")   # no reply to strangers
        return 0
    try:
        rows = build_view_rows(issue, load_yaml(SCENARIOS_FILE), read_csv(WEIGHTS_CSV), datetime.now(timezone.utc))
    except ViewRejected as e:
        _output(status="rejected", message=str(e))
        return 0
    n = save_new(VIEWS_CSV, rows, ["view_id", "scenario"])
    _output(status="logged" if n else "duplicate", message=f"{n} rows written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
