from __future__ import annotations

from datetime import date

import pytest

from codex_usage.fto import FtoRange, build_calendar, parse_fto_range


def test_parse_fto_range_valid() -> None:
    r = parse_fto_range("2026-08-08:2026-08-15")
    assert r.start == date(2026, 8, 8)
    assert r.end == date(2026, 8, 15)


def test_parse_fto_range_missing_colon_raises() -> None:
    with pytest.raises(ValueError, match="expected START:END"):
        parse_fto_range("2026-08-08")


def test_parse_fto_range_end_before_start_raises() -> None:
    with pytest.raises(ValueError, match="end before start"):
        parse_fto_range("2026-08-15:2026-08-08")


def test_calendar_flags_weekday_zero() -> None:
    # 2026-08-24 is a Monday with no usage, no FTO, no active dates that day.
    days = build_calendar(active_dates=set(), fto_ranges=[], start=date(2026, 8, 24), end=date(2026, 8, 24))
    assert len(days) == 1
    day = days[0]
    assert not day.is_weekend
    assert not day.is_fto
    assert not day.has_usage
    assert day.is_weekday_zero
    assert not day.is_weekend_active


def test_calendar_flags_weekend_active() -> None:
    # 2026-08-22 is a Saturday.
    saturday = date(2026, 8, 22)
    days = build_calendar(active_dates={saturday}, fto_ranges=[], start=saturday, end=saturday)
    day = days[0]
    assert day.is_weekend
    assert day.has_usage
    assert day.is_weekend_active
    assert not day.is_weekday_zero  # weekday_zero excludes weekends by definition


def test_calendar_flags_fto_excludes_weekday_zero() -> None:
    monday = date(2026, 8, 10)
    fto = [FtoRange(start=date(2026, 8, 8), end=date(2026, 8, 15))]
    days = build_calendar(active_dates=set(), fto_ranges=fto, start=monday, end=monday)
    day = days[0]
    assert not day.is_weekend
    assert day.is_fto
    assert not day.has_usage
    assert not day.is_weekday_zero  # FTO takes it out of the missed-weekday count


def test_calendar_spans_active_dates_when_no_explicit_range() -> None:
    dates = {date(2026, 6, 18), date(2026, 8, 24)}
    days = build_calendar(active_dates=dates, fto_ranges=[])
    assert days[0].date == date(2026, 6, 18)
    assert days[-1].date == date(2026, 8, 24)
    assert len(days) == (date(2026, 8, 24) - date(2026, 6, 18)).days + 1


def test_calendar_empty_active_dates_and_no_range_returns_empty() -> None:
    assert build_calendar(active_dates=set(), fto_ranges=[]) == []
