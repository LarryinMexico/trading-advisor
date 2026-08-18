from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from trading_advisor.db import (
    connect_database,
    initialize_database,
    load_cached_finnhub_market_caps,
    load_latest_fundamental_snapshot,
    load_market_bars,
    load_provider_runs,
    upsert_fundamental_snapshots,
    upsert_market_bars,
    upsert_provider_run,
    upsert_source_items,
)
from trading_advisor.models import FundamentalSnapshot, MarketBar, ProviderRun, SourceItem
from trading_advisor.pipelines.weekly_report import _load_completed_market_bars

ROOT = Path(__file__).resolve().parents[1]


def test_market_bars_and_provider_health_round_trip(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    bar = MarketBar(
        symbol="SPY",
        date="2026-06-30",
        open=741.2,
        high=748.02,
        low=740.89,
        close=746.77,
        volume=49_944_582,
        provider="twelve-data",
        fetched_at="2026-07-01T08:00:00+08:00",
    )
    health = ProviderRun(
        run_id="2026-07-01-daily",
        provider="twelve-data",
        status="ok",
        requests_used=3,
        expected_count=20,
        succeeded_count=20,
        fallback_count=0,
        latest_data_at="2026-06-30",
        warning=None,
    )

    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_market_bars(conn, [bar])
        upsert_provider_run(conn, health)
        bars = load_market_bars(conn, symbol="SPY")
        runs = load_provider_runs(conn, run_id="2026-07-01-daily")

    assert bars == [bar]
    assert runs == [health]


def test_load_market_bars_prefers_live_providers_over_stooq_backfill(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    # Same symbol/date covered by three providers: live Twelve Data must win
    # over the historical Stooq backfill even though the backfill row is
    # stored separately (PRIMARY KEY includes provider, so both persist).
    overlapping_date = "2026-06-30"
    twelve_data_bar = MarketBar(
        symbol="SPY",
        date=overlapping_date,
        open=741.2,
        high=748.02,
        low=740.89,
        close=746.77,
        volume=49_944_582,
        provider="twelve-data",
        fetched_at="2026-07-01T08:00:00+08:00",
    )
    backfill_bar = MarketBar(
        symbol="SPY",
        date=overlapping_date,
        open=740.0,
        high=747.0,
        low=739.0,
        close=745.0,
        volume=48_000_000,
        provider="stooq-backfill",
        fetched_at="2026-07-01T08:00:00+08:00",
    )
    # A much older date only the backfill covers -- it must still surface,
    # since the whole point of the backfill is extending history.
    deep_history_bar = MarketBar(
        symbol="SPY",
        date="2015-01-05",
        open=200.0,
        high=201.0,
        low=199.0,
        close=200.5,
        volume=10_000_000,
        provider="stooq-backfill",
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_market_bars(conn, [twelve_data_bar, backfill_bar, deep_history_bar])
        bars = load_market_bars(conn, symbol="SPY")

    by_date = {bar.date: bar for bar in bars}
    assert by_date[overlapping_date].provider == "twelve-data"
    assert by_date[overlapping_date].close == 746.77
    assert by_date["2015-01-05"].provider == "stooq-backfill"


def test_weekly_sqlite_loader_excludes_incomplete_bar(tmp_path: Path) -> None:
    bars = [
        MarketBar("SPY", value, 100, 101, 99, 100, 1_000, "twelve-data", "2026-07-10")
        for value in ("2026-07-09", "2026-07-10")
    ]
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_market_bars(conn, bars)
        loaded = _load_completed_market_bars(
            conn,
            symbols=["SPY"],
            generated_at=datetime(2026, 7, 10, 10, 10, tzinfo=ZoneInfo("America/New_York")),
        )

    assert [bar.date for bar in loaded["SPY"]] == ["2026-07-09"]


def test_fundamental_snapshot_round_trip(tmp_path: Path) -> None:
    snapshot = FundamentalSnapshot(
        id="fundamental-msft-2026-03-31",
        symbol="MSFT",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0, "free_cash_flow_ttm": 20.0},
        source_item_id=None,
        created_at="2026-04-30T08:00:00+08:00",
        metric_provenance={
            "revenue_ttm": {
                "tag": "RevenueFromContractWithCustomerExcludingAssessedTax",
                "period_end": "2026-03-31",
                "unit": "USD",
            }
        },
        is_stale=True,
    )
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_fundamental_snapshots(conn, [snapshot])
        loaded = load_latest_fundamental_snapshot(conn, symbol="MSFT")

    assert loaded == snapshot


def test_fundamental_snapshots_append_point_in_time_versions(tmp_path: Path) -> None:
    first = FundamentalSnapshot(
        id="fundamental-msft-2026-03-31-asof-2026-07-01",
        symbol="MSFT",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0},
        source_item_id=None,
        created_at="2026-07-01T08:00:00+08:00",
        metric_provenance={},
    )
    second = FundamentalSnapshot(
        id="fundamental-msft-2026-03-31-asof-2026-07-02",
        symbol="MSFT",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 101.0},
        source_item_id=None,
        created_at="2026-07-02T08:00:00+08:00",
        metric_provenance={},
    )
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_fundamental_snapshots(conn, [first, second])
        count = conn.execute("SELECT COUNT(*) FROM fundamental_snapshot").fetchone()[0]
        loaded = load_latest_fundamental_snapshot(conn, symbol="MSFT")

    assert count == 2
    assert loaded == second


