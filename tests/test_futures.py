import csv
import io
from datetime import date

import openpyxl
import pytest

from boj.futures import (find_boj_tona_files, find_jpx_file, parse_jpx_settlements, parse_tona_xlsx, save_new)

JPX = ('"\x81\xa6 Sorted by Index Futures",,,,,,,,,,,\r\n'
       'Issue Code,Issue Name,Put\x81^Call,Contract Month,Strike Price,Settlement Price,Theoretical Price,'
       'Underlying Price,Volatility ,Interest Rate,Days until Maturity,Underlying Name\r\n'
       '161030018,FUT_225_270311,,202703,,50010,,,,,71,Nikkei 225\r\n'
       '161120091,FUT_TOA3M_270316,,202612,,98.5225,,,,,78,3-Month TONA\r\n'
       '162030091,FUT_TOA3M_270615,,202703,,98.315,,,,,169,3-Month TONA\r\n').encode("latin-1")


def _xlsx(title, avg):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A6"], ws["B10"], ws["C10"] = title, "平均\nAverage", avg
    b = io.BytesIO()
    wb.save(b)
    return b.getvalue()


def test_only_tona_rows_are_kept_from_the_jpx_file():
    assert parse_jpx_settlements(JPX) == {"202612": 98.5225, "202703": 98.315}


def test_a_jpx_file_without_tona_is_an_error_not_an_empty_day():
    with pytest.raises(ValueError, match="TONA"):
        parse_jpx_settlements(JPX.replace(b"TONA", b"OTHER").replace(b"TOA3M", b"X"))


def test_file_links_are_read_from_the_pages():
    url, day = find_jpx_file('<a href="/english/markets/derivatives/settlement-price/x-att/rb_e20261229.csv">')
    assert url == "https://www.jpx.co.jp/english/markets/derivatives/settlement-price/x-att/rb_e20261229.csv"
    assert day == date(2026, 12, 29)
    files = find_boj_tona_files('<a href="/en/a/mp/mp20261230.xlsx"><a href="/en/a/md/2026/md20261229.xlsx">')
    assert files == {date(2026, 12, 29): "https://www.boj.or.jp/en/a/md/2026/md20261229.xlsx"}   # final results only


def test_tona_average_is_read_and_date_checked():
    b = _xlsx("Uncollateralized Overnight Call Rate for December 28 (Mon) (Final results)", 1.477)
    assert parse_tona_xlsx(b, date(2026, 12, 28)) == 1.477
    with pytest.raises(ValueError, match="December 28"):
        parse_tona_xlsx(b, date(2026, 12, 25))


def test_saving_is_append_only_and_skips_dates_already_saved(tmp_path):
    f = tmp_path / "t.csv"
    row = {"date": "2026-12-28", "tona": 1.477}
    assert save_new(f, [row], ["date"]) == 1
    assert save_new(f, [dict(row, tona=9), {"date": "2026-12-29", "tona": 1.478}], ["date"]) == 1
    assert [r["tona"] for r in csv.DictReader(f.open())] == ["1.477", "1.478"]


def test_year_list_is_fetched_only_when_days_are_missing(monkeypatch):
    import boj.futures as fut
    asked = []

    class R:
        content = b""

        def __init__(self, text):
            self.text = text

    def fake_get(url):
        asked.append(url)
        links = ["20261228", "20261229"] if "index" in url and "2026/" not in url else ["20261216", "20261217", "20261228"]
        return R("".join(f'<a href="/md/{d[:4]}/md{d}.xlsx">' for d in links))

    monkeypatch.setattr(fut, "_get", fake_get)
    monkeypatch.setattr(fut, "parse_tona_xlsx", lambda b, d: 1.4)
    first = fut.fetch_fixings(set(), date(2026, 12, 11), "now")
    assert [r["date"] for r in first] == ["2026-12-16", "2026-12-17", "2026-12-28", "2026-12-29"]
    asked.clear()
    have = {"2026-12-14", "2026-12-16", "2026-12-17", "2026-12-28"}
    assert [r["date"] for r in fut.fetch_fixings(have, date(2026, 12, 11), "now")] == ["2026-12-29"]
    assert len(asked) == 2                      # the main page and one file: nothing else


def test_path_from_saved_rows_end_to_end():
    """The real 29 Dec 2026 settlement prices: about two hikes by the end of 2027."""
    from boj.futures import build_path, path_rows
    prices = {"202612": 98.5225, "202703": 98.315, "202706": 98.145, "202709": 98.075, "202712": 98.0325, "202803": 98.02}
    s = [{"settlement_date": "2026-12-29", "contract_month": c, "settlement_price": str(p)} for c, p in prices.items()]
    f = [{"date": f"2026-12-{d}", "tona": t} for d, t in
         [(16, 1.227), (17, 1.227), (18, 1.227), (21, 1.477), (22, 1.477), (23, 1.477), (24, 1.478), (25, 1.477), (28, 1.477)]]
    rows = path_rows(*build_path(s, f, None), "", "now")
    assert [r["meeting_id"] for r in rows][0] == "2027-01" and len(rows) == 8
    assert rows[-1]["implied_rate"] == pytest.approx(1.99, abs=0.01)
    assert rows[0]["max_price_error_bp"] < 0.5
