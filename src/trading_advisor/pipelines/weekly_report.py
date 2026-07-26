from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
from pathlib import Path
from sqlite3 import Connection
from zoneinfo import ZoneInfo

from trading_advisor.analytics.calibration import load_calibration_status
from trading_advisor.analytics.market_session import filter_completed_daily_bars
from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    load_latest_fundamental_snapshot,
    load_latest_report_payload,
    load_market_bars,
    load_source_items_for_window,
)
from trading_advisor.llm.investment_synthesis import add_investment_synthesis_to_payload
from trading_advisor.llm.synthesis import add_synthesis_to_payload
from trading_advisor.models import MarketBar, PipelineResult
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.evidence_first import build_evidence_first_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import repair_count_warning, synthesis_status_line
from trading_advisor.reports.weekly import add_weekly_comparison
from trading_advisor.settings import (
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
            if (snapshot := load_latest_fundamental_snapshot(conn, symbol=symbol)) is not None
        }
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
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.html_path}")
    if result.synthesis_status:
        print(result.synthesis_status)


if __name__ == "__main__":
    main()
