from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from trading_advisor.collectors.live_data import _snapshot_is_fresh, collect_market_data
from trading_advisor.collectors.twelve_data import TwelveDataError
from trading_advisor.models import FundamentalSnapshot, MarketBar


def test_market_collection_uses_yahoo_only_for_missing_twelve_data_symbols(
    monkeypatch,
) -> None:
    def fake_twelve(symbols, **_kwargs):
        return {"SPY": _bars("SPY", "twelve-data")}

    yahoo_calls: list[str] = []

    def fake_yahoo(symbol):
        yahoo_calls.append(symbol)
        return _bars(symbol, "yahoo")

    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_twelve_data_bars", fake_twelve
    )
    monkeypatch.setattr("trading_advisor.collectors.live_data.collect_yahoo_bars", fake_yahoo)

    result = collect_market_data(
        ["SPY", "QQQ"],
        report_date="2026-07-01",
        api_key="key",
        max_credits=10,
    )

    assert set(result.bars_by_symbol) == {"SPY", "QQQ"}
    assert yahoo_calls == ["QQQ"]
    assert result.health.provider == "market-data"
    assert result.health.succeeded_count == 2
    assert result.health.fallback_count == 1
    assert {item.provider for item in result.items} == {"twelve-data", "yahoo"}


def test_sec_fundamental_snapshot_cache_expires_after_seven_days() -> None:
    snapshot = FundamentalSnapshot(
        id="fundamental-msft-2026-03-31",
        symbol="MSFT",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0},
        source_item_id="sec-msft-facts",
        created_at="2026-07-01T08:00:00+08:00",
        metric_provenance={
            "revenue_ttm": {
                "taxonomy": "us-gaap",
                "period_end": "2026-03-31",
                "source_item_id": "sec-msft-facts",
            }
        },
    )

    assert _snapshot_is_fresh(snapshot, report_date="2026-07-08") is True
    assert _snapshot_is_fresh(snapshot, report_date="2026-07-09") is False


def test_invalid_sec_snapshot_is_never_a_valid_cache_hit() -> None:
    snapshot = FundamentalSnapshot(
        id="fundamental-nvda-2026-04-26",
        symbol="NVDA",
        period_end="2026-04-26",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0},
        source_item_id="sec-nvda-old",
        created_at="2026-07-08T08:00:00+08:00",
        metric_provenance={},
    )

    assert _snapshot_is_fresh(snapshot, report_date="2026-07-08") is False


def test_stale_sec_snapshot_is_never_a_valid_cache_hit() -> None:
    snapshot = FundamentalSnapshot(
        id="fundamental-msft-2010-12-31",
        symbol="MSFT",
        period_end="2010-12-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={},
        source_item_id=None,
        created_at="2026-07-03T08:00:00+08:00",
        is_stale=True,
    )

    assert _snapshot_is_fresh(snapshot, report_date="2026-07-03") is False


def test_market_collection_does_not_bulk_fallback_when_primary_is_down(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_twelve_data_bars",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(TwelveDataError("down")),
    )
    yahoo_calls: list[str] = []
    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_yahoo_bars",
        lambda symbol: yahoo_calls.append(symbol),
    )

    result = collect_market_data(
        ["SPY", "QQQ"],
        report_date="2026-07-01",
        api_key="key",
        max_credits=10,
    )

    assert result.bars_by_symbol == {}
    assert result.health.status == "unavailable"
    assert yahoo_calls == []


def test_market_collection_filters_incomplete_twelve_data_and_yahoo_bars(
    monkeypatch,
) -> None:
    current = MarketBar(
        symbol="SPY",
        date="2026-07-10",
        open=200,
        high=201,
        low=199,
        close=200,
        volume=1_000,
        provider="twelve-data",
        fetched_at="2026-07-10T10:10:00-04:00",
    )
    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_twelve_data_bars",
        lambda *_args, **_kwargs: {"SPY": [*_bars("SPY", "twelve-data"), current]},
    )
    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_yahoo_bars",
        lambda symbol: [
            *_bars(symbol, "yahoo"),
            replace(current, symbol=symbol, provider="yahoo"),
        ],
    )

    result = collect_market_data(
        ["SPY", "QQQ"],
        report_date="2026-07-10",
        api_key="key",
        max_credits=10,
        generated_at=datetime(2026, 7, 10, 10, 10, tzinfo=ZoneInfo("America/New_York")),
    )

    assert result.bars_by_symbol["SPY"][-1].date < "2026-07-10"
    assert result.bars_by_symbol["QQQ"][-1].date < "2026-07-10"
    assert all(item.published_at < "2026-07-10" for item in result.items)
    assert "Excluded incomplete daily bars" in "; ".join(result.warnings)


def _bars(symbol: str, provider: str) -> list[MarketBar]:
    bars = []
    for index in range(60):
        close = 100 + index
        bars.append(
            MarketBar(
                symbol=symbol,
                date=date(2026, 4, 1).fromordinal(date(2026, 4, 1).toordinal() + index).isoformat(),
                open=close - 1,
                high=close + 1,
                low=close - 2,
                close=close,
                volume=1_000_000,
                provider=provider,
                fetched_at="2026-07-01T08:00:00+08:00",
            )
        )
    return bars
