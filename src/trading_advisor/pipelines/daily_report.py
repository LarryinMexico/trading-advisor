from __future__ import annotations

import argparse
from datetime import date
from importlib.resources import files
from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.collectors.stooq import collect_stooq_daily_item, load_stooq_csv_dir_items
from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    upsert_source_items,
)
from trading_advisor.memory.retrieval import index_source_items
from trading_advisor.models import PipelineResult
from trading_advisor.reports.builder import build_watchlist_report_payload
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.settings import load_watchlist

ROOT = Path(__file__).resolve().parents[3]


def run_daily_report(
    *,
    watchlist_path: Path = Path("config/watchlist.yml"),
    fixture_path: Path | None = None,
    stooq_csv_dir: Path | None = None,
    use_stooq_live: bool = False,
    output_dir: Path = Path("output"),
    db_path: Path = Path("data/app.db"),
    report_date: str | None = None,
) -> PipelineResult:
    fixture_path = fixture_path or _default_fixture_path()
    report_date = report_date or date.today().isoformat()
    schema_path = ROOT / "db/schema.sql"
    watchlist = load_watchlist(watchlist_path)
    if not watchlist.tickers:
        raise ValueError("config/watchlist.yml must contain at least one ticker")

    items = load_fixture_source_items(fixture_path)
    if stooq_csv_dir is not None:
        items.extend(load_stooq_csv_dir_items(watchlist.tickers, stooq_csv_dir))
    if use_stooq_live:
        items.extend(_collect_stooq_live_items(watchlist.tickers))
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
    markdown_path = output_dir / f"{stem}.md"
    html_path = output_dir / f"{stem}.html"
    json_path.write_text(json_text)
    markdown_path.write_text(markdown)
    html_path.write_text(html)
    return PipelineResult(
        json_path=json_path,
        markdown_path=markdown_path,
        html_path=html_path,
        db_path=db_path,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate a watchlist-driven daily report.")
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--fixture-path", type=Path, default=None)
    parser.add_argument("--stooq-csv-dir", type=Path, default=None)
    parser.add_argument("--use-stooq-live", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("output"))
    parser.add_argument("--db-path", type=Path, default=Path("data/app.db"))
    parser.add_argument("--report-date", default=None)
    args = parser.parse_args()
    result = run_daily_report(
        watchlist_path=args.watchlist_path,
        fixture_path=args.fixture_path,
        stooq_csv_dir=args.stooq_csv_dir,
        use_stooq_live=args.use_stooq_live,
        output_dir=args.output_dir,
        db_path=args.db_path,
        report_date=args.report_date,
    )
    print(f"Wrote {result.json_path}")
    print(f"Wrote {result.markdown_path}")
    print(f"Wrote {result.html_path}")


def _default_fixture_path() -> Path:
    return Path(files("trading_advisor.fixtures").joinpath("sample_source_items.json"))


def _collect_stooq_live_items(watchlist: list[str]) -> list[object]:
    items = []
    for symbol in watchlist:
        try:
            items.append(collect_stooq_daily_item(symbol))
        except (OSError, TimeoutError, ValueError) as exc:
            print(f"Skipping Stooq live data for {symbol}: {exc}")
    return items


if __name__ == "__main__":
    main()
