"""Daily TONA futures settlement prices (JPX) and TONA fixings (BoJ).

    python -m boj.futures            # fetch, save anything new, print the market path
    python -m boj.futures --no-save  # the same without writing (CI)

Runs in GitHub Actions; Claude's workspace cannot reach jpx.co.jp.

Being a polite, non-commercial user of JPX's site: one page and at most one file
a day, and only the TONA rows are kept. JPX's terms forbid commercial reuse and
heavy automated downloads. TONA: source, the Bank of Japan.

Settlement prices are set once a day, so a late run gets the same numbers.
Files saved, all append-only:
  data/futures/tona_settlements.csv   settlement_date, contract_month, settlement_price, fetched_at_utc
  data/futures/tona_fixings.csv       date, tona, fetched_at_utc
  data/paths.csv                      one row per meeting per settlement date (docs/data_schema.md)
"""
import argparse
import csv
import io
import re
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import openpyxl
import requests

from boj.calendar import Meeting, load_meetings
from boj.config import REPO_ROOT, load_yaml
from boj.curve import ImpliedPath, check_decisions_entered, contract_period, expected_move_bp, implied_path
from boj.market_prior import market_prior, read_snapshot

JPX = "https://www.jpx.co.jp"
JPX_PAGE = f"{JPX}/english/markets/derivatives/settlement-price/index.html"
BOJ = "https://www.boj.or.jp"
BOJ_PAGE = f"{BOJ}/en/statistics/market/short/mutan/index.htm"
BOJ_YEAR_PAGE = BOJ + "/en/statistics/market/short/mutan/d_release/md/{year}/index.htm"
USER_AGENT = "rates-forecast-system snapshot (github actions)"
DATA = REPO_ROOT / "data"


# ---------- parsing ----------

def find_jpx_file(html: str) -> tuple[str, date]:
    m = re.search(r'href="([^"]*rb_e(\d{8})\.csv)"', html)
    if not m:
        raise ValueError("no rb_e<date>.csv link on the JPX settlement page")
    return _absolute(m.group(1), JPX), datetime.strptime(m.group(2), "%Y%m%d").date()


def find_boj_tona_files(html: str) -> dict[date, str]:
    """Final results only (md files); same-day provisional files (mp) are ignored."""
    return {datetime.strptime(d, "%Y%m%d").date(): _absolute(u, BOJ)
            for u, d in re.findall(r'href="([^"]*/md(\d{8})\.xlsx)"', html)}


def _absolute(url: str, host: str) -> str:
    return host + url if url.startswith("/") else url


def parse_jpx_settlements(content: bytes) -> dict[str, float]:
    """contract month -> settlement price. The file's header line has Shift-JIS symbols; the rows we need are ASCII."""
    out = {}
    header = None
    for row in csv.reader(io.StringIO(content.decode("latin-1"))):
        if row and row[0] == "Issue Code":
            header = {name.strip(): i for i, name in enumerate(row)}
        elif header and len(row) > header["Underlying Name"] and row[header["Underlying Name"]].strip() == "3-Month TONA" \
                and row[header["Issue Name"]].startswith("FUT_"):
            out[row[header["Contract Month"]]] = float(row[header["Settlement Price"]])
    if not out:
        raise ValueError("no 3-Month TONA rows in the JPX file: has its layout changed?")
    return out


def parse_tona_xlsx(content: bytes, day: date) -> float:
    ws = openpyxl.load_workbook(io.BytesIO(content), data_only=True).active
    cells = [c for row in ws.iter_rows() for c in row if c.value is not None]
    title = next((str(c.value) for c in cells if "Call Rate for" in str(c.value)), "")
    if f"{day:%B} {day.day} " not in title:
        raise ValueError(f"expected the TONA file for {day}, but its title is {title!r}")
    label = next(c for c in cells if "Average" in str(c.value))
    return float(ws.cell(label.row, label.column + 1).value)


# ---------- saving ----------

def save_new(path: Path, rows: list[dict], key: list[str]) -> int:
    """Append rows whose key is not in the file yet. Returns how many."""
    seen = {tuple(r[k] for k in key) for r in read_csv(path)}
    rows = [r for r in rows if tuple(str(r[k]) for k in key) not in seen]
    if rows:
        new = not path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            if new:
                w.writeheader()
            w.writerows(rows)
    return len(rows)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open() as f:
        return list(csv.DictReader(f))


# ---------- fetching ----------

def _get(url: str) -> requests.Response:
    r = requests.get(url, timeout=60, headers={"User-Agent": USER_AGENT})
    r.raise_for_status()
    return r


def fetch_settlements(have: set[str], now: str) -> list[dict]:
    url, day = find_jpx_file(_get(JPX_PAGE).text)
    if day.isoformat() in have:
        return []
    return [{"settlement_date": day.isoformat(), "contract_month": c, "settlement_price": p, "fetched_at_utc": now}
            for c, p in parse_jpx_settlements(_get(url).content).items()]


def fetch_fixings(have: set[str], since: date, now: str) -> list[dict]:
    """Every final TONA fixing from `since` that is not saved yet. On the first run this fills in
    the days the current contract has already used up; after that it is one file a day."""
    files = find_boj_tona_files(_get(BOJ_PAGE).text)
    # The main page lists about a week. Older days are needed on the first run, or after a long gap.
    oldest = min(files).isoformat()
    never_filled = not have or min(have) > (since + timedelta(days=7)).isoformat()
    if since.isoformat() < oldest and (never_filled or max(have) < oldest):
        for year in range(since.year, max(files).year + 1):
            files.update(find_boj_tona_files(_get(BOJ_YEAR_PAGE.format(year=year)).text))
    return [{"date": d.isoformat(), "tona": parse_tona_xlsx(_get(u).content, d), "fetched_at_utc": now}
            for d, u in sorted(files.items()) if d >= since and d.isoformat() not in have]


