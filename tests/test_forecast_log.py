import csv
from datetime import datetime, timezone

import pytest

from boj.forecast_log import parse_issue_body, build_forecast_rows, append_rows, ForecastRejected, FORECAST_COLUMNS

BODY = """### Meeting

2026-12 (decision 18 Dec 2026)

### Forecaster

Aarush

### P(cut, any size) %

0

### P(hold) %

3

### P(hike 25bp) %

95

### P(hike more than 25bp) %

2

### One-line reason

Leaks in Nikkei and Jiji point to a hike; wage data firm.

### Independence

- [X] I wrote these numbers before seeing anyone else's forecast for this meeting
"""


def issue(body=BODY, user="aarushbajaj16", created="2026-12-14T09:30:00Z", number=7):
    return {"number": number, "body": body, "created_at": created,
            "html_url": f"https://github.com/x/y/issues/{number}", "user": {"login": user}}


def test_parse_issue_form_body():
    f = parse_issue_body(BODY)
    assert f["meeting_id"] == "2026-12"
    assert f["probs_pct"] == {"cut_any": 0.0, "hold": 3.0, "hike25": 95.0, "hike_gt25": 2.0}
    assert f["forecaster"] == "Aarush" and f["independent"] is True


def test_long_format_one_row_per_outcome_with_server_timestamp_and_version_c():
    rows = build_forecast_rows(issue(), snapshot_file="data/snapshots/2026/x.csv",
                               logged_at=datetime(2026, 12, 14, 9, 31, tzinfo=timezone.utc))
    assert len(rows) == 4
    assert {r["outcome"] for r in rows} == {"cut_any", "hold", "hike25", "hike_gt25"}
    assert all(r["created_at_utc"] == "2026-12-14T09:30:00Z" for r in rows)
    assert all(r["version"] == "C" for r in rows)
    assert all(r["forecast_id"] == "issue-7" and r["meeting_id"] == "2026-12" for r in rows)
    assert sum(r["prob"] for r in rows) == pytest.approx(1.0)
    assert list(rows[0].keys()) == FORECAST_COLUMNS


def test_version_cannot_be_typed_in():
    body = BODY + "\n### Version\n\nB\n"
    rows = build_forecast_rows(issue(body), snapshot_file="", logged_at=datetime.now(timezone.utc))
    assert all(r["version"] == "C" for r in rows)


def test_rejects_probabilities_not_summing_to_100():
    with pytest.raises(ForecastRejected, match="sum"):
        build_forecast_rows(issue(BODY.replace("\n95\n", "\n90\n")), snapshot_file="", logged_at=datetime.now(timezone.utc))


def test_rejects_probability_outside_0_100():
    bad = BODY.replace("### P(hold) %\n\n3", "### P(hold) %\n\n-3").replace("\n95\n", "\n101\n")
    with pytest.raises(ForecastRejected, match="between 0 and 100"):
        build_forecast_rows(issue(bad), snapshot_file="", logged_at=datetime.now(timezone.utc))


def test_rejects_non_numeric_probability():
    with pytest.raises(ForecastRejected, match="number"):
        build_forecast_rows(issue(BODY.replace("\n95\n", "\nninety\n")), snapshot_file="", logged_at=datetime.now(timezone.utc))


def test_rejects_forecast_made_after_cutoff():
    # 17 Dec 15:00 UTC is 00:00 JST on decision day.
    with pytest.raises(ForecastRejected, match="cutoff"):
        build_forecast_rows(issue(created="2026-12-17T15:00:00Z"), snapshot_file="", logged_at=datetime.now(timezone.utc))


def test_rejects_user_not_on_allow_list():
    with pytest.raises(ForecastRejected, match="not on the forecaster list"):
        build_forecast_rows(issue(user="random-stranger"), snapshot_file="", logged_at=datetime.now(timezone.utc))


def test_append_is_idempotent_per_issue(tmp_path):
    path = tmp_path / "forecasts.csv"
    rows = build_forecast_rows(issue(), snapshot_file="s.csv", logged_at=datetime(2026, 12, 14, 9, 31, tzinfo=timezone.utc))
    assert append_rows(path, rows) == 4
    assert append_rows(path, rows) == 0
    with path.open() as f:
        assert len(list(csv.DictReader(f))) == 4


def _event(tmp_path, **kw):
    import json
    p = tmp_path / "event.json"
    p.write_text(json.dumps({"issue": issue(**kw)}))
    return str(p)


def test_cli_ignores_strangers_and_writes_nothing(tmp_path, capsys):
    from boj.forecast_log import main
    out = tmp_path / "f.csv"
    assert main(["--event-path", _event(tmp_path, user="random-stranger"), "--csv", str(out)]) == 0
    assert "status=ignored" in capsys.readouterr().out and not out.exists()


def test_cli_logs_valid_forecast(tmp_path, capsys):
    from boj.forecast_log import main
    out = tmp_path / "f.csv"
    assert main(["--event-path", _event(tmp_path), "--csv", str(out), "--snapshot-file", "s.csv"]) == 0
    assert "status=logged" in capsys.readouterr().out
    assert len(list(csv.DictReader(out.open()))) == 4
