from datetime import date, datetime, timezone

from boj.calendar import load_meetings, meeting_for_kalshi_event, meeting_for_polymarket_event, forecast_cutoff_utc


def test_loads_official_calendar():
    meetings = load_meetings()
    dec = meetings["2026-12"]
    assert dec.start == date(2026, 12, 17)
    assert dec.decision == date(2026, 12, 18)


def test_kalshi_event_matched_by_meeting_start_date():
    m = meeting_for_kalshi_event("KXCBDECISIONJAPAN-26DEC17", load_meetings())
    assert m.id == "2026-12"


def test_kalshi_event_on_no_official_date_is_unmatched():
    # 20 Jan 2027 is not a BoJ meeting day: do not guess a meeting.
    assert meeting_for_kalshi_event("KXCBDECISIONJAPAN-27JAN20", load_meetings()) is None


def test_polymarket_event_matched_by_month_in_title_and_end_date():
    m = meeting_for_polymarket_event("Bank of Japan Decision in December?", "2026-12-18T12:00:00Z", load_meetings())
    assert m.id == "2026-12"


def test_polymarket_old_event_not_matched_to_a_later_meeting():
    # The resolved December 2025 market must not be mapped to December 2026.
    assert meeting_for_polymarket_event("Bank of Japan Decision in December?", "2025-12-19T00:00:00Z", load_meetings()) is None


def test_forecast_cutoff_is_midnight_tokyo_on_decision_day():
    # 00:00 JST on 18 Dec = 15:00 UTC on 17 Dec.
    assert forecast_cutoff_utc(load_meetings()["2026-12"]) == datetime(2026, 12, 17, 15, 0, tzinfo=timezone.utc)
