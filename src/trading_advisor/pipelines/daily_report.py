from __future__ import annotations

import argparse
import sqlite3
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from trading_advisor.analytics.calibration import load_calibration_status
from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.collectors.live_data import collect_research_data
from trading_advisor.collectors.rss import collect_rss_url_items, load_rss_xml_path_items
from trading_advisor.collectors.sec import (
    SecConfigError,
    collect_sec_live_result,
    load_sec_fixture_dir_items,
)
from trading_advisor.collectors.stooq import collect_stooq_daily_item, load_stooq_csv_dir_items
from trading_advisor.collectors.yahoo import collect_yahoo_daily_item
from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    load_cached_finnhub_market_caps,
    load_latest_fundamental_snapshot,
    load_latest_report_payload,
    upsert_fundamental_snapshots,
    upsert_market_bars,
    upsert_provider_run,
    upsert_source_items,
)
from trading_advisor.delivery.readiness import (
    ReportReadinessError,
    validate_report_payload_for_email,
)
from trading_advisor.llm.investment_synthesis import add_investment_synthesis_to_payload
from trading_advisor.llm.synthesis import add_synthesis_to_payload
from trading_advisor.memory.retrieval import index_source_items
from trading_advisor.models import PipelineResult, ProviderResult
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.evidence_first import build_evidence_first_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import repair_count_warning, synthesis_status_line
from trading_advisor.settings import (
    SymbolConfig,
    load_env_file,
    load_market_universe_config,
    load_provider_config,
    load_rss_feed_config,
    load_symbol_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[3]


def _serialize_provider_result(result: ProviderResult[object]) -> dict[str, object]:
    return {
        "provider": result.provider,
        "status": result.status,
        "as_of": result.as_of,
        "fetched_at": result.fetched_at,
        "requests_used": result.requests_used,
        "expected_count": result.expected_count,
        "succeeded_count": result.succeeded_count,
        "fallback_count": result.fallback_count,
        "coverage": result.coverage,
        "freshness": result.freshness,
        "latest_data_at": result.latest_data_at,
        "warnings": list(result.warnings),
        "record_count": len(result.records),
    }


def run_daily_report(
    *,
    watchlist_path: Path = Path("config/watchlist.yml"),
    symbols_path: Path = Path("config/symbols.yml"),
    rss_feeds_path: Path = Path("config/rss_feeds.yml"),
    market_universe_path: Path = Path("config/market_universe.yml"),
    providers_path: Path = Path("config/providers.yml"),
    fixture_path: Path | None = None,
    stooq_csv_dir: Path | None = None,
    sec_submissions_dir: Path | None = None,
    sec_companyfacts_dir: Path | None = None,
    sec_lookback_days: int = 30,
    sec_forms: tuple[str, ...] = ("10-K", "10-Q", "8-K"),
    rss_xml_paths: list[Path] | None = None,
    rss_urls: list[str] | None = None,
    use_config_rss_feeds: bool = False,
    use_stooq_live: bool = False,
    use_sec_live: bool = False,
    use_live_data: bool = False,
    use_llm: bool = False,
    llm_provider: str | None = None,
    llm_model: str | None = None,
    output_dir: Path = Path("output"),
    db_path: Path = Path("data/app.db"),
    report_date: str | None = None,
    calibration_manifest_path: Path | None = None,
    generated_at: datetime | None = None,
) -> PipelineResult:
    generated_at = generated_at or datetime.now(ZoneInfo("Asia/Taipei"))
    report_date = report_date or date.today().isoformat()
    schema_path = ROOT / "db/schema.sql"
    load_env_file(Path(".env"))
    watchlist = load_watchlist(watchlist_path)
    symbols = load_symbol_config(symbols_path)
    rss_feeds = load_rss_feed_config(rss_feeds_path)
    market_universe = load_market_universe_config(market_universe_path)
    provider_config = load_provider_config(providers_path, allow_env_overrides=True)
    calibration_status = load_calibration_status(
        calibration_manifest_path,
        as_of_date=report_date,
    )
    if not watchlist.tickers:
        raise ValueError("config/watchlist.yml must contain at least one ticker")

    items = load_fixture_source_items(fixture_path) if fixture_path is not None else []
    report_warnings: list[str] = []
    bars_by_symbol = {}
    fundamentals_by_symbol = {}
    provider_health = []
    provider_results: list[ProviderResult[object]] = []
    output_dir.mkdir(parents=True, exist_ok=True)

    with connect_database(db_path) as conn:
        initialize_database(conn, schema_path)
        if use_live_data:
            cached_market_caps = load_cached_finnhub_market_caps(
                conn,
                symbols=watchlist.tickers,
                as_of_date=report_date,
            )
            cached_fundamentals = {
                symbol: snapshot
                for symbol in watchlist.tickers
                if (
                    snapshot := load_latest_fundamental_snapshot(
                        conn,
                        symbol=symbol,
                        as_of_date=report_date,
                    )
                )
                is not None
            }
            live_result = collect_research_data(
                watchlist=watchlist.tickers,
                symbol_config=symbols,
                universe=market_universe,
                report_date=report_date,
                generated_at=generated_at,
                cached_market_caps=cached_market_caps,
                cached_fundamentals=cached_fundamentals,
                conn=conn,
            )
            items.extend(live_result.items)
            bars_by_symbol.update(live_result.bars_by_symbol)
            fundamentals_by_symbol.update(live_result.fundamentals_by_symbol)
            provider_health.extend(live_result.health)
            provider_results.extend(live_result.provider_results)
            report_warnings.extend(live_result.warnings)
        if stooq_csv_dir is not None:
            items.extend(load_stooq_csv_dir_items(watchlist.tickers, stooq_csv_dir))
        if sec_submissions_dir is not None or sec_companyfacts_dir is not None:
            missing_cik_symbols = [
                symbol for symbol in watchlist.tickers if symbol not in symbols.cik_by_symbol
            ]
            report_warnings.extend(
                f"SEC CIK missing for {symbol}." for symbol in missing_cik_symbols
            )
            if sec_submissions_dir is not None and sec_companyfacts_dir is not None:
                sec_result = load_sec_fixture_dir_items(
                    symbols_to_cik={
                        symbol: cik
                        for symbol, cik in symbols.cik_by_symbol.items()
                        if symbol in watchlist.tickers
                    },
                    submissions_dir=sec_submissions_dir,
                    companyfacts_dir=sec_companyfacts_dir,
                    forms=sec_forms,
                    lookback_days=sec_lookback_days,
                    as_of_date=report_date,
                )
                items.extend(sec_result.items)
                report_warnings.extend(sec_result.warnings)
        for rss_xml_path in rss_xml_paths or []:
            items.extend(
                load_rss_xml_path_items(
                    rss_xml_path,
                    watchlist=watchlist.tickers,
                    aliases_by_symbol=symbols.aliases_by_symbol,
                )
            )
        configured_feeds = (
            [feed for feed in rss_feeds.feeds if feed.enabled]
            if use_config_rss_feeds or use_live_data
            else []
        )
        for feed in configured_feeds:
            items.extend(
                _collect_rss_url_items(
                    feed.url,
                    watchlist.tickers,
                    symbols.aliases_by_symbol,
                    feed_name=feed.name,
                    category=feed.category,
                    conn=conn,
                )
            )
        for rss_url in rss_urls or []:
            items.extend(
                _collect_rss_url_items(
                    rss_url, watchlist.tickers, symbols.aliases_by_symbol, conn=conn
                )
            )
        if use_stooq_live and not use_live_data:
            items.extend(_collect_stooq_live_items(watchlist.tickers))
        if use_sec_live and not use_live_data:
            sec_items, sec_warnings = _collect_sec_live_items(
                watchlist=watchlist.tickers,
                symbol_config=symbols,
                lookback_days=sec_lookback_days,
                report_date=report_date,
            )
            items.extend(sec_items)
            report_warnings.extend(sec_warnings)
        upsert_source_items(conn, items)
        index_source_items(conn, items)
        for health in provider_health:
            upsert_provider_run(conn, health)
        if bars_by_symbol:
            all_bars = [bar for bars in bars_by_symbol.values() for bar in bars]
            upsert_market_bars(conn, all_bars)
            upsert_fundamental_snapshots(conn, list(fundamentals_by_symbol.values()))
            payload = build_evidence_first_payload(
                items=items,
                bars_by_symbol=bars_by_symbol,
                fundamentals_by_symbol=fundamentals_by_symbol,
                watchlist=watchlist.tickers,
                symbol_config=symbols,
                universe=market_universe,
                report_type="daily",
                report_date=report_date,
                generated_at=generated_at,
                calibration_status=calibration_status,
            )
            _add_latest_weekly_stances(
                payload,
                load_latest_report_payload(
                    conn,
                    report_type="weekly",
                    before_date=report_date,
                ),
            )
        else:
            payload = build_watchlist_report_payload(
                items,
                watchlist=watchlist.tickers,
                report_type="daily",
                report_date=report_date,
            )
        payload["live_data_required"] = use_live_data
        payload["evidence_first_required"] = use_live_data
        payload["data_health"] = (
            [_serialize_provider_result(result) for result in provider_results]
            if provider_results
            else [health.__dict__ for health in provider_health]
        )
        payload["warnings"] = [*payload.get("warnings", []), *report_warnings]
        if bars_by_symbol:
            add_investment_synthesis_to_payload(
                payload,
                provider_config=provider_config,
                use_live_llm=use_llm,
                provider_name=llm_provider,
                model=llm_model,
            )
        else:
            add_synthesis_to_payload(
                payload,
                provider_config=provider_config,
                use_live_llm=use_llm,
                provider_name=llm_provider,
                model=llm_model,
            )
        warning = repair_count_warning(payload)
        if warning:
            payload["warnings"] = [*payload.get("warnings", []), warning]
        synthesis_status = synthesis_status_line(payload)
        json_text = render_json(payload)
        markdown = render_markdown(payload)
        html = render_html(payload)
        insert_report(
            conn,
            report_type=str(payload["report_type"]),
            report_date=str(payload["report_date"]),
            generated_at=str(payload["generated_at"]),
            provider_json=render_json(payload["provider"]),
            content_md=markdown,
            content_html=html,
            json_payload=json_text,
        )

    stem = f"{report_date}-daily-report"
    json_path = output_dir / f"{stem}.json"
    html_path = output_dir / f"{stem}.html"
    json_path.write_text(json_text)
    html_path.write_text(html)
    return PipelineResult(
        json_path=json_path,
        html_path=html_path,
        db_path=db_path,
        synthesis_status=synthesis_status,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a watchlist-driven daily report.")
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--symbols-path", type=Path, default=Path("config/symbols.yml"))
    parser.add_argument("--rss-feeds-path", type=Path, default=Path("config/rss_feeds.yml"))
    parser.add_argument(
        "--market-universe-path", type=Path, default=Path("config/market_universe.yml")
    )
    parser.add_argument("--providers-path", type=Path, default=Path("config/providers.yml"))
    parser.add_argument("--fixture-path", type=Path, default=None)
    parser.add_argument("--stooq-csv-dir", type=Path, default=None)
    parser.add_argument("--sec-submissions-dir", type=Path, default=None)
    parser.add_argument("--sec-companyfacts-dir", type=Path, default=None)
    parser.add_argument("--sec-lookback-days", type=int, default=30)
    parser.add_argument("--sec-forms", default="10-K,10-Q,8-K")
    parser.add_argument("--rss-xml-path", type=Path, action="append", default=[])
    parser.add_argument("--rss-url", action="append", default=[])
    parser.add_argument("--use-config-rss-feeds", action="store_true")
    parser.add_argument("--use-stooq-live", action="store_true")
    parser.add_argument("--use-sec-live", action="store_true")
    parser.add_argument("--use-live-data", action="store_true")
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    parser.add_argument("--calibration-manifest", type=Path, default=None)
    args = parser.parse_args()
    result = run_daily_report(
        watchlist_path=args.watchlist_path,
        symbols_path=args.symbols_path,
        rss_feeds_path=args.rss_feeds_path,
        market_universe_path=args.market_universe_path,
        providers_path=args.providers_path,
        fixture_path=args.fixture_path,
        stooq_csv_dir=args.stooq_csv_dir,
        sec_submissions_dir=args.sec_submissions_dir,
        sec_companyfacts_dir=args.sec_companyfacts_dir,
        sec_lookback_days=args.sec_lookback_days,
        sec_forms=_parse_forms(args.sec_forms),
        rss_xml_paths=args.rss_xml_path,
        rss_urls=args.rss_url,
        use_config_rss_feeds=args.use_config_rss_feeds,
        use_stooq_live=args.use_stooq_live,
        use_sec_live=args.use_sec_live,
        use_live_data=args.use_live_data,
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
        calibration_manifest_path=args.calibration_manifest,
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.html_path}")
    if result.synthesis_status:
        print(result.synthesis_status)


def _collect_stooq_live_items(watchlist: list[str]) -> list[object]:
    items = []
    for symbol in watchlist:
        try:
            items.append(collect_stooq_daily_item(symbol))
        except (OSError, TimeoutError, ValueError) as exc:
            print(f"Skipping Stooq live data for {symbol}: {exc}")
            try:
                items.append(collect_yahoo_daily_item(symbol))
                print(f"Using Yahoo market data fallback for {symbol}.")
            except (OSError, TimeoutError, ValueError) as fallback_exc:
                print(f"Skipping Yahoo market data fallback for {symbol}: {fallback_exc}")
    return items


def _collect_rss_url_items(
    url: str,
    watchlist: list[str],
    aliases_by_symbol: dict[str, tuple[str, ...]],
    *,
    feed_name: str | None = None,
    category: str = "news",
    conn: sqlite3.Connection | None = None,
) -> list[object]:
    try:
        return collect_rss_url_items(
            url,
            watchlist=watchlist,
            aliases_by_symbol=aliases_by_symbol,
            feed_name=feed_name,
            category=category,
            conn=conn,
        )
    except (OSError, TimeoutError, ValueError) as exc:
        print(f"Skipping unavailable RSS source {feed_name or url}: {exc}")
        return []


def _collect_sec_live_items(
    *,
    watchlist: list[str],
    symbol_config: SymbolConfig,
    lookback_days: int,
    report_date: str,
) -> tuple[list[object], list[str]]:
    items = []
    warnings = []
    for symbol in watchlist:
        cik = symbol_config.cik_by_symbol.get(symbol)
        if cik is None:
            warnings.append(f"SEC CIK missing for {symbol}.")
            continue
        try:
            result = collect_sec_live_result(
                symbol=symbol,
                cik=cik,
                forms=symbol_config.sec_forms_by_symbol.get(symbol, ("10-K", "10-Q", "8-K")),
                lookback_days=lookback_days,
                as_of_date=report_date,
                include_companyfacts=symbol_config.sec_companyfacts_by_symbol.get(symbol, True),
            )
            items.extend(result.items)
            warnings.extend(result.warnings)
        except SecConfigError as exc:
            warnings.append(f"SEC live data unavailable for {symbol}: {exc}")
    return items, warnings


def _parse_forms(value: str) -> tuple[str, ...]:
    forms = tuple(form.strip().upper() for form in value.split(",") if form.strip())
    return forms or ("10-K", "10-Q", "8-K")


def _add_latest_weekly_stances(
    payload: dict[str, object],
    weekly_payload: dict[str, object] | None,
) -> None:
    daily_rows = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    if weekly_payload is not None:
        try:
            validate_report_payload_for_email(
                weekly_payload,
                expected_report_type="weekly",
                expected_watchlist=[str(row.get("symbol", "")) for row in daily_rows],
            )
        except ReportReadinessError:
            weekly_payload = None
            warnings = payload.setdefault("warnings", [])
            if isinstance(warnings, list):
                warnings.append(
                    "Latest weekly report did not pass readiness; strategic context omitted."
                )
    weekly_rows = weekly_payload.get("tickers", []) if weekly_payload else []
    strategic = {str(row.get("symbol")): row for row in weekly_rows if isinstance(row, dict)}
    for row in daily_rows:
        weekly_row = strategic.get(str(row.get("symbol")))
        row["latest_weekly_stance"] = (
            str(weekly_row.get("quant_stance", weekly_row.get("stance", "watch")))
            if weekly_row
            else None
        )
        row["latest_weekly_signal_label"] = weekly_row.get("signal_label") if weekly_row else None
        row["latest_weekly_calibration_status"] = (
            (weekly_payload or {}).get("quant_calibration_status") if weekly_row else None
        )
        row["latest_weekly_report_date"] = (
            (weekly_payload or {}).get("report_date") if weekly_row else None
        )


if __name__ == "__main__":
    main()
