from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from urllib.parse import urlencode

from trading_advisor.analytics.fundamental_validation import validate_fundamental_snapshot
from trading_advisor.analytics.fundamentals import enrich_snapshot_valuation
from trading_advisor.analytics.market_session import (
    completed_daily_bar_cutoff,
    filter_completed_daily_bars,
)
from trading_advisor.collectors.bls import parse_bls_calendar, request_bls_calendar
from trading_advisor.collectors.finnhub import (
    FinnhubError,
    parse_company_news,
    parse_company_profile,
    parse_earnings_calendar,
    parse_market_news,
    request_finnhub_json,
)
from trading_advisor.collectors.fred import (
    FredError,
    parse_fred_observations,
    request_fred_observations,
)
from trading_advisor.collectors.sec import SecConfigError, collect_sec_live_result
from trading_advisor.collectors.twelve_data import (
    ProviderBudgetError,
    TwelveDataError,
    collect_twelve_data_bars,
)
from trading_advisor.collectors.yahoo import collect_yahoo_bars
from trading_advisor.models import (
    FundamentalSnapshot,
    MarketBar,
    ProviderResult,
    ProviderRun,
    SourceItem,
)
from trading_advisor.net import cached_fetch
from trading_advisor.settings import MarketUniverseConfig, SymbolConfig

FINNHUB_CACHE_TTL_SECONDS = 60 * 60
FRED_CACHE_TTL_SECONDS = 12 * 60 * 60
BLS_CACHE_TTL_SECONDS = 12 * 60 * 60


@dataclass(frozen=True)
class MarketCollectionResult:
    bars_by_symbol: dict[str, list[MarketBar]]
    items: list[SourceItem]
    health: ProviderRun
    warnings: list[str]


@dataclass(frozen=True)
class FundamentalRefreshResult:
    items: list[SourceItem]
    fundamentals_by_symbol: dict[str, FundamentalSnapshot]
    health: ProviderRun
    warnings: list[str]


@dataclass(frozen=True)
class ResearchCollectionResult:
    items: list[SourceItem]
    bars_by_symbol: dict[str, list[MarketBar]]
    fundamentals_by_symbol: dict[str, FundamentalSnapshot]
    health: list[ProviderRun]
    warnings: list[str]
    provider_results: tuple[ProviderResult[SourceItem], ...]


def collect_market_data(
    symbols: list[str],
    *,
    report_date: str,
    api_key: str,
    max_credits: int,
    generated_at: datetime | None = None,
) -> MarketCollectionResult:
    generated_at = generated_at or datetime.now().astimezone()
    normalized = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip()))
    warnings: list[str] = []
    try:
        bars_by_symbol = collect_twelve_data_bars(
            normalized,
            api_key=api_key,
            max_credits=max_credits,
        )
    except (TwelveDataError, ProviderBudgetError):
        warning = "Twelve Data is unavailable; bulk Yahoo fallback is disabled."
        return MarketCollectionResult(
            bars_by_symbol={},
            items=[],
            health=ProviderRun(
                run_id=f"{report_date}-daily",
                provider="market-data",
                status="unavailable",
                requests_used=0,
                expected_count=len(normalized),
                succeeded_count=0,
                fallback_count=0,
                latest_data_at=None,
                warning=warning,
            ),
            warnings=[warning],
        )
    fallback_count = 0
    for symbol in normalized:
        if symbol in bars_by_symbol:
            continue
        try:
            fallback = collect_yahoo_bars(symbol)
        except (OSError, TimeoutError, ValueError):
            warnings.append(f"Market data unavailable for {symbol}.")
            continue
        bars_by_symbol[symbol] = fallback
        fallback_count += 1
    cutoff = completed_daily_bar_cutoff(generated_at)
    excluded_symbols = []
    for symbol, bars in list(bars_by_symbol.items()):
        completed = filter_completed_daily_bars(bars, now=generated_at)
        if len(completed) != len(bars):
            excluded_symbols.append(symbol)
        if completed:
            bars_by_symbol[symbol] = completed
        else:
            del bars_by_symbol[symbol]
    if excluded_symbols:
        warnings.append(
            "Excluded incomplete daily bars after "
            f"{cutoff.isoformat()} for: {', '.join(sorted(excluded_symbols))}."
        )
    items = [
        market_bars_source_item(bars)
        for symbol in normalized
        if (bars := bars_by_symbol.get(symbol))
    ]
    latest_data_at = max((bars[-1].date for bars in bars_by_symbol.values() if bars), default=None)
    status = "ok" if len(bars_by_symbol) == len(normalized) else "partial"
    health = ProviderRun(
        run_id=f"{report_date}-daily",
        provider="market-data",
        status=status,
        requests_used=(len(normalized) + 7) // 8 + fallback_count,
        expected_count=len(normalized),
        succeeded_count=len(bars_by_symbol),
        fallback_count=fallback_count,
        latest_data_at=latest_data_at,
        warning="; ".join(warnings) or None,
    )
    return MarketCollectionResult(
        bars_by_symbol=bars_by_symbol,
        items=items,
        health=health,
        warnings=warnings,
    )


