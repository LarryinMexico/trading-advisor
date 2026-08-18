from dataclasses import replace
from datetime import date, datetime
from zoneinfo import ZoneInfo

from trading_advisor.collectors.live_data import (
    _collect_sec,
    _sec_fetch_order,
    _snapshot_is_fresh,
    collect_market_data,
    refresh_fundamentals,
)
from trading_advisor.collectors.sec import SecSourceResult
from trading_advisor.collectors.twelve_data import TwelveDataError
from trading_advisor.models import FundamentalSnapshot, MarketBar
from trading_advisor.settings import SymbolConfig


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


def test_sec_budget_skips_symbols_that_do_not_fit_instead_of_stopping(monkeypatch) -> None:
    """Exhausting the budget must not end the loop.

    `break` meant the same watchlist prefix spent the budget on every run, so the
    tail of the list was never fetched at all -- a starvation that looks like an
    ordinary "partial" run rather than a bug.
    """
    fetched: list[str] = []

    def fake_collect(*, symbol: str, **_kwargs) -> SecSourceResult:
        fetched.append(symbol)
        return SecSourceResult(items=[], warnings=[], fundamentals=[])

    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_sec_live_result",
        fake_collect,
    )
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "3")
    config = _symbol_config(["AAA", "BBB", "CCC"])
    # AAA and BBB cost 2 requests each (submissions + companyfacts); CCC costs 1.
    # BBB cannot fit in the remaining budget, but CCC still can.
    config.sec_companyfacts_by_symbol.update({"AAA": True, "BBB": True, "CCC": False})

    _items, _snapshots, health, warnings = _collect_sec(
        ["AAA", "BBB", "CCC"],
        symbol_config=config,
        report_date="2026-08-08",
        cached_fundamentals={},
    )

    assert fetched == ["AAA", "CCC"]
    assert health.requests_used == 3
    assert "SEC request budget reached before full coverage." in warnings


def test_refresh_fundamentals_always_requests_companyfacts_and_applies_market_caps(
    monkeypatch,
) -> None:
    """The refresh exists because the stored snapshot is unusable.

    Skipping the companyfacts request as "already fresh" would make the whole path
    a no-op, so the cache check must never apply here.
    """
    requested: list[bool] = []

    def fake_collect(*, symbol: str, include_companyfacts: bool, **_kwargs) -> SecSourceResult:
        requested.append(include_companyfacts)
        return SecSourceResult(
            items=[],
            warnings=[],
            fundamentals=[_snapshot(symbol, "2026-03-31", revenue=200.0)],
        )

    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_sec_live_result",
        fake_collect,
    )
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "10")

    result = refresh_fundamentals(
        ["nvda"],
        symbol_config=_symbol_config(["NVDA"]),
        report_date="2026-08-08",
        market_caps={"NVDA": 1.0},
    )

    assert requested == [True]
    assert set(result.fundamentals_by_symbol) == {"NVDA"}
    assert result.health.provider == "sec"
    # Valuation enrichment must be applied, or the weekly refresh would repair the
    # snapshot while silently dropping every price-relative factor.
    assert result.fundamentals_by_symbol["NVDA"].metrics["price_to_sales"] == 1_000_000 / 200


def test_refresh_fundamentals_is_a_no_op_without_targets() -> None:
    result = refresh_fundamentals(
        [],
        symbol_config=_symbol_config([]),
        report_date="2026-08-08",
    )

    assert result.fundamentals_by_symbol == {}
    assert result.health.requests_used == 0
    assert result.health.run_id == "2026-08-08-fundamental-refresh"


def test_refresh_fundamentals_does_not_report_under_the_daily_run_id(monkeypatch) -> None:
    """provider_run is keyed on (run_id, provider), so a shared id destroys history.

    ``_collect_sec`` stamps every health row ``{report_date}-daily``. When the
    weekly refresh reuses that id for the same report_date, its upsert replaces
    the daily run's SEC telemetry -- a 30-request `partial` run becomes a
    2-request `ok` one, and the record you would audit against
    MAX_SEC_REQUESTS_PER_RUN is gone.
    """

    def fake_collect(*, symbol: str, **_kwargs) -> SecSourceResult:
        return SecSourceResult(
            items=[],
            warnings=[],
            fundamentals=[_snapshot(symbol, "2026-03-31", revenue=200.0)],
        )

    monkeypatch.setattr(
        "trading_advisor.collectors.live_data.collect_sec_live_result",
        fake_collect,
    )
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "10")

    result = refresh_fundamentals(
        ["NVDA"],
        symbol_config=_symbol_config(["NVDA"]),
        report_date="2026-08-08",
    )

    assert result.health.run_id == "2026-08-08-fundamental-refresh"


def test_sec_fetch_order_puts_the_oldest_snapshot_first() -> None:
    cached = {
        "AAA": _snapshot("AAA", "2026-06-30"),
        "BBB": _snapshot("BBB", "2026-03-31"),
    }

    # CCC has no snapshot at all, so it must be refreshed before either cached one.
    assert _sec_fetch_order(["AAA", "BBB", "CCC"], cached_fundamentals=cached) == [
        "CCC",
        "BBB",
        "AAA",
    ]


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


def _symbol_config(symbols: list[str]) -> SymbolConfig:
    return SymbolConfig(
        aliases_by_symbol={symbol: () for symbol in symbols},
        company_name_by_symbol={symbol: symbol for symbol in symbols},
        cik_by_symbol={symbol: "0000000001" for symbol in symbols},
        asset_type_by_symbol={symbol: "equity" for symbol in symbols},
        sec_companyfacts_by_symbol={symbol: True for symbol in symbols},
        sec_forms_by_symbol={symbol: ("10-K", "10-Q") for symbol in symbols},
        sector_by_symbol={symbol: "tech" for symbol in symbols},
    )


def _snapshot(symbol: str, period_end: str, *, revenue: float | None = None) -> FundamentalSnapshot:
    return FundamentalSnapshot(
        id=f"fundamental-{symbol.lower()}-{period_end}",
        symbol=symbol,
        period_end=period_end,
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={} if revenue is None else {"revenue_ttm": revenue},
        source_item_id=None,
        created_at="2026-08-01T08:00:00+08:00",
        metric_provenance={},
    )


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