# ---------- the daily path ----------

def latest_snapshot(root: Path = DATA / "snapshots") -> Path | None:
    files = sorted(root.glob("*/*.csv"))
    return files[-1] if files else None


@dataclass
class MarketInputs:
    """Everything known on one settlement date, ready for curve.py and scenarios.py."""
    as_of: date
    prices: dict[str, float]            # contract month -> settlement price
    fixings: dict[date, float]
    meetings: list[Meeting]             # still to come, in order
    rates: list[dict]                   # policy rate history
    cfg: dict                           # config/path_v1.yaml
    pm_bp: dict[str, float]             # meeting -> expected move from prediction markets


def market_inputs(settlements: list[dict], fixing_rows: list[dict], snapshot: Path | None) -> MarketInputs:
    day = max(r["settlement_date"] for r in settlements)
    prices = {r["contract_month"]: float(r["settlement_price"]) for r in settlements if r["settlement_date"] == day}
    as_of = date.fromisoformat(day)
    fixings = {date.fromisoformat(r["date"]): float(r["tona"]) for r in fixing_rows if r["date"] <= day}
    policy = load_yaml("boj_policy_rates.yaml")
    check_decisions_entered(list(load_meetings().values()), policy["checked_through_meeting"], as_of)
    meetings = sorted((m for m in load_meetings().values() if m.effective and m.decision > as_of), key=lambda m: m.decision)
    cfg, rates = load_yaml("path_v1.yaml"), policy["rates"]
    pm = {}
    if snapshot:
        priors = market_prior(read_snapshot(snapshot), load_yaml("rulebook_v1.yaml")["market_prior"])
        pm = {i: expected_move_bp(p.probs, cfg["outcome_bp"]) for i, p in priors.items()}
    return MarketInputs(as_of, prices, fixings, meetings, rates, cfg, pm)


def build_path(settlements: list[dict], fixing_rows: list[dict], snapshot: Path | None) -> tuple[date, ImpliedPath, ImpliedPath]:
    """(settlement date, path split with prediction markets, path split by smoothness alone)."""
    i = market_inputs(settlements, fixing_rows, snapshot)
    return (i.as_of, implied_path(i.prices, i.meetings, i.fixings, i.rates, i.cfg, i.pm_bp),
            implied_path(i.prices, i.meetings, i.fixings, i.rates, i.cfg, {}))


def path_rows(as_of: date, main: ImpliedPath, smooth: ImpliedPath, snapshot: str, now: str) -> list[dict]:
    return [{"settlement_date": as_of.isoformat(), "computed_at_utc": now, "path_version": load_yaml("path_v1.yaml")["version"],
             "meeting_id": m.id, "effective": m.effective.isoformat(), "rate_before": main.start_rate,
             "implied_rate": round(main.rates[i], 5), "change_bp": round(main.changes_bp[i], 3),
             "change_bp_futures_only": round(smooth.changes_bp[i], 3), "tona_spread_bp": round(main.spread * 100, 3),
             "max_price_error_bp": round(max(map(abs, main.price_error_bp.values())), 3), "market_snapshot_file": snapshot}
            for i, m in enumerate(main.meetings)]


def print_path(rows: list[dict]) -> None:
    r0 = rows[0]
    print(f"Market path, settlement prices of {r0['settlement_date']}. Policy rate now {r0['rate_before']:.2f}%, "
          f"TONA {r0['tona_spread_bp']:+.1f}bp from it. Futures matched to within {r0['max_price_error_bp']}bp.")
    print(f"{'meeting':8} {'rate after %':>12} {'move bp':>8} {'move bp, futures only':>22}")
    for r in rows:
        print(f"{r['meeting_id']:8} {r['implied_rate']:12.3f} {r['change_bp']:8.1f} {r['change_bp_futures_only']:22.1f}")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Save TONA futures and fixings, then compute the market path")
    p.add_argument("--no-save", action="store_true", help="write nothing (CI dry run)")
    p.add_argument("--offline", action="store_true", help="use saved data only")
    args = p.parse_args(argv)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    s_file, f_file = DATA / "futures" / "tona_settlements.csv", DATA / "futures" / "tona_fixings.csv"
    settlements, fixings = read_csv(s_file), read_csv(f_file)
    if not args.offline:
        new_s = fetch_settlements({r["settlement_date"] for r in settlements}, now)
        settlements += new_s
        day = max(r["settlement_date"] for r in settlements)
        front = min(r["contract_month"] for r in settlements if r["settlement_date"] == day)
        since = contract_period(front)[0] - timedelta(days=5)      # a few days early, in case it starts after a holiday
        new_f = fetch_fixings({r["date"] for r in fixings}, since, now)
        fixings += new_f
        if not args.no_save:
            save_new(s_file, new_s, ["settlement_date", "contract_month"])
            save_new(f_file, new_f, ["date"])
        print(f"{len(new_s)} new settlement prices, {len(new_f)} new TONA fixings", file=sys.stderr)
    snap = latest_snapshot()
    as_of, main_path, smooth = build_path(settlements, fixings, snap)
    rows = path_rows(as_of, main_path, smooth, snap.relative_to(REPO_ROOT).as_posix() if snap else "", now)
    print_path(rows)
    if not args.no_save:
        print(f"{save_new(DATA / 'paths.csv', rows, ['settlement_date', 'path_version', 'meeting_id'])} path rows saved", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
