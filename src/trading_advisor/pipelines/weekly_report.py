from __future__ import annotations

import argparse
from datetime import date, timedelta
from pathlib import Path

from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    load_latest_report_payload,
    load_source_items_for_window,
)
from trading_advisor.llm.synthesis import add_synthesis_to_payload
from trading_advisor.models import PipelineResult
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import synthesis_status_line
from trading_advisor.reports.weekly import add_weekly_comparison
from trading_advisor.settings import (
    load_env_file,
    load_provider_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[3]


def run_weekly_report(
    *,
    watchlist_path: Path = Path("config/watchlist.yml"),
    providers_path: Path = Path("config/providers.yml"),
    output_dir: Path = Path("output"),
    db_path: Path = Path("data/app.db"),
    report_date: str | None = None,
    use_llm: bool = False,
    llm_provider: str | None = None,
    llm_model: str | None = None,
) -> PipelineResult:
    report_date = report_date or date.today().isoformat()
    window_end = date.fromisoformat(report_date)
    window_start = window_end - timedelta(days=6)
    load_env_file(Path(".env"))
    watchlist = load_watchlist(watchlist_path)
    provider_config = load_provider_config(providers_path, allow_env_overrides=True)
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
        payload = build_watchlist_report_payload(
            items,
            watchlist=watchlist.tickers,
            report_type="weekly",
            report_date=report_date,
        )
        payload["window_start"] = window_start.isoformat()
        payload["window_end"] = window_end.isoformat()
        if not items:
            payload["warnings"] = [
                *payload.get("warnings", []),
                "No source items found for weekly window.",
            ]
        add_weekly_comparison(payload, previous_payload=previous_payload)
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


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a seven-day weekly report.")
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--providers-path", type=Path, default=Path("config/providers.yml"))
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    parser.add_argument("--use-llm", action="store_true")
    parser.add_argument("--llm-provider", default=None)
    parser.add_argument("--llm-model", default=None)
    args = parser.parse_args()
    result = run_weekly_report(
        watchlist_path=args.watchlist_path,
        providers_path=args.providers_path,
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
        use_llm=args.use_llm,
        llm_provider=args.llm_provider,
        llm_model=args.llm_model,
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.html_path}")
    if result.synthesis_status:
        print(result.synthesis_status)


if __name__ == "__main__":
    main()