def test_latest_fundamental_snapshot_ignores_an_absurdly_old_period(tmp_path: Path) -> None:
    """JPM sat on a 2014 period for months because alignment kept failing.

    `ORDER BY period_end DESC` alone meant the loader resurrected the stale row on
    every run, so the ticker reported `stale` forever with no route back to
    `valid`. Past the annual bound this is absent data, not degraded data.
    """
    ancient = FundamentalSnapshot(
        id="fundamental-jpm-2014-09-30",
        symbol="JPM",
        period_end="2014-09-30",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0},
        source_item_id=None,
        created_at="2026-07-02T08:00:00+08:00",
        metric_provenance={},
    )
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_fundamental_snapshots(conn, [ancient])
        guarded = load_latest_fundamental_snapshot(
            conn,
            symbol="JPM",
            as_of_date="2026-08-08",
        )
        ungated = load_latest_fundamental_snapshot(conn, symbol="JPM")

    assert guarded is None
    assert ungated == ancient


def test_latest_fundamental_snapshot_keeps_a_recent_period_under_the_age_guard(
    tmp_path: Path,
) -> None:
    recent = FundamentalSnapshot(
        id="fundamental-msft-2026-03-31",
        symbol="MSFT",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_ttm": 100.0},
        source_item_id=None,
        created_at="2026-07-02T08:00:00+08:00",
        metric_provenance={},
    )
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_fundamental_snapshots(conn, [recent])
        loaded = load_latest_fundamental_snapshot(
            conn,
            symbol="MSFT",
            as_of_date="2026-08-08",
        )

    assert loaded == recent


def test_finnhub_market_cap_cache_respects_seven_day_ttl(tmp_path: Path) -> None:
    profile = SourceItem(
        id="finnhub-profile-msft-2026-07-01",
        source_type="fundamentals",
        provider="finnhub",
        external_id="profile:MSFT",
        url=None,
        title="MSFT company profile",
        published_at="2026-07-01",
        fetched_at="2026-07-01T08:00:00+08:00",
        summary="MSFT profile",
        symbols=("MSFT",),
        raw={"ticker": "MSFT", "market_cap_millions": 3_000_000.0},
    )
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_source_items(conn, [profile])
        fresh = load_cached_finnhub_market_caps(
            conn,
            symbols=["MSFT"],
            as_of_date="2026-07-07",
        )
        stale = load_cached_finnhub_market_caps(
            conn,
            symbols=["MSFT"],
            as_of_date="2026-07-10",
        )

    assert fresh == {"MSFT": 3_000_000.0}
    assert stale == {}
