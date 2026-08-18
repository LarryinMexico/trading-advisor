from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path
from sqlite3 import Connection
from zoneinfo import ZoneInfo

from trading_advisor.analytics.calibration import load_calibration_status
from trading_advisor.analytics.fundamental_validation import validate_fundamental_snapshot
from trading_advisor.analytics.market_session import filter_completed_daily_bars
from trading_advisor.collectors.live_data import refresh_fundamentals
from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    load_cached_finnhub_market_caps,
    load_latest_fundamental_snapshot,
    load_latest_report_payload,
    load_market_bars,
    load_source_items_for_window,
    upsert_fundamental_snapshots,
    upsert_provider_run,
    upsert_source_items,
)
from trading_advisor.llm.investment_synthesis import add_investment_synthesis_to_payload
from trading_advisor.llm.synthesis import add_synthesis_to_payload
from trading_advisor.models import FundamentalSnapshot, MarketBar, PipelineResult, SourceItem
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.evidence_first import build_evidence_first_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import repair_count_warning, synthesis_status_line
from trading_advisor.reports.weekly import add_weekly_comparison
from trading_advisor.settings import (
    SymbolConfig,
    load_env_file,
    load_market_universe_config,
    load_provider_config,
    load_symbol_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[3]


def run_weekly_report(
    *,
    watchlist_path: Path = Path("config/watchlist.yml"),
    providers_path: Path = Path("config/providers.yml"),
    symbols_path: Path = Path("config/symbols.yml"),
    market_universe_path: Path = Path("config/market_universe.yml"),
    output_dir: Path = Path("output"),
    db_path: Path = Path("data/app.db"),
    report_date: str | None = None,
    use_llm: bool = False,
    llm_provider: str | None = None,
    llm_model: str | None = None,
    calibration_manifest_path: Path | None = None,
    generated_at: datetime | None = None,
    refresh_stale_fundamentals: bool = False,
) -> PipelineResult:
    generated_at = generated_at or datetime.now(ZoneInfo("Asia/Taipei"))
    report_date = report_date or date.today().isoformat()
    window_end = date.fromisoformat(report_date)
    window_start = window_end - timedelta(days=6)
    load_env_file(Path(".env"))
    watchlist = load_watchlist(watchlist_path)
    symbols = load_symbol_config(symbols_path)
    market_universe = load_market_universe_config(market_universe_path)
    provider_config = load_provider_config(providers_path, allow_env_overrides=True)
    calibration_status = load_calibration_status(
        calibration_manifest_path,
        as_of_date=report_date,
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        items = load_source_items_for_window(
            conn,
            window_start=window_start.isoformat(),
            window_end=window_end.isoformat(),
        )
        previous_payload = load_latest_report_payload(
            conn,
            report_type="weekly",
            before_date=report_date,
        )
        all_symbols = list(dict.fromkeys([*watchlist.tickers, *market_universe.all_symbols]))
        bars_by_symbol = _load_completed_market_bars(
            conn,
            symbols=all_symbols,
            generated_at=generated_at,
        )
        fundamentals_by_symbol = {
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
        refresh_warnings: list[str] = []
        if refresh_stale_fundamentals:
            refresh_warnings = _refresh_unusable_fundamentals(
                conn,
                fundamentals_by_symbol=fundamentals_by_symbol,
                items=items,
                watchlist=watchlist.tickers,
                symbol_config=symbols,
                report_date=report_date,
            )
        if bars_by_symbol:
            payload = build_evidence_first_payload(
                items=items,
                bars_by_symbol=bars_by_symbol,
                fundamentals_by_symbol=fundamentals_by_symbol,
                watchlist=watchlist.tickers,
                symbol_config=symbols,
                universe=market_universe,
                report_type="weekly",
                report_date=report_date,
                generated_at=generated_at,
                calibration_status=calibration_status,
            )
        else:
            payload = build_watchlist_report_payload(
                items,
                watchlist=watchlist.tickers,
                report_type="weekly",
                report_date=report_date,
            )
        payload["window_start"] = window_start.isoformat()
        payload["window_end"] = window_end.isoformat()
        payload["evidence_first_required"] = True
        if refresh_warnings:
            payload["warnings"] = [*payload.get("warnings", []), *refresh_warnings]
        if not items:
            payload["warnings"] = [
                *payload.get("warnings", []),
                "No source items found for weekly window.",
            ]
        add_weekly_comparison(payload, previous_payload=previous_payload)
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
            report_type="weekly",
            report_date=report_date,
            generated_at=str(payload["generated_at"]),
            provider_json=render_json(payload["provider"]),
            content_md=markdown,
            content_html=html,
            json_payload=json_text,
        )

    stem = f"{report_date}-weekly-report"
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


def _refresh_unusable_fundamentals(
    conn: Connection,
    *,
    fundamentals_by_symbol: dict[str, FundamentalSnapshot],
    items: list[SourceItem],
    watchlist: list[str],
    symbol_config: SymbolConfig,
    report_date: str,
) -> list[str]:
    """Retry SEC fundamentals for watchlist symbols whose stored snapshot is unusable.

    Mutates ``fundamentals_by_symbol`` and ``items`` in place so the payload built
    afterwards sees the repaired data. Failures are reported as warnings rather
    than raised: the readiness gate still decides whether the result is good
    enough to email, and a refresh that cannot reach SEC should leave the run no
    worse off than before.
    """
    targets = [
        symbol
        for symbol in watchlist
        if str(symbol_config.asset_type_by_symbol.get(symbol, "equity")).lower() != "etf"
        and not validate_fundamental_snapshot(
            fundamentals_by_symbol.get(symbol),
            report_date=report_date,
        ).is_valid
    ]
    if not targets:
        return []
    try:
        result = refresh_fundamentals(
            targets,
            symbol_config=symbol_config,
            report_date=report_date,
            market_caps=load_cached_finnhub_market_caps(
                conn,
                symbols=targets,
                as_of_date=report_date,
            ),
        )
    except (OSError, ValueError) as exc:
        return [f"週報基本面補抓未執行：{type(exc).__name__}。"]
    fundamentals_by_symbol.update(result.fundamentals_by_symbol)
    if result.items:
        items.extend(result.items)
        upsert_source_items(conn, result.items)
    if result.fundamentals_by_symbol:
        upsert_fundamental_snapshots(conn, list(result.fundamentals_by_symbol.values()))
    upsert_provider_run(conn, result.health)
    repaired = sorted(
        symbol
        for symbol in targets
        if validate_fundamental_snapshot(
            fundamentals_by_symbol.get(symbol),
            report_date=report_date,
        ).is_valid
    )
    outstanding = sorted(set(targets) - set(repaired))
    warnings = [f"週報基本面補抓：嘗試 {len(targets)} 檔，修復 {len(repaired)} 檔。"]
    if outstanding:
        warnings.append("基本面仍不可用：" + "、".join(outstanding) + "。")
    return warnings


def _load_completed_market_bars(
    conn: Connection,
    *,
    symbols: list[str],
    generated_at: datetime,
) -> dict[str, list[MarketBar]]:
    return {
        symbol: completed
        for symbol in symbols
        if (bars := load_market_bars(conn, symbol=symbol))
        and (completed := filter_completed_daily_bars(bars, now=generated_at))
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a seven-day weekly report.")
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--providers-path", type=Path, default=Path("config/providers.yml"))
    parser.add_argument("--symbols-path", type=Path, default=Path("config/symbols.yml"))
    parser.add_argument(
        "--market-universe-path", type=Path, default=Path("config/market_universe.yml")
    )
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    parser.add_argument("--calibration-manifest", type=Path, default=None)
    parser.add_argument(
        "--refresh-stale-fundamentals",
        action="store_true",
        help=(
            "Re-fetch SEC fundamentals for watchlist symbols whose stored snapshot is "
            "missing, stale or invalid before building the report. Requires live SEC access."
        ),
    )
    args = parser.parse_args()
    result = run_weekly_report(
        watchlist_path=args.watchlist_path,
        providers_path=args.providers_path,
        symbols_path=args.symbols_path,
        market_universe_path=args.market_universe_path,
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
        calibration_manifest_path=args.calibration_manifest,
        refresh_stale_fundamentals=args.refresh_stale_fundamentals,
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.html_path}")
    if result.synthesis_status:
        print(result.synthesis_status)


if __name__ == "__main__":
    main()
