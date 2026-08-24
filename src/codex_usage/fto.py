"""Build a per-label day calendar and classify each day.

Three flags drive the Daily sheet and the FTO/vacation carve-out proj-start.md
calls for:
  - weekday-zero (non-FTO): a workday with no logged usage at all - 🔴
  - weekend-active: a Saturday/Sunday with nonzero usage - 🟠
  - FTO: inside a user-supplied `--fto label=START:END` range - 🟦, excluded
    from the weekday-zero count
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True, slots=True)
class FtoRange:
    start: date
    end: date  # inclusive

    def contains(self, day: date) -> bool:
        return self.start <= day <= self.end


@dataclass(frozen=True, slots=True)
class DayFlags:
    date: date
    is_weekend: bool
    is_fto: bool
    has_usage: bool

    @property
    def is_weekday_zero(self) -> bool:
        """Weekday with no usage, excluding FTO days."""
        return not self.is_weekend and not self.is_fto and not self.has_usage

    @property
    def is_weekend_active(self) -> bool:
        """Weekend day with nonzero usage."""
        return self.is_weekend and self.has_usage


def parse_fto_range(spec: str) -> FtoRange:
    """Parse "START:END" (ISO dates, inclusive) from a `--fto label=START:END` arg."""
    start_str, sep, end_str = spec.partition(":")
    if not sep or not end_str:
        raise ValueError(f"invalid FTO range {spec!r}, expected START:END")
    start = date.fromisoformat(start_str)
    end = date.fromisoformat(end_str)
    if end < start:
        raise ValueError(f"invalid FTO range {spec!r}: end before start")
    return FtoRange(start=start, end=end)


def build_calendar(
    active_dates: set[date],
    fto_ranges: list[FtoRange],
    *,
    start: date | None = None,
    end: date | None = None,
) -> list[DayFlags]:
    """One `DayFlags` per calendar day spanning `active_dates` (or an explicit
    `start`/`end`), in ascending order."""
    if not active_dates and start is None:
        return []
    range_start = start if start is not None else min(active_dates)
    range_end = end if end is not None else max(active_dates)

    days: list[DayFlags] = []
    current = range_start
    while current <= range_end:
        is_weekend = current.weekday() >= 5
        is_fto = any(fto_range.contains(current) for fto_range in fto_ranges)
        has_usage = current in active_dates
        days.append(DayFlags(date=current, is_weekend=is_weekend, is_fto=is_fto, has_usage=has_usage))
        current += timedelta(days=1)
    return days
