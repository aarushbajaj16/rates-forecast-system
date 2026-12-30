import copy
import csv
from datetime import date

import pytest

import boj.scenario_log as sl
from boj.config import load_yaml

PRICES = {"202612": 98.5225, "202703": 98.315, "202706": 98.145, "202709": 98.075, "202712": 98.0325}


@pytest.fixture
def data(tmp_path, monkeypatch):
    (tmp_path / "futures").mkdir()
    s = "settlement_date,contract_month,settlement_price\n" + "".join(f"2026-12-29,{c},{p}\n" for c, p in PRICES.items())
    f = "date,tona\n" + "".join(f"2026-12-{d},{t}\n" for d, t in
        [(16, 1.227), (17, 1.227), (18, 1.227), (21, 1.477), (22, 1.477), (23, 1.477), (24, 1.478), (25, 1.477), (28, 1.477)])
    (tmp_path / "futures" / "tona_settlements.csv").write_text(s)
    (tmp_path / "futures" / "tona_fixings.csv").write_text(f)
    monkeypatch.setattr(sl, "DATA", tmp_path)
    return tmp_path


def _frozen(on=date(2026, 12, 29)):
    cfg = copy.deepcopy(load_yaml("scenarios_v1.yaml"))
    cfg.update(status="frozen", frozen_on=on)
    return cfg


def test_draft_weights_are_shown_but_never_saved(data, capsys):
    assert sl.run(load_yaml("scenarios_v1.yaml")) == 0
    out = capsys.readouterr().out
    assert "DRAFT" in out and "Late and done" in out
    assert not (data / "scenario_weights.csv").exists()


def test_frozen_weights_are_saved_once_per_settlement_date(data):
    sl.run(_frozen())
    sl.run(_frozen())
    rows = list(csv.DictReader((data / "scenario_weights.csv").open()))
    assert [r["scenario"] for r in rows] == ["central", "fast", "late", "downturn"]
    assert sum(float(r["weight"]) for r in rows) == pytest.approx(1, abs=1e-5)
    assert {r["settlement_date"] for r in rows} == {"2026-12-29"}


def test_prices_from_before_the_freeze_are_not_saved(data):
    # Freezing on 3 Jan must not create a "forecast" for 29 Dec.
    sl.run(_frozen(on=date(2027, 1, 3)))
    assert not (data / "scenario_weights.csv").exists()
