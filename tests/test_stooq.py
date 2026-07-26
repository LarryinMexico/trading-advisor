from pathlib import Path

from trading_advisor.collectors.stooq import (
    build_stooq_daily_url,
    load_stooq_csv_dir_items,
    parse_stooq_daily_csv,
    parse_stooq_daily_history,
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


def test_parse_stooq_daily_history_returns_every_valid_bar_sorted_by_date() -> None:
    csv_text = (
        "Date,Open,High,Low,Close,Volume\n"
        "2026-06-08,42.10,44.20,41.90,43.80,1234567\n"
        "2026-06-09,44.00,47.50,43.70,46.90,2345678\n"
        "2026-06-10,46.80,48.00,45.90,47.50,1987654\n"
    )

    bars = parse_stooq_daily_history("NBIS", csv_text, fetched_at="2026-06-11T08:00:00+08:00")

    assert [bar.date for bar in bars] == ["2026-06-08", "2026-06-09", "2026-06-10"]
    assert all(bar.symbol == "NBIS" for bar in bars)
    assert all(bar.provider == "stooq-backfill" for bar in bars)
    assert bars[0].close == 43.80
    assert bars[0].volume == 1234567
    assert bars[0].fetched_at == "2026-06-11T08:00:00+08:00"


def test_parse_stooq_daily_history_uses_custom_provider_tag() -> None:
    csv_text = "Date,Open,High,Low,Close,Volume\n2026-06-08,42.10,44.20,41.90,43.80,1234567\n"

    bars = parse_stooq_daily_history("NBIS", csv_text, provider="stooq-live")

    assert bars[0].provider == "stooq-live"


def test_parse_stooq_daily_history_skips_rows_with_missing_ohlc() -> None:
    csv_text = (
        "Date,Open,High,Low,Close,Volume\n"
        "2026-06-08,42.10,44.20,41.90,43.80,1234567\n"
        "2026-06-09,N/D,N/D,N/D,N/D,N/D\n"
        "2026-06-10,46.80,48.00,45.90,47.50,1987654\n"
    )

    bars = parse_stooq_daily_history("NBIS", csv_text)

    assert [bar.date for bar in bars] == ["2026-06-08", "2026-06-10"]


def test_parse_stooq_daily_history_tolerates_missing_volume_as_zero() -> None:
    csv_text = (
        "Date,Open,High,Low,Close,Volume\n"
        "2026-06-08,42.10,44.20,41.90,43.80,N/D\n"
        "2026-06-09,44.00,47.50,43.70,46.90,\n"
    )

    bars = parse_stooq_daily_history("NBIS", csv_text)

    assert [bar.date for bar in bars] == ["2026-06-08", "2026-06-09"]
    assert bars[0].volume == 0
    assert bars[0].close == 43.80
    assert bars[1].volume == 0
