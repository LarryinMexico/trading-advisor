import json
from pathlib import Path

from trading_advisor.db import (
    connect_database,
    initialize_database,
    insert_report,
    load_latest_report_payload,
    load_source_items_for_window,
    upsert_source_items,
)
from trading_advisor.models import SourceItem

ROOT = Path(__file__).resolve().parents[1]


def _item(item_id: str, published_at: str, symbol: str = "MSFT") -> SourceItem:
    return SourceItem(
        id=item_id,
        source_type="news",
        provider="fixture",
        external_id=item_id,
        url=f"https://example.test/{item_id}",
        title=item_id,
        published_at=published_at,
        fetched_at="2026-06-25T08:00:00+08:00",
        summary=f"{symbol} evidence {item_id}",
        symbols=(symbol,),
        raw={"id": item_id},
    )


def test_load_source_items_for_seven_day_window_excludes_old_and_future(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_source_items(
            conn,
            [
                _item("inside-start", "2026-06-19"),
                _item("inside-timezone", "2026-06-24T23:30:00-04:00"),
                _item("inside-end", "2026-06-25T18:00:00Z"),
                _item("too-old", "2026-06-18T23:59:59Z"),
                _item("future", "2026-06-26T00:00:00Z"),
            ],
        )

    with connect_database(db_path) as conn:
        items = load_source_items_for_window(
            conn,
            window_start="2026-06-19",
            window_end="2026-06-25",
        )

    assert [item.id for item in items] == [
        "inside-start",
        "inside-timezone",
        "inside-end",
    ]
    assert items[0].symbols == ("MSFT",)
    assert items[0].raw == {"id": "inside-start"}


def test_load_latest_report_payload_returns_previous_weekly_only(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        for report_type, report_date in [
            ("weekly", "2026-06-11"),
            ("daily", "2026-06-20"),
            ("weekly", "2026-06-18"),
            ("weekly", "2026-06-25"),
        ]:
            payload = {"report_type": report_type, "report_date": report_date, "tickers": []}
            insert_report(
                conn,
                report_type=report_type,
                report_date=report_date,
                generated_at=f"{report_date}T00:00:00+08:00",
                provider_json="{}",
                content_md="",
                content_html="",
                json_payload=json.dumps(payload),
            )

    with connect_database(db_path) as conn:
        payload = load_latest_report_payload(
            conn,
            report_type="weekly",
            before_date="2026-06-25",
        )

    assert payload is not None
    assert payload["report_date"] == "2026-06-18"
