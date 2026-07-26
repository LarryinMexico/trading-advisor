from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from trading_advisor.db import connect_database, initialize_database
from trading_advisor.net.http_cache import cached_fetch, purge_expired

ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "db/schema.sql"


def test_fresh_fetch_populates_cache_and_is_not_marked_from_cache(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)

        result = cached_fetch(
            conn,
            provider="fred",
            cache_key="fred:DGS10",
            fetch=lambda: b"first-response",
            ttl_seconds=3600,
        )

        assert result.body == b"first-response"
        assert result.from_cache is False
        assert result.stale is False


def test_second_call_within_ttl_serves_from_cache_without_calling_fetch(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)
        calls = {"count": 0}

        def fetch() -> bytes:
            calls["count"] += 1
            return f"response-{calls['count']}".encode()

        first = cached_fetch(
            conn, provider="fred", cache_key="fred:DGS10", fetch=fetch, ttl_seconds=3600
        )
        second = cached_fetch(
            conn, provider="fred", cache_key="fred:DGS10", fetch=fetch, ttl_seconds=3600
        )

        assert calls["count"] == 1
        assert first.body == second.body == b"response-1"
        assert second.from_cache is True


def test_expired_entry_triggers_a_fresh_fetch(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)
        calls = {"count": 0}

        def fetch() -> bytes:
            calls["count"] += 1
            return f"response-{calls['count']}".encode()

        start = datetime(2026, 7, 1, tzinfo=UTC)
        cached_fetch(
            conn,
            provider="fred",
            cache_key="fred:DGS10",
            fetch=fetch,
            ttl_seconds=60,
            now=start,
        )
        later = cached_fetch(
            conn,
            provider="fred",
            cache_key="fred:DGS10",
            fetch=fetch,
            ttl_seconds=60,
            now=start + timedelta(seconds=120),
        )

        assert calls["count"] == 2
        assert later.body == b"response-2"
        assert later.from_cache is False


def test_fetch_failure_serves_stale_cache_within_stale_window(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)
        start = datetime(2026, 7, 1, tzinfo=UTC)
        cached_fetch(
            conn,
            provider="finnhub",
            cache_key="finnhub:news:AAPL",
            fetch=lambda: b"stale-but-usable",
            ttl_seconds=60,
            now=start,
        )

        def failing_fetch() -> bytes:
            raise ConnectionError("provider is down")

        result = cached_fetch(
            conn,
            provider="finnhub",
            cache_key="finnhub:news:AAPL",
            fetch=failing_fetch,
            ttl_seconds=60,
            stale_max_age_seconds=300,
            now=start + timedelta(seconds=200),
        )

        assert result.body == b"stale-but-usable"
        assert result.from_cache is True
        assert result.stale is True


def test_fetch_failure_beyond_stale_window_propagates(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)
        start = datetime(2026, 7, 1, tzinfo=UTC)
        cached_fetch(
            conn,
            provider="finnhub",
            cache_key="finnhub:news:AAPL",
            fetch=lambda: b"too-old-to-serve",
            ttl_seconds=60,
            now=start,
        )

        def failing_fetch() -> bytes:
            raise ConnectionError("provider is down")

        with pytest.raises(ConnectionError):
            cached_fetch(
                conn,
                provider="finnhub",
                cache_key="finnhub:news:AAPL",
                fetch=failing_fetch,
                ttl_seconds=60,
                stale_max_age_seconds=100,
                now=start + timedelta(seconds=200),
            )


def test_fetch_failure_without_any_cache_entry_propagates(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)

        def failing_fetch() -> bytes:
            raise ConnectionError("provider is down")

        with pytest.raises(ConnectionError):
            cached_fetch(
                conn,
                provider="finnhub",
                cache_key="finnhub:news:MSFT",
                fetch=failing_fetch,
                ttl_seconds=60,
            )


def test_conn_none_disables_caching_entirely(tmp_path: Path) -> None:
    calls = {"count": 0}

    def fetch() -> bytes:
        calls["count"] += 1
        return b"always-fresh"

    cached_fetch(None, provider="fred", cache_key="fred:DGS10", fetch=fetch, ttl_seconds=3600)
    cached_fetch(None, provider="fred", cache_key="fred:DGS10", fetch=fetch, ttl_seconds=3600)

    assert calls["count"] == 2


def test_purge_expired_removes_only_old_rows(tmp_path: Path) -> None:
    with connect_database(tmp_path / "app.db") as conn:
        initialize_database(conn, SCHEMA_PATH)
        start = datetime(2026, 7, 1, tzinfo=UTC)
        cached_fetch(
            conn,
            provider="fred",
            cache_key="fred:old",
            fetch=lambda: b"old",
            ttl_seconds=60,
            now=start,
        )
        cached_fetch(
            conn,
            provider="fred",
            cache_key="fred:new",
            fetch=lambda: b"new",
            ttl_seconds=60,
            now=start + timedelta(days=10),
        )

        deleted = purge_expired(
            conn,
            max_age_seconds=int(timedelta(days=5).total_seconds()),
            now=start + timedelta(days=10),
        )

        assert deleted == 1
        remaining = conn.execute("SELECT cache_key FROM http_cache").fetchall()
        assert [row["cache_key"] for row in remaining] == ["fred:new"]
