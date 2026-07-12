from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from trading_advisor.analytics.market_session import (
    completed_daily_bar_cutoff,
    filter_completed_daily_bars,
)
from trading_advisor.models import MarketBar

NEW_YORK = ZoneInfo("America/New_York")


@pytest.mark.parametrize(
    ("generated_at", "expected"),
    [
        (datetime(2026, 7, 10, 10, 10, tzinfo=NEW_YORK), "2026-07-09"),
        (datetime(2026, 7, 10, 16, 14, tzinfo=NEW_YORK), "2026-07-09"),
        (datetime(2026, 7, 10, 16, 15, tzinfo=NEW_YORK), "2026-07-10"),
        (datetime(2026, 7, 11, 12, 0, tzinfo=NEW_YORK), "2026-07-10"),
        (datetime(2026, 7, 12, 12, 0, tzinfo=NEW_YORK), "2026-07-10"),
        (datetime(2026, 7, 13, 10, 0, tzinfo=NEW_YORK), "2026-07-10"),
    ],
)
def test_completed_daily_bar_cutoff(generated_at: datetime, expected: str) -> None:
    assert completed_daily_bar_cutoff(generated_at).isoformat() == expected


def test_holiday_or_early_close_stays_conservative_until_regular_cutoff() -> None:
    generated_at = datetime(2026, 7, 3, 14, 0, tzinfo=NEW_YORK)
    bars = [_bar("2026-07-02"), _bar("2026-07-03")]

    assert [bar.date for bar in filter_completed_daily_bars(bars, now=generated_at)] == [
        "2026-07-02"
    ]


def _bar(value: str, *, provider: str = "twelve-data") -> MarketBar:
    return MarketBar(
        symbol="SPY",
        date=value,
        open=100,
        high=101,
        low=99,
        close=100,
        volume=1_000,
        provider=provider,
        fetched_at="2026-07-10T10:10:00-04:00",
    )
