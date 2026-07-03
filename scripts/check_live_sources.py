from __future__ import annotations

import argparse
import os
from collections.abc import Callable
from pathlib import Path

from trading_advisor.collectors.bls import parse_bls_calendar, request_bls_calendar
from trading_advisor.collectors.finnhub import parse_company_profile, request_finnhub_json
from trading_advisor.collectors.fred import parse_fred_observations, request_fred_observations
from trading_advisor.collectors.rss import collect_rss_url_items
from trading_advisor.collectors.sec import collect_sec_live_result
from trading_advisor.collectors.twelve_data import collect_twelve_data_bars
from trading_advisor.settings import (
    load_env_file,
    load_rss_feed_config,
    load_symbol_config,
    load_watchlist,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Check configured live research sources.")
    parser.add_argument("--all", action="store_true", dest="check_all")
    parser.add_argument("--report-date", default=None)
    args = parser.parse_args()
    if not args.check_all:
        parser.error("--all is required")
    load_env_file(Path(".env"))
    failures = run_live_source_checks(report_date=args.report_date)
    if failures:
        for name, reason in failures.items():
            print(f"FAIL {name}: {reason}")
        raise SystemExit(1)
    print("All configured live source checks passed.")


def run_live_source_checks(
    *,
    report_date: str | None = None,
    emit: Callable[[str], None] = print,
) -> dict[str, str]:
    from datetime import date

    report_date = report_date or date.today().isoformat()
    watchlist = load_watchlist(Path("config/watchlist.yml"))
    symbols = load_symbol_config(Path("config/symbols.yml"))
    failures: dict[str, str] = {}

    _check(
        "twelve-data",
        lambda: _check_twelve_data(os.environ.get("TWELVE_DATA_API_KEY", "")),
        failures,
        emit,
    )
    _check(
        "finnhub",
        lambda: _check_finnhub(os.environ.get("FINNHUB_API_KEY", "")),
        failures,
        emit,
    )
    _check(
        "fred",
        lambda: _check_fred(os.environ.get("FRED_API_KEY", "")),
        failures,
        emit,
    )
    sec_symbol = next(
        (
            symbol
            for symbol in watchlist.tickers
            if symbols.asset_type_by_symbol.get(symbol) != "etf" and symbol in symbols.cik_by_symbol
        ),
        None,
    )
    _check(
        "sec",
        lambda: _check_sec(
            sec_symbol,
            symbols.cik_by_symbol.get(sec_symbol or "", ""),
            report_date,
        ),
        failures,
        emit,
    )
    _check("bls", _check_bls, failures, emit)
    rss_config = load_rss_feed_config(Path("config/rss_feeds.yml"))
    for feed in (feed for feed in rss_config.feeds if feed.enabled):
        _check(
            f"rss:{feed.name}",
            lambda feed=feed: collect_rss_url_items(
                feed.url,
                watchlist=watchlist.tickers,
                aliases_by_symbol=symbols.aliases_by_symbol,
                feed_name=feed.name,
                category=feed.category,
            ),
            failures,
            emit,
        )
    return failures


def _check(
    name: str,
    operation: Callable[[], object],
    failures: dict[str, str],
    emit: Callable[[str], None],
) -> None:
    try:
        operation()
    except Exception:
        failures[name] = "來源未通過連線或資料格式檢查。"
        return
    emit(f"PASS {name}")


def _check_twelve_data(api_key: str) -> None:
    bars = collect_twelve_data_bars(["SPY"], api_key=api_key, max_credits=1)
    if len(bars.get("SPY", [])) < 50:
        raise ValueError("insufficient bars")


def _check_finnhub(api_key: str) -> None:
    payload = request_finnhub_json("stock/profile2", api_key=api_key, params={"symbol": "MSFT"})
    if parse_company_profile("MSFT", payload) is None:
        raise ValueError("invalid profile")


def _check_fred(api_key: str) -> None:
    payload = request_fred_observations("DGS10", api_key=api_key)
    parse_fred_observations("DGS10", "10-Year Treasury Yield", payload)


def _check_sec(symbol: str | None, cik: str, report_date: str) -> None:
    if symbol is None:
        raise ValueError("no SEC symbol")
    result = collect_sec_live_result(
        symbol=symbol,
        cik=cik,
        forms=("10-K", "10-Q", "8-K", "20-F", "6-K"),
        lookback_days=30,
        as_of_date=report_date,
        include_companyfacts=False,
    )
    if result.warnings:
        raise ValueError("SEC unavailable")


def _check_bls() -> None:
    from datetime import date, timedelta

    today = date.today()
    parse_bls_calendar(
        request_bls_calendar(),
        window_start=today.isoformat(),
        window_end=(today + timedelta(days=45)).isoformat(),
    )


if __name__ == "__main__":
    main()
