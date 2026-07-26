import importlib.util
from pathlib import Path

from trading_advisor.collectors.twelve_data import ProviderBudgetError, TwelveDataError
from trading_advisor.db import connect_database, initialize_database, load_market_bars
from trading_advisor.models import MarketBar

ROOT = Path(__file__).resolve().parents[1]

_spec = importlib.util.spec_from_file_location(
    "backfill_history",
    ROOT / "scripts/backfill_history.py",
)
assert _spec is not None and _spec.loader is not None
backfill_history = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(backfill_history)


def _bar(symbol: str, date: str, close: float, *, provider: str) -> MarketBar:
    return MarketBar(
        symbol=symbol,
        date=date,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=1_000,
        provider=provider,
        fetched_at="2026-07-26T08:00:00+08:00",
    )


def test_backfill_symbol_set_combines_and_dedupes_all_three_configs() -> None:
    symbols = backfill_history.backfill_symbol_set(
        watchlist_path=ROOT / "config/watchlist.yml",
        market_universe_path=ROOT / "config/market_universe.yml",
        calibration_universe_path=ROOT / "config/calibration_universe.yml",
    )

    assert "SPY" in symbols
    assert "NBIS" in symbols  # watchlist-only
    assert "AAPL" in symbols  # calibration-universe-only
    assert "XLK" in symbols  # market-universe sector proxy
    assert len(symbols) == len(set(symbols))
    assert len(symbols) > 100


def test_backfill_stooq_history_skips_failing_symbols_and_keeps_going() -> None:
    def fake_fetch(symbol: str) -> list[MarketBar]:
        if symbol == "BROKEN":
            raise ValueError("Stooq CSV for BROKEN does not contain price rows")
        return [_bar(symbol, "2020-01-02", 100.0, provider="stooq-backfill")]

    bars, warnings = backfill_history.backfill_stooq_history(
        ["SPY", "BROKEN", "QQQ"],
        fetch=fake_fetch,
        emit=lambda _msg: None,
    )

    assert {bar.symbol for bar in bars} == {"SPY", "QQQ"}
    assert len(warnings) == 1
    assert "BROKEN" in warnings[0]


def test_backfill_twelve_data_history_is_opt_in_and_skips_by_default() -> None:
    calls: list[object] = []

    def fake_fetch(symbols: list[str], **_kwargs: object) -> dict[str, list[MarketBar]]:
        calls.append(symbols)
        return {}

    bars_by_symbol, warnings = backfill_history.backfill_twelve_data_history(
        ["SPY"],
        api_key="",
        max_credits=0,
        fetch=fake_fetch,
    )

    assert bars_by_symbol == {}
    assert warnings == []
    assert calls == []  # never called: no key and no budget


def test_backfill_twelve_data_history_fetches_when_configured() -> None:
    def fake_fetch(symbols: list[str], *, api_key: str, max_credits: int, outputsize: int):
        assert api_key == "secret"
        assert outputsize == 5000
        return {
            symbol: [_bar(symbol, "2026-07-24", 200.0, provider="twelve-data")]
            for symbol in symbols
        }

    bars_by_symbol, warnings = backfill_history.backfill_twelve_data_history(
        ["SPY", "QQQ"],
        api_key="secret",
        max_credits=10,
        fetch=fake_fetch,
        emit=lambda _msg: None,
    )

    assert set(bars_by_symbol) == {"SPY", "QQQ"}
    assert warnings == []


def test_backfill_twelve_data_history_turns_provider_failure_into_a_warning() -> None:
    def failing_fetch(*_args: object, **_kwargs: object):
        raise TwelveDataError("Twelve Data request failed")

    bars_by_symbol, warnings = backfill_history.backfill_twelve_data_history(
        ["SPY"],
        api_key="secret",
        max_credits=10,
        fetch=failing_fetch,
        emit=lambda _msg: None,
    )

    assert bars_by_symbol == {}
    assert len(warnings) == 1
    assert "Twelve Data" in warnings[0]


def test_backfill_twelve_data_history_handles_budget_error() -> None:
    def failing_fetch(*_args: object, **_kwargs: object):
        raise ProviderBudgetError("Twelve Data credits would exceed the per-run budget")

    _bars, warnings = backfill_history.backfill_twelve_data_history(
        ["SPY"],
        api_key="secret",
        max_credits=1,
        fetch=failing_fetch,
        emit=lambda _msg: None,
    )

    assert len(warnings) == 1


def test_reconcile_overlap_flags_large_price_deviations_only() -> None:
    stooq_bars = [
        _bar("SPY", "2026-07-24", 100.0, provider="stooq-backfill"),
        _bar("SPY", "2026-07-25", 100.0, provider="stooq-backfill"),
    ]
    twelve_data_bars_by_symbol = {
        "SPY": [
            _bar("SPY", "2026-07-24", 100.5, provider="twelve-data"),  # 0.5% -- fine
            _bar("SPY", "2026-07-25", 103.0, provider="twelve-data"),  # 3% -- flagged
        ]
    }

    warnings = backfill_history.reconcile_overlap(stooq_bars, twelve_data_bars_by_symbol)

    assert len(warnings) == 1
    assert "2026-07-25" in warnings[0]


def test_reconcile_overlap_ignores_dates_with_no_stooq_counterpart() -> None:
    twelve_data_bars_by_symbol = {"SPY": [_bar("SPY", "2026-07-25", 500.0, provider="twelve-data")]}

    warnings = backfill_history.reconcile_overlap([], twelve_data_bars_by_symbol)

    assert warnings == []


def test_run_backfill_persists_bars_from_both_providers_and_returns_warnings(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "app.db"

    def fake_stooq_fetch(symbol: str) -> list[MarketBar]:
        return [
            _bar(symbol, "2015-01-02", 50.0, provider="stooq-backfill"),
            _bar(symbol, "2026-07-24", 100.0, provider="stooq-backfill"),
        ]

    def fake_twelve_data_fetch(symbols: list[str], **_kwargs: object) -> dict[str, list[MarketBar]]:
        return {
            symbol: [_bar(symbol, "2026-07-24", 110.0, provider="twelve-data")]
            for symbol in symbols
        }

    warnings = backfill_history.run_backfill(
        db_path=db_path,
        schema_path=ROOT / "db/schema.sql",
        watchlist_path=ROOT / "config/watchlist.yml",
        market_universe_path=ROOT / "config/market_universe.yml",
        calibration_universe_path=ROOT / "config/calibration_universe.yml",
        twelve_data_api_key="secret",
        max_twelve_data_credits=999,
        stooq_fetch=fake_stooq_fetch,
        twelve_data_fetch=fake_twelve_data_fetch,
        emit=lambda _msg: None,
    )

    # SPY is in the watchlist: both providers wrote a 2026-07-24 bar (>1%
    # apart), so reconciliation should flag it.
    assert any("SPY" in warning and "2026-07-24" in warning for warning in warnings)

    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        bars = load_market_bars(conn, symbol="SPY")

    by_date = {bar.date: bar for bar in bars}
    # Twelve Data wins on the overlapping date; deep history only Stooq covers still surfaces.
    assert by_date["2026-07-24"].provider == "twelve-data"
    assert by_date["2015-01-02"].provider == "stooq-backfill"
