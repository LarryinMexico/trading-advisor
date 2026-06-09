from pathlib import Path

from trading_advisor.collectors.stooq import (
    build_stooq_daily_url,
    load_stooq_csv_dir_items,
    parse_stooq_daily_csv,
    stooq_symbol,
)

ROOT = Path(__file__).resolve().parents[1]


def test_stooq_symbol_and_daily_url_use_us_suffix() -> None:
    assert stooq_symbol("NBIS") == "nbis.us"
    assert build_stooq_daily_url("CRWV") == "https://stooq.com/q/d/l/?s=crwv.us&i=d"


def test_parse_stooq_daily_csv_creates_market_source_item() -> None:
    csv_text = (ROOT / "tests/fixtures/stooq/nbis.csv").read_text()

    item = parse_stooq_daily_csv("NBIS", csv_text, fetched_at="2026-06-09T22:00:00+08:00")

    assert item.id == "stooq-nbis-2026-06-09"
    assert item.source_type == "market"
    assert item.provider == "stooq"
    assert item.symbols == ("NBIS",)
    assert item.external_id == "nbis.us"
    assert item.url == "https://stooq.com/q/d/l/?s=nbis.us&i=d"
    assert "closed at 46.90" in item.summary
    assert "up 7.08%" in item.summary


def test_load_stooq_csv_dir_items_loads_only_available_watchlist_files() -> None:
    items = load_stooq_csv_dir_items(
        ["NBIS", "CRWV"],
        ROOT / "tests/fixtures/stooq",
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    assert [item.id for item in items] == ["stooq-nbis-2026-06-09"]
