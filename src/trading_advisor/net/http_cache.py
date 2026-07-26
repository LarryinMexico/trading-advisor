"""SQLite-backed HTTP response cache shared by every network collector.

Generalizes the ad hoc 7-day SEC companyfacts snapshot cache into a single
reusable pattern: cache raw response bytes for `ttl_seconds`, and if a live
fetch fails, serve a still-reasonably-fresh ("stale") cached copy instead of
failing the whole collection step outright. Callers see the failure only if
there is no usable cache entry at all.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


@dataclass(frozen=True)
class CachedFetchResult:
    body: bytes
    from_cache: bool
    stale: bool


def cached_fetch(
    conn: sqlite3.Connection | None,
    *,
    provider: str,
    cache_key: str,
    fetch: Callable[[], bytes],
    ttl_seconds: int,
    stale_max_age_seconds: int | None = None,
    now: datetime | None = None,
) -> CachedFetchResult:
    """Fetch `cache_key`, caching the raw bytes returned by `fetch` in SQLite.

    `cache_key` must already exclude secrets (API keys, tokens): callers build
    it from provider + logical request parameters, never from a raw URL that
    may carry a key in the query string.

    Behavior:
    - Fresh cache hit (age <= ttl_seconds): returned without calling `fetch`.
    - Cache miss or expired entry: `fetch()` is called; on success the cache
      is repopulated.
    - `fetch()` raises and a cache entry exists younger than
      `stale_max_age_seconds` (default `3 * ttl_seconds`): that stale entry is
      served with `stale=True` instead of propagating the failure.
    - `fetch()` raises and no usable cache entry exists: the exception
      propagates unchanged.

    `conn=None` disables caching entirely: every call goes straight to `fetch`.
    """
    current = now or datetime.now(UTC)
    stale_limit = ttl_seconds * 3 if stale_max_age_seconds is None else stale_max_age_seconds
    row = _load_row(conn, cache_key) if conn is not None else None
    if row is not None:
        age = (current - _parse_iso(row["fetched_at"])).total_seconds()
        if age <= row["ttl_seconds"]:
            return CachedFetchResult(body=row["body"], from_cache=True, stale=False)
    try:
        body = fetch()
    except Exception:
        if row is not None:
            age = (current - _parse_iso(row["fetched_at"])).total_seconds()
            if age <= stale_limit:
                return CachedFetchResult(body=row["body"], from_cache=True, stale=True)
        raise
    if conn is not None:
        _store_row(
            conn,
            cache_key=cache_key,
            provider=provider,
            fetched_at=current,
            ttl_seconds=ttl_seconds,
            body=body,
        )
    return CachedFetchResult(body=body, from_cache=False, stale=False)


def purge_expired(
    conn: sqlite3.Connection,
    *,
    max_age_seconds: int,
    now: datetime | None = None,
) -> int:
    """Delete cache rows older than `max_age_seconds`. Returns rows deleted."""
    current = now or datetime.now(UTC)
    cutoff = (current - timedelta(seconds=max_age_seconds)).isoformat()
    cursor = conn.execute("DELETE FROM http_cache WHERE fetched_at < ?", (cutoff,))
    conn.commit()
    return cursor.rowcount


def _load_row(conn: sqlite3.Connection, cache_key: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT fetched_at, ttl_seconds, body FROM http_cache WHERE cache_key = ?",
        (cache_key,),
    ).fetchone()


def _store_row(
    conn: sqlite3.Connection,
    *,
    cache_key: str,
    provider: str,
    fetched_at: datetime,
    ttl_seconds: int,
    body: bytes,
) -> None:
    conn.execute(
        """
        INSERT INTO http_cache (cache_key, provider, fetched_at, ttl_seconds, status_code, body)
        VALUES (?, ?, ?, ?, 200, ?)
        ON CONFLICT(cache_key) DO UPDATE SET
          provider = excluded.provider,
          fetched_at = excluded.fetched_at,
          ttl_seconds = excluded.ttl_seconds,
          status_code = excluded.status_code,
          body = excluded.body
        """,
        (cache_key, provider, fetched_at.isoformat(), ttl_seconds, body),
    )
    conn.commit()


def _parse_iso(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
