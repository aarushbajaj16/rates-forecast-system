import csv
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from boj.calendar import load_meetings
from boj.snapshot import parse_kalshi, parse_polymarket_event, take_snapshot, SNAPSHOT_COLUMNS

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 14, 7, 0, 5, tzinfo=timezone.utc)


def _rows_by_market(rows):
    return {r["venue_market_id"]: r for r in rows}


def test_kalshi_prices_converted_from_cents_to_dollars():
    rows = _rows_by_market(parse_kalshi(json.loads((FIX / "kalshi_markets.json").read_text())["markets"], load_meetings()))
    r = rows["KXCBDECISIONJAPAN-26DEC17-H25"]
    assert (r["yes_bid"], r["yes_ask"], r["last_price"]) == (0.97, 0.99, 0.98)
    assert r["meeting_id"] == "2026-12" and r["outcome"] == "hike25" and r["calendar_match"] is True


def test_kalshi_dollar_string_fields_are_used_when_cents_missing():
    rows = _rows_by_market(parse_kalshi(json.loads((FIX / "kalshi_markets.json").read_text())["markets"], load_meetings()))
    r = rows["KXCBDECISIONJAPAN-26DEC17-H0"]
    assert (r["yes_bid"], r["yes_ask"], r["last_price"]) == (0.01, 0.02, 0.015)
    assert r["outcome"] == "hold"


def test_kalshi_unknown_date_and_label_are_kept_and_flagged_not_dropped():
    rows = _rows_by_market(parse_kalshi(json.loads((FIX / "kalshi_markets.json").read_text())["markets"], load_meetings()))
    r = rows["KXCBDECISIONJAPAN-27JAN20-X"]
    assert r["meeting_id"] == "" and r["calendar_match"] is False
    assert r["outcome"] == "unmapped" and r["outcome_label_raw"] == "Something new"


def test_polymarket_yes_side_prices_and_mapping():
    event = json.loads((FIX / "polymarket_event.json").read_text())
    rows = _rows_by_market(parse_polymarket_event(event, load_meetings()))
    r = rows["m1"]
    assert r["meeting_id"] == "2026-12" and r["outcome"] == "hike25"
    assert (r["yes_bid"], r["yes_ask"], r["last_price"], r["quoted_price"]) == (0.98, 0.99, 0.985, 0.985)
    assert r["volume"] == 250000.5
    assert rows["m2"]["volume"] == 12000.0 and rows["m2"]["outcome"] == "hold"
    assert rows["m3"]["outcome"] == "unmapped"


def test_prices_are_not_rescaled_to_sum_to_one():
    # The snapshot stores raw prices. Turning them into probabilities is a later,
    # documented step, never something the fetcher does quietly.
    event = json.loads((FIX / "polymarket_event.json").read_text())
    total = sum(r["quoted_price"] for r in parse_polymarket_event(event, load_meetings()))
    assert total == pytest.approx(1.0, abs=0.01) and total != 1.0


def test_take_snapshot_writes_one_file_and_records_a_failing_venue(tmp_path):
    kalshi = json.loads((FIX / "kalshi_markets.json").read_text())["markets"]

    def ok_kalshi(meetings):
        return parse_kalshi(kalshi, meetings)

    def broken_polymarket(meetings):
        raise ConnectionError("boom")

    result = take_snapshot(tmp_path, trigger="scheduled", now=NOW,
                           fetchers={"kalshi": ok_kalshi, "polymarket": broken_polymarket})
    assert result.path == tmp_path / "2026" / "2026-12-14T070005Z_scheduled.csv"
    with result.path.open() as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0].keys()) == SNAPSHOT_COLUMNS
    assert {r["venue"] for r in rows} == {"kalshi"}
    assert all(r["fetched_at_utc"] == "2026-12-14T07:00:05Z" for r in rows)
    assert result.errors == {"polymarket": "ConnectionError: boom"}
    log = list(csv.DictReader((tmp_path / "fetch_log.csv").open()))
    assert {(l["venue"], l["status"]) for l in log} == {("kalshi", "ok"), ("polymarket", "error")}


def test_cli_with_output_dir_outside_repo_reports_absolute_path(tmp_path, monkeypatch, capsys):
    # Regression: the CI dry run writes to /tmp and crashed computing a repo-relative path.
    import boj.snapshot as snap
    monkeypatch.setattr(snap, "DEFAULT_FETCHERS", {"kalshi": lambda m: parse_kalshi(
        json.loads((FIX / "kalshi_markets.json").read_text())["markets"], m)})
    assert snap.main(["--trigger", "ci-dry-run", "--out-dir", str(tmp_path)]) == 0
    line = next(l for l in capsys.readouterr().out.splitlines() if l.startswith("snapshot_file="))
    assert line.startswith(f"snapshot_file={tmp_path}")


def test_polymarket_separate_cut_brackets_are_mapped():
    # Seen live on 14 Dec 2026: Polymarket now splits cuts into two brackets.
    from boj.snapshot import _outcome
    assert _outcome("polymarket", "25 bps decrease") == "cut25"
    assert _outcome("polymarket", "50+ bps decrease") == "cut_gt25"
    assert _outcome("polymarket", "No Change") == "hold"


def test_kalshi_range_labels_are_mapped():
    # Seen live from 16 Dec 2026: Kalshi renamed its 25bp brackets to ranges.
    from boj.snapshot import _outcome
    assert _outcome("kalshi", "Hike 1-25bps") == "hike25"
    assert _outcome("kalshi", "Cut 1-25bps") == "cut25"
