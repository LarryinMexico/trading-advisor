from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path

from trading_advisor.collectors.stooq import collect_stooq_daily_history
from trading_advisor.collectors.twelve_data import (
    ProviderBudgetError,
    TwelveDataError,
    collect_twelve_data_bars,
)
from trading_advisor.db import connect_database, initialize_database, upsert_market_bars
from trading_advisor.models import MarketBar
from trading_advisor.settings import (
    load_calibration_universe_config,
    load_env_file,
    load_market_universe_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[1]

# Historical bars from different providers for the same symbol/date are kept
# as separate rows (market_bar's primary key includes provider) so lineage
# stays auditable. A close-price gap this large between Stooq and Twelve
# Data for the same session is worth flagging even though it doesn't block
# the backfill -- db.load_market_bars already prefers Twelve Data on read.
PRICE_DEVIATION_WARNING_PCT = 1.0


def backfill_symbol_set(
    *,
    watchlist_path: Path,
    market_universe_path: Path,
    calibration_universe_path: Path,
) -> list[str]:
    watchlist = load_watchlist(watchlist_path)
    universe = load_market_universe_config(market_universe_path)
    calibration_universe = load_calibration_universe_config(calibration_universe_path)
    return list(
        dict.fromkeys([*watchlist.tickers, *universe.all_symbols, *calibration_universe.tickers])
    )


def backfill_stooq_history(
    symbols: list[str],
    *,
    fetch: Callable[[str], list[MarketBar]] = collect_stooq_daily_history,
    emit: Callable[[str], None] = print,
) -> tuple[list[MarketBar], list[str]]:
    bars: list[MarketBar] = []
    warnings: list[str] = []
    for symbol in symbols:
        try:
            symbol_bars = fetch(symbol)
        except (OSError, TimeoutError, ValueError) as exc:
            warnings.append(f"Stooq backfill failed for {symbol}: {exc}")
            emit(f"SKIP {symbol}: {exc}")
            continue
        bars.extend(symbol_bars)
        emit(f"OK {symbol}: {len(symbol_bars)} Stooq bars")
    return bars, warnings


def backfill_twelve_data_history(
    symbols: list[str],
    *,
    api_key: str,
    max_credits: int,
    outputsize: int = 5000,
    fetch: Callable[..., dict[str, list[MarketBar]]] = collect_twelve_data_bars,
    emit: Callable[[str], None] = print,
) -> tuple[dict[str, list[MarketBar]], list[str]]:
    if not api_key or not symbols or max_credits <= 0:
        return {}, []
    try:
        bars_by_symbol = fetch(
            symbols,
            api_key=api_key,
            max_credits=max_credits,
            outputsize=outputsize,
        )
    except (TwelveDataError, ProviderBudgetError) as exc:
        emit(f"Twelve Data backfill unavailable: {exc}")
        return {}, [f"Twelve Data backfill unavailable: {exc}"]
    for symbol, symbol_bars in bars_by_symbol.items():
        emit(f"OK {symbol}: {len(symbol_bars)} Twelve Data bars")
    return bars_by_symbol, []


def reconcile_overlap(
    stooq_bars: list[MarketBar],
    twelve_data_bars_by_symbol: dict[str, list[MarketBar]],
    *,
    deviation_pct: float = PRICE_DEVIATION_WARNING_PCT,
) -> list[str]:
    stooq_close_by_key = {(bar.symbol, bar.date): bar.close for bar in stooq_bars}
    warnings: list[str] = []
    for symbol, bars in twelve_data_bars_by_symbol.items():
        for bar in bars:
            stooq_close = stooq_close_by_key.get((symbol, bar.date))
            if not stooq_close:
                continue
            deviation = abs(bar.close - stooq_close) / abs(stooq_close) * 100
            if deviation > deviation_pct:
                warnings.append(
                    f"{symbol} {bar.date}: Stooq close {stooq_close:.2f} vs "
                    f"Twelve Data close {bar.close:.2f} ({deviation:.2f}% deviation)"
                )
    return warnings


def run_backfill(
    *,
    db_path: Path,
    schema_path: Path = ROOT / "db/schema.sql",
    watchlist_path: Path = ROOT / "config/watchlist.yml",
    market_universe_path: Path = ROOT / "config/market_universe.yml",
    calibration_universe_path: Path = ROOT / "config/calibration_universe.yml",
    twelve_data_api_key: str = "",
    max_twelve_data_credits: int = 0,
    twelve_data_outputsize: int = 5000,
    stooq_fetch: Callable[[str], list[MarketBar]] = collect_stooq_daily_history,
    twelve_data_fetch: Callable[..., dict[str, list[MarketBar]]] = collect_twelve_data_bars,
    emit: Callable[[str], None] = print,
) -> list[str]:
    watchlist = load_watchlist(watchlist_path)
    all_symbols = backfill_symbol_set(
        watchlist_path=watchlist_path,
        market_universe_path=market_universe_path,
        calibration_universe_path=calibration_universe_path,
    )
    stooq_bars, stooq_warnings = backfill_stooq_history(all_symbols, fetch=stooq_fetch, emit=emit)
    twelve_data_bars_by_symbol, twelve_data_warnings = backfill_twelve_data_history(
        watchlist.tickers,
        api_key=twelve_data_api_key,
        max_credits=max_twelve_data_credits,
        outputsize=twelve_data_outputsize,
        fetch=twelve_data_fetch,
        emit=emit,
    )
    reconciliation_warnings = reconcile_overlap(stooq_bars, twelve_data_bars_by_symbol)

    all_bars = [
        *stooq_bars,
        *(bar for bars in twelve_data_bars_by_symbol.values() for bar in bars),
    ]
    with connect_database(db_path) as conn:
        initialize_database(conn, schema_path)
        upsert_market_bars(conn, all_bars)

    emit(f"Backfilled {len(all_bars)} bars across {len(all_symbols)} symbols.")
    return [*stooq_warnings, *twelve_data_warnings, *reconciliation_warnings]


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill deep daily-bar history for the watchlist, market universe, and "
            "calibration universe (Stooq full history for everything, plus Twelve Data "
            "outputsize=5000 for the watchlist). Calibration-grade only: never read by the "
            "live daily/weekly report path, which stays on the recent Twelve Data/Yahoo window."
        )
    )
    parser.add_argument("--db-path", type=Path, default=ROOT / "data/app.db")
    parser.add_argument("--watchlist-path", type=Path, default=ROOT / "config/watchlist.yml")
    parser.add_argument(
        "--market-universe-path", type=Path, default=ROOT / "config/market_universe.yml"
    )
    parser.add_argument(
        "--calibration-universe-path",
        type=Path,
        default=ROOT / "config/calibration_universe.yml",
    )
    parser.add_argument("--twelve-data-outputsize", type=int, default=5000)
    parser.add_argument(
        "--max-twelve-data-credits",
        type=int,
        default=0,
        help="Twelve Data backfill is skipped unless this is set above 0 (opt-in, like the "
        "daily pipeline's MAX_TWELVE_DATA_CREDITS_PER_RUN).",
    )
    args = parser.parse_args()

    load_env_file(ROOT / ".env")
    warnings = run_backfill(
        db_path=args.db_path,
        watchlist_path=args.watchlist_path,
        market_universe_path=args.market_universe_path,
        calibration_universe_path=args.calibration_universe_path,
        twelve_data_api_key=os.environ.get("TWELVE_DATA_API_KEY", ""),
        max_twelve_data_credits=args.max_twelve_data_credits,
        twelve_data_outputsize=args.twelve_data_outputsize,
    )
    if warnings:
        print(f"Completed with {len(warnings)} warning(s):")
        for warning in warnings:
            print(f"  - {warning}")


if __name__ == "__main__":
    main()
