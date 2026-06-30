from __future__ import annotations

import argparse
from datetime import date
from importlib.resources import files
from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.collectors.rss import collect_rss_url_items, load_rss_xml_path_items
from trading_advisor.collectors.sec import (
    SecConfigError,
    collect_sec_live_items,
    load_sec_fixture_dir_items,
)
from trading_advisor.collectors.stooq import collect_stooq_daily_item, load_stooq_csv_dir_items
from trading_advisor.collectors.yahoo import collect_yahoo_daily_item
from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    upsert_source_items,
)
from trading_advisor.llm.synthesis import add_synthesis_to_payload
from trading_advisor.memory.retrieval import index_source_items
from trading_advisor.models import PipelineResult
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import synthesis_status_line
from trading_advisor.settings import (
    load_env_file,
    load_provider_config,
    load_rss_feed_config,
    load_symbol_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[3]


def run_daily_report(
    *,
    watchlist_path: Path = Path("config/watchlist.yml"),
    symbols_path: Path = Path("config/symbols.yml"),
    rss_feeds_path: Path = Path("config/rss_feeds.yml"),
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
    use_llm: bool = False,
    llm_provider: str | None = None,
    llm_model: str | None = None,
    output_dir: Path = Path("output"),
    db_path: Path = Path("data/app.db"),
    report_date: str | None = None,
) -> PipelineResult:
    fixture_path = fixture_path or _default_fixture_path()
    report_date = report_date or date.today().isoformat()
    schema_path = ROOT / "db/schema.sql"
    load_env_file(Path(".env"))
    watchlist = load_watchlist(watchlist_path)
    symbols = load_symbol_config(symbols_path)
    rss_feeds = load_rss_feed_config(rss_feeds_path)
    provider_config = load_provider_config(providers_path, allow_env_overrides=True)
    if not watchlist.tickers:
        raise ValueError("config/watchlist.yml must contain at least one ticker")

    items = load_fixture_source_items(fixture_path)
    report_warnings: list[str] = []
    if stooq_csv_dir is not None:
        items.extend(load_stooq_csv_dir_items(watchlist.tickers, stooq_csv_dir))
    if sec_submissions_dir is not None or sec_companyfacts_dir is not None:
        missing_cik_symbols = [
            symbol for symbol in watchlist.tickers if symbol not in symbols.cik_by_symbol
        ]
        report_warnings.extend(f"SEC CIK missing for {symbol}." for symbol in missing_cik_symbols)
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
        [feed for feed in rss_feeds.feeds if feed.enabled] if use_config_rss_feeds else []
    )
    for feed in configured_feeds:
        items.extend(
            _collect_rss_url_items(
                feed.url,
                watchlist.tickers,
                symbols.aliases_by_symbol,
                feed_name=feed.name,
                category=feed.category,
            )
        )
    for rss_url in rss_urls or []:
        items.extend(_collect_rss_url_items(rss_url, watchlist.tickers, symbols.aliases_by_symbol))
    if use_stooq_live:
        items.extend(_collect_stooq_live_items(watchlist.tickers))
    if use_sec_live:
        sec_items, sec_warnings = _collect_sec_live_items(
            watchlist=watchlist.tickers,
            cik_by_symbol=symbols.cik_by_symbol,
            forms=sec_forms,
            lookback_days=sec_lookback_days,
            report_date=report_date,
        )
        items.extend(sec_items)
        report_warnings.extend(sec_warnings)
    output_dir.mkdir(parents=True, exist_ok=True)

    with connect_database(db_path) as conn:
        initialize_database(conn, schema_path)
        upsert_source_items(conn, items)
        index_source_items(conn, items)
        payload = build_watchlist_report_payload(
            items,
            watchlist=watchlist.tickers,
            report_type="daily",
            report_date=report_date,
        )
        payload["warnings"] = [*payload.get("warnings", []), *report_warnings]
        add_synthesis_to_payload(
            payload,
            provider_config=provider_config,
            use_live_llm=use_llm,
            provider_name=llm_provider,
            model=llm_model,
        )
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
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    args = parser.parse_args()
    result = run_daily_report(
        watchlist_path=args.watchlist_path,
        symbols_path=args.symbols_path,
        rss_feeds_path=args.rss_feeds_path,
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
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.html_path}")
    if result.synthesis_status:
        print(result.synthesis_status)


def _default_fixture_path() -> Path:
    return Path(files("trading_advisor.fixtures").joinpath("sample_source_items.json"))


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
) -> list[object]:
    try:
        return collect_rss_url_items(
            url,
            watchlist=watchlist,
            aliases_by_symbol=aliases_by_symbol,
            feed_name=feed_name,
            category=category,
        )
    except (OSError, TimeoutError, ValueError) as exc:
        print(f"Skipping RSS live data for {url}: {exc}")
        return []


def _collect_sec_live_items(
    *,
    watchlist: list[str],
    cik_by_symbol: dict[str, str],
    forms: tuple[str, ...],
    lookback_days: int,
    report_date: str,
) -> tuple[list[object], list[str]]:
    items = []
    warnings = []
    for symbol in watchlist:
        cik = cik_by_symbol.get(symbol)
        if cik is None:
            warnings.append(f"SEC CIK missing for {symbol}.")
            continue
        try:
            items.extend(
                collect_sec_live_items(
                    symbol=symbol,
                    cik=cik,
                    forms=forms,
                    lookback_days=lookback_days,
                    as_of_date=report_date,
                )
            )
        except SecConfigError as exc:
            warnings.append(f"Skipping SEC live data for {symbol}: {exc}")
    return items, warnings


def _parse_forms(value: str) -> tuple[str, ...]:
    forms = tuple(form.strip().upper() for form in value.split(",") if form.strip())
    return forms or ("10-K", "10-Q", "8-K")


if __name__ == "__main__":
    main()