def collect_research_data(
    *,
    watchlist: list[str],
    symbol_config: SymbolConfig,
    universe: MarketUniverseConfig,
    report_date: str,
    generated_at: datetime,
    cached_market_caps: dict[str, float] | None = None,
    cached_fundamentals: dict[str, FundamentalSnapshot] | None = None,
    conn: sqlite3.Connection | None = None,
) -> ResearchCollectionResult:
    market_symbols = list(dict.fromkeys([*watchlist, *universe.all_symbols]))
    market = collect_market_data(
        market_symbols,
        report_date=report_date,
        api_key=os.environ.get("TWELVE_DATA_API_KEY", ""),
        max_credits=_env_budget("MAX_TWELVE_DATA_CREDITS_PER_RUN", 0),
        generated_at=generated_at,
    )
    items = list(market.items)
    warnings = list(market.warnings)
    health = [market.health]

    finnhub_items, market_caps, finnhub_health, finnhub_warnings = _collect_finnhub(
        watchlist,
        symbol_config=symbol_config,
        report_date=report_date,
        cached_market_caps=cached_market_caps or {},
        conn=conn,
    )
    items.extend(finnhub_items)
    warnings.extend(finnhub_warnings)
    health.append(finnhub_health)

    sec_items, snapshots, sec_health, sec_warnings = _collect_sec(
        watchlist,
        symbol_config=symbol_config,
        report_date=report_date,
        cached_fundamentals=cached_fundamentals or {},
    )
    items.extend(sec_items)
    warnings.extend(sec_warnings)
    health.append(sec_health)
    fundamentals = {
        snapshot.symbol: enrich_snapshot_valuation(
            snapshot,
            market_cap_millions=market_caps.get(snapshot.symbol),
        )
        for snapshot in snapshots
    }

    fred_items, fred_health, fred_warnings = _collect_fred(
        universe,
        report_date=report_date,
        conn=conn,
    )
    items.extend(fred_items)
    warnings.extend(fred_warnings)
    health.append(fred_health)

    bls_items, bls_health, bls_warnings = _collect_bls(report_date=report_date, conn=conn)
    items.extend(bls_items)
    warnings.extend(bls_warnings)
    health.append(bls_health)
    return ResearchCollectionResult(
        items=items,
        bars_by_symbol=market.bars_by_symbol,
        fundamentals_by_symbol=fundamentals,
        health=health,
        warnings=warnings,
        provider_results=_provider_results(items, health=health, report_date=report_date),
    )


def refresh_fundamentals(
    symbols: list[str],
    *,
    symbol_config: SymbolConfig,
    report_date: str,
    market_caps: dict[str, float] | None = None,
) -> FundamentalRefreshResult:
    """Re-fetch SEC fundamentals for a subset of symbols, without touching other providers.

    The weekly pipeline reads fundamentals straight out of SQLite, so a symbol whose
    daily refresh failed stayed broken until some later daily run happened to fix
    it -- and the readiness gate blocked the weekly email the entire time. There
    was no self-heal despite the alert telling the user the next run would retry.
    This gives the weekly run a narrow retry path: SEC only, only for the symbols
    that are actually failing, still inside MAX_SEC_REQUESTS_PER_RUN.

    ``cached_fundamentals`` is deliberately not threaded through: callers ask for a
    refresh precisely because the stored snapshot is unusable, so the companyfacts
    request must not be skipped as "already fresh".
    """
    run_id = f"{report_date}-fundamental-refresh"
    targets = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip()))
    if not targets:
        return FundamentalRefreshResult(
            items=[],
            fundamentals_by_symbol={},
            health=ProviderRun(
                run_id=run_id,
                provider="sec",
                status="ok",
                requests_used=0,
                expected_count=0,
                succeeded_count=0,
                fallback_count=0,
                latest_data_at=None,
                warning=None,
            ),
            warnings=[],
        )
    items, snapshots, health, warnings = _collect_sec(
        targets,
        symbol_config=symbol_config,
        report_date=report_date,
        cached_fundamentals={},
    )
    fundamentals = {
        snapshot.symbol: enrich_snapshot_valuation(
            snapshot,
            market_cap_millions=(market_caps or {}).get(snapshot.symbol),
        )
        for snapshot in snapshots
    }
    return FundamentalRefreshResult(
        items=items,
        fundamentals_by_symbol=fundamentals,
        # `_collect_sec` stamps every health row `{report_date}-daily`, and
        # provider_run is keyed on (run_id, provider). Handing that back
        # unchanged makes the weekly refresh upsert straight over the daily
        # run's SEC telemetry whenever both cover the same report_date -- the
        # daily's "30 requests, partial, 14/16" gets replaced by the refresh's
        # "4 requests, ok, 2/2", which is precisely the record you would consult
        # to check a run against MAX_SEC_REQUESTS_PER_RUN.
        health=replace(health, run_id=run_id),
        warnings=warnings,
    )


