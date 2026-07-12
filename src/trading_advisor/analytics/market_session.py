from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from trading_advisor.models import MarketBar

NEW_YORK = ZoneInfo("America/New_York")
COMPLETED_BAR_CUTOFF = time(16, 15)


def completed_daily_bar_cutoff(now: datetime) -> date:
    """Return the latest calendar date whose regular US session can be complete."""
    if now.tzinfo is None:
        raise ValueError("completed-session time must be timezone-aware")
    new_york_now = now.astimezone(NEW_YORK)
    cutoff = new_york_now.date()
    if new_york_now.weekday() < 5 and new_york_now.time() < COMPLETED_BAR_CUTOFF:
        cutoff -= timedelta(days=1)
    while cutoff.weekday() >= 5:
        cutoff -= timedelta(days=1)
    return cutoff


def filter_completed_daily_bars(
    bars: list[MarketBar],
    *,
    now: datetime,
) -> list[MarketBar]:
    cutoff = completed_daily_bar_cutoff(now).isoformat()
    return [bar for bar in bars if bar.date <= cutoff]
