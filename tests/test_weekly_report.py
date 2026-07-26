import json
from pathlib import Path

from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    upsert_source_items,
)
from trading_advisor.models import SourceItem
from trading_advisor.pipelines.weekly_report import run_weekly_report
from trading_advisor.reports.weekly import add_weekly_comparison

ROOT = Path(__file__).resolve().parents[1]


def test_add_weekly_comparison_classifies_stance_changes() -> None:
    payload = {
        "market_overview": {"regime": "risk-on"},
        "tickers": [
            {
                "symbol": "AAPL",
                "stance": "buy",
                "score": 30.0,
                "fundamentals": {"revenue_yoy_pct": 12.0},
            },
            {"symbol": "MSFT", "stance": "hold"},
            {"symbol": "TSLA", "stance": "sell"},
            {"symbol": "NVDA", "stance": "watch"},
            {"symbol": "CRWV", "stance": "buy"},
        ],
    }
    previous = {
        "market_overview": {"regime": "neutral"},
        "tickers": [
            {
                "symbol": "AAPL",
                "stance": "buy",
                "score": 20.0,
                "fundamentals": {"revenue_yoy_pct": 8.0},
            },
            {"symbol": "MSFT", "stance": "watch"},
            {"symbol": "TSLA", "stance": "hold"},
            {"symbol": "NVDA", "stance": "unknown"},
        ],
    }

    add_weekly_comparison(payload, previous_payload=previous)

    rows = {row["symbol"]: row for row in payload["tickers"]}
    assert rows["AAPL"]["stance_change"] == "unchanged"
    assert rows["MSFT"]["stance_change"] == "upgraded"
    assert rows["TSLA"]["stance_change"] == "downgraded"
    assert rows["NVDA"]["stance_change"] == "changed"
    assert rows["CRWV"]["stance_change"] == "new"
    assert rows["AAPL"]["score_change"] == 10.0
    assert rows["AAPL"]["fundamental_changes"] == {"revenue_yoy_pct": 4.0}
    assert payload["market_overview"]["previous_regime"] == "neutral"
    assert payload["market_overview"]["regime_change"] == "changed"


def test_first_weekly_report_reads_recent_db_items_and_writes_json_html(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_source_items(
            conn,
            [
                _item("recent-msft", "2026-06-24", "MSFT", "Microsoft demand remained firm."),
                _item("old-msft", "2026-06-18", "MSFT", "Old Microsoft evidence."),
            ],
        )

    result = run_weekly_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        providers_path=ROOT / "config/providers.yml",
        output_dir=tmp_path,
        db_path=db_path,
        report_date="2026-06-25",
    )

    payload = json.loads(result.json_path.read_text())
    html = result.html_path.read_text()
    msft = next(row for row in payload["tickers"] if row["symbol"] == "MSFT")

    assert payload["report_type"] == "weekly"
    assert payload["window_start"] == "2026-06-19"
    assert payload["window_end"] == "2026-06-25"
    assert msft["source_ids"] == ["recent-msft"]
    assert msft["previous_stance"] is None
    assert msft["stance_change"] == "new"
    assert "2026-06-19 to 2026-06-25" in html
    assert "Previous" in html
    assert not (tmp_path / "2026-06-25-weekly-report.md").exists()


def test_weekly_report_compares_previous_weekly_payload(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_source_items(
            conn,
            [_item("recent-msft", "2026-06-24", "MSFT", "Microsoft demand remained firm.")],
        )
        previous = {
            "report_type": "weekly",
            "report_date": "2026-06-18",
            "tickers": [{"symbol": "MSFT", "stance": "watch"}],
        }
        insert_report(
            conn,
            report_type="weekly",
            report_date="2026-06-18",
            generated_at="2026-06-18T00:00:00+08:00",
            provider_json="{}",
            content_md="",
            content_html="",
            json_payload=json.dumps(previous),
        )

    result = run_weekly_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        providers_path=ROOT / "config/providers.yml",
        output_dir=tmp_path,
        db_path=db_path,
        report_date="2026-06-25",
    )
    payload = json.loads(result.json_path.read_text())
    msft = next(row for row in payload["tickers"] if row["symbol"] == "MSFT")

    # No market bars are available in this DB-only fixture, so the degraded
    # fallback payload applies. Even though the source text ("demand remained
    # firm") reads as positive, there is no deterministic quant score behind
    # it, so the stance must stay watch rather than being inferred from text.
    assert msft["previous_stance"] == "watch"
    assert msft["stance"] == "watch"
    assert msft["stance_change"] == "unchanged"
    assert msft["degraded_reason"]


def test_empty_database_still_generates_weekly_report_with_warning(tmp_path: Path) -> None:
    result = run_weekly_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        providers_path=ROOT / "config/providers.yml",
        output_dir=tmp_path,
        db_path=tmp_path / "empty.db",
        report_date="2026-06-25",
    )

    payload = json.loads(result.json_path.read_text())

    assert payload["tickers"]
    assert "No source items found for weekly window." in payload["warnings"]


def _item(
    item_id: str,
    published_at: str,
    symbol: str,
    summary: str,
) -> SourceItem:
    return SourceItem(
        id=item_id,
        source_type="news",
        provider="fixture",
        external_id=item_id,
        url=f"https://example.test/{item_id}",
        title=item_id,
        published_at=published_at,
        fetched_at="2026-06-25T08:00:00+08:00",
        summary=summary,
        symbols=(symbol,),
        raw={"id": item_id},
    )