def _provider_results(
    items: list[SourceItem],
    *,
    health: list[ProviderRun],
    report_date: str,
) -> tuple[ProviderResult[SourceItem], ...]:
    aliases = {
        "market-data": {"twelve-data", "yahoo"},
        "finnhub": {"finnhub"},
        "sec": {"sec"},
        "fred": {"fred"},
        "bls": {"bls"},
    }
    results: list[ProviderResult[SourceItem]] = []
    for run in health:
        providers = aliases.get(run.provider, {run.provider})
        records = tuple(item for item in items if item.provider in providers)
        fetched_at = max((item.fetched_at for item in records), default=f"{report_date}T00:00:00")
        results.append(
            ProviderResult.from_run(
                run,
                as_of=report_date,
                fetched_at=fetched_at,
                records=records,
            )
        )
    return tuple(results)


def market_bars_source_item(bars: list[MarketBar]) -> SourceItem:
    ordered = sorted(bars, key=lambda bar: bar.date)
    if not ordered:
        raise ValueError("market bars are required")
    latest = ordered[-1]
    previous = ordered[-2] if len(ordered) > 1 else latest
    change = ((latest.close / previous.close) - 1) * 100 if previous.close else 0.0
    direction = "上漲" if change > 0 else "下跌" if change < 0 else "持平"
    return SourceItem(
        id=f"market-{latest.provider}-{latest.symbol.lower()}-{latest.date}",
        source_type="market",
        provider=latest.provider,
        external_id=latest.symbol,
        url=None,
        title=f"{latest.symbol} daily market data",
        published_at=latest.date,
        fetched_at=latest.fetched_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        summary=(
            f"{latest.symbol} 於 {latest.date} 收在 {latest.close:.2f}，"
            f"較前一交易日{direction} {abs(change):.2f}%。"
        ),
        symbols=(latest.symbol,),
        raw={
            "latest_close": latest.close,
            "previous_close": previous.close,
            "change_pct": change,
            "provider": latest.provider,
        },
    )


