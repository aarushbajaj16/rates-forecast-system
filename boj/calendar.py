"""BoJ meeting calendar, and matching venue markets to official meetings.

The calendar comes from config/boj_meetings.yaml (copied from the BoJ's own
schedule). A market is only linked to a meeting when its date agrees with an
official meeting date; otherwise it is kept but flagged, never guessed.
"""
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from boj.config import load_yaml

TOKYO = ZoneInfo("Asia/Tokyo")
_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}
_MONTH_NAMES = {name.lower(): i for i, name in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August",
     "September", "October", "November", "December"], start=1)}


@dataclass(frozen=True)
class Meeting:
    id: str
    start: date
    decision: date
    effective: date | None = None      # first day a new rate applies; filled in from 2027 on


def load_meetings() -> dict[str, Meeting]:
    cfg = load_yaml("boj_meetings.yaml")
    return {m["id"]: Meeting(m["id"], m["start"], m["decision"], m.get("effective")) for m in cfg["meetings"]}


def meeting_for_kalshi_event(event_ticker: str, meetings: dict[str, Meeting]) -> Meeting | None:
    """Kalshi event tickers end in a date code like 26DEC17 (yy, month, day).
    Kalshi uses the meeting's first day; we also accept the decision day."""
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})$", event_ticker)
    if not m or m.group(2) not in _MONTHS:
        return None
    d = date(2000 + int(m.group(1)), _MONTHS[m.group(2)], int(m.group(3)))
    for meeting in meetings.values():
        if d in (meeting.start, meeting.decision):
            return meeting
    return None


def meeting_for_polymarket_event(title: str, end_date: str, meetings: dict[str, Meeting]) -> Meeting | None:
    """Polymarket titles name only the month ("... in December?"). Match the
    meeting in that month whose decision falls on or before the market's end
    date and no more than 31 days before it."""
    month = next((n for name, n in _MONTH_NAMES.items() if re.search(rf"\b{name}\b", title.lower())), None)
    if month is None or not end_date:
        return None
    end = datetime.fromisoformat(end_date.replace("Z", "+00:00")).date()
    for meeting in meetings.values():
        if meeting.decision.month == month and meeting.decision <= end <= meeting.decision + timedelta(days=31):
            return meeting
    return None


def forecast_cutoff_utc(meeting: Meeting) -> datetime:
    """Last moment a forecast counts: 00:00 Tokyo time on decision day.
    The statement comes out around midday JST, so this keeps every logged
    forecast clearly before the decision."""
    return datetime.combine(meeting.decision, time(0, 0), tzinfo=TOKYO).astimezone(timezone.utc)