def _collect_finnhub(
    watchlist: list[str],
    *,
    symbol_config: SymbolConfig,
    report_date: str,
    cached_market_caps: dict[str, float],
    conn: sqlite3.Connection | None = None,
) -> tuple[list[SourceItem], dict[str, float], ProviderRun, list[str]]:
    api_key = os.environ.get("FINNHUB_API_KEY", "")
    budget = _env_budget("MAX_FINNHUB_REQUESTS_PER_RUN", 0)
    report_day = date.fromisoformat(report_date)
    date_from = (report_day - timedelta(days=3)).isoformat()
    date_to = report_day.isoformat()
    items: list[SourceItem] = []
    market_caps: dict[str, float] = dict(cached_market_caps)
    warnings: list[str] = []
    requests_used = 0
    succeeded = 0

    def request(endpoint: str, params: dict[str, str]) -> object | None:
        nonlocal requests_used, succeeded
        if not api_key or requests_used >= budget:
            return None
        cache_key = f"finnhub:{endpoint}:{urlencode(sorted(params.items()))}"

        def _fetch() -> bytes:
            return json.dumps(
                request_finnhub_json(endpoint, api_key=api_key, params=params)
            ).encode("utf-8")

        try:
            result = cached_fetch(
                conn,
                provider="finnhub",
                cache_key=cache_key,
                fetch=_fetch,
                ttl_seconds=FINNHUB_CACHE_TTL_SECONDS,
            )
        except FinnhubError:
            requests_used += 1
            return None
        if not result.from_cache:
            requests_used += 1
        succeeded += 1
        return json.loads(result.body)

    for symbol in watchlist:
        payload = request(
            "company-news",
            {"symbol": symbol, "from": date_from, "to": date_to},
        )
        if payload is not None:
            aliases = (
                symbol_config.company_name_by_symbol.get(symbol, symbol),
                *symbol_config.aliases_by_symbol.get(symbol, ()),
            )
            items.extend(parse_company_news(symbol, payload, aliases=aliases, max_items=5))
    market_news = request("news", {"category": "general"})
    if market_news is not None:
        items.extend(parse_market_news(market_news))
    earnings = request(
        "calendar/earnings",
        {"from": report_date, "to": (report_day + timedelta(days=30)).isoformat()},
    )
    if earnings is not None:
        items.extend(parse_earnings_calendar(earnings, watchlist=watchlist))
    for symbol in watchlist:
        if symbol in market_caps:
            continue
        profile = request("stock/profile2", {"symbol": symbol})
        if profile is None:
            continue
        item = parse_company_profile(symbol, profile)
        if item is not None:
            items.append(item)
            market_cap = item.raw.get("market_cap_millions")
            if isinstance(market_cap, int | float):
                market_caps[symbol] = float(market_cap)
    expected = len(watchlist) * 2 + 2
    covered = succeeded + len(set(watchlist).intersection(cached_market_caps))
    if not api_key:
        warnings.append("Finnhub is not configured.")
    elif budget < expected:
        warnings.append("Finnhub request budget is below full coverage.")
    status = "ok" if covered == expected else "partial" if covered else "unavailable"
    health = ProviderRun(
        run_id=f"{report_date}-daily",
        provider="finnhub",
        status=status,
        requests_used=requests_used,
        expected_count=expected,
        succeeded_count=covered,
        fallback_count=0,
        latest_data_at=report_date if succeeded else None,
        warning="; ".join(warnings) or None,
    )
    return items, market_caps, health, warnings


def _collect_sec(
    watchlist: list[str],
    *,
    symbol_config: SymbolConfig,
    report_date: str,
    cached_fundamentals: dict[str, FundamentalSnapshot],
) -> tuple[list[SourceItem], list[FundamentalSnapshot], ProviderRun, list[str]]:
    budget = _env_budget("MAX_SEC_REQUESTS_PER_RUN", 0)
    requests_used = 0
    succeeded = 0
    items: list[SourceItem] = []
    snapshots: list[FundamentalSnapshot] = []
    warnings: list[str] = []
    budget_exhausted = False
    for symbol in _sec_fetch_order(watchlist, cached_fundamentals=cached_fundamentals):
        cik = symbol_config.cik_by_symbol.get(symbol)
        if not cik:
            warnings.append(f"SEC CIK missing for {symbol}.")
            continue
        configured_companyfacts = symbol_config.sec_companyfacts_by_symbol.get(symbol, True)
        cached_snapshot = cached_fundamentals.get(symbol)
        include_companyfacts = configured_companyfacts and not _snapshot_is_fresh(
            cached_snapshot,
            report_date=report_date,
        )
        needed = 2 if include_companyfacts else 1
        if requests_used + needed > budget:
            # `continue`, not `break`: a symbol that does not fit must not end the
            # loop, or the same watchlist prefix consumes the budget every run and
            # the tail of the list never gets fetched at all. A cheaper symbol
            # further down may still fit.
            budget_exhausted = True
            continue
        requests_used += needed
        try:
            result = collect_sec_live_result(
                symbol=symbol,
                cik=cik,
                forms=symbol_config.sec_forms_by_symbol.get(symbol, ("10-K", "10-Q", "8-K")),
                lookback_days=30,
                as_of_date=report_date,
                include_companyfacts=include_companyfacts,
            )
        except SecConfigError:
            warnings.append(f"SEC data unavailable for {symbol}.")
            continue
        items.extend(result.items)
        if result.fundamentals:
            snapshots.extend(result.fundamentals)
        elif cached_snapshot is not None:
            snapshots.append(cached_snapshot)
        warnings.extend(result.warnings)
        if not any(warning.endswith(f"{symbol}.") for warning in result.warnings):
            succeeded += 1
    if budget_exhausted:
        warnings.append("SEC request budget reached before full coverage.")
    status = "ok" if succeeded == len(watchlist) else "partial" if succeeded else "unavailable"
    health = ProviderRun(
        run_id=f"{report_date}-daily",
        provider="sec",
        status=status,
        requests_used=requests_used,
        expected_count=len(watchlist),
        succeeded_count=succeeded,
        fallback_count=0,
        latest_data_at=report_date if succeeded else None,
        warning="; ".join(warnings) or None,
    )
    return items, snapshots, health, warnings


def _collect_fred(
    universe: MarketUniverseConfig,
    *,
    report_date: str,
    conn: sqlite3.Connection | None = None,
) -> tuple[list[SourceItem], ProviderRun, list[str]]:
    api_key = os.environ.get("FRED_API_KEY", "")
    budget = _env_budget("MAX_FRED_REQUESTS_PER_RUN", 0)
    items: list[SourceItem] = []
    warnings: list[str] = []
    requests_used = 0
    for series_id, series_name in universe.fred_series.items():
        if not api_key or requests_used >= budget:
            break
        cache_key = f"fred:{series_id}"

        def _fetch(series_id: str = series_id) -> bytes:
            return json.dumps(request_fred_observations(series_id, api_key=api_key)).encode("utf-8")

        try:
            result = cached_fetch(
                conn,
                provider="fred",
                cache_key=cache_key,
                fetch=_fetch,
                ttl_seconds=FRED_CACHE_TTL_SECONDS,
            )
            was_cached = result.from_cache
            item = parse_fred_observations(series_id, series_name, json.loads(result.body))
        except FredError:
            requests_used += 1
            warnings.append(f"FRED series unavailable: {series_id}.")
            continue
        if not was_cached:
            requests_used += 1
        items.append(item)
    expected = len(universe.fred_series)
    if not api_key:
        warnings.append("FRED is not configured.")
    elif budget < expected:
        warnings.append("FRED request budget is below full coverage.")
    status = "ok" if len(items) == expected else "partial" if items else "unavailable"
    latest = max((item.published_at or "" for item in items), default=None)
    return (
        items,
        ProviderRun(
            run_id=f"{report_date}-daily",
            provider="fred",
            status=status,
            requests_used=requests_used,
            expected_count=expected,
            succeeded_count=len(items),
            fallback_count=0,
            latest_data_at=latest,
            warning="; ".join(warnings) or None,
        ),
        warnings,
    )


def _collect_bls(
    *,
    report_date: str,
    conn: sqlite3.Connection | None = None,
) -> tuple[list[SourceItem], ProviderRun, list[str]]:
    report_day = date.fromisoformat(report_date)
    warnings: list[str] = []
    try:
        result = cached_fetch(
            conn,
            provider="bls",
            cache_key="bls:calendar",
            fetch=lambda: request_bls_calendar().encode("utf-8"),
            ttl_seconds=BLS_CACHE_TTL_SECONDS,
        )
        items = parse_bls_calendar(
            result.body.decode("utf-8"),
            window_start=report_date,
            window_end=(report_day + timedelta(days=7)).isoformat(),
        )
        status = "ok"
        succeeded = 1
    except OSError:
        items = []
        status = "unavailable"
        succeeded = 0
        warnings.append("BLS calendar is unavailable.")
    return (
        items,
        ProviderRun(
            run_id=f"{report_date}-daily",
            provider="bls",
            status=status,
            requests_used=1,
            expected_count=1,
            succeeded_count=succeeded,
            fallback_count=0,
            latest_data_at=report_date if succeeded else None,
            warning="; ".join(warnings) or None,
        ),
        warnings,
    )


def _env_budget(name: str, default: int) -> int:
    value = os.environ.get(name, "").strip()
    return int(value) if value else default


def _sec_fetch_order(
    watchlist: list[str],
    *,
    cached_fundamentals: dict[str, FundamentalSnapshot],
) -> list[str]:
    """Order symbols oldest-snapshot-first so a tight budget rotates fairly.

    Iterating in watchlist order meant the same leading symbols always spent the
    budget and the trailing ones were never refreshed -- a starvation that is
    silent because every individual run looks "partial" rather than wrong. Symbols
    with no stored snapshot sort first; the watchlist order breaks ties so the
    result stays deterministic.
    """
    positions = {symbol: index for index, symbol in enumerate(watchlist)}

    def sort_key(symbol: str) -> tuple[str, int]:
        snapshot = cached_fundamentals.get(symbol)
        return (snapshot.period_end if snapshot else "", positions[symbol])

    return sorted(watchlist, key=sort_key)


def _snapshot_is_fresh(
    snapshot: FundamentalSnapshot | None,
    *,
    report_date: str,
    ttl_days: int = 7,
) -> bool:
    if (
        snapshot is None
        or not validate_fundamental_snapshot(
            snapshot,
            report_date=report_date,
        ).is_valid
    ):
        return False
    try:
        created = datetime.fromisoformat(snapshot.created_at.replace("Z", "+00:00")).date()
        return 0 <= (date.fromisoformat(report_date) - created).days <= ttl_days
    except ValueError:
        return False
