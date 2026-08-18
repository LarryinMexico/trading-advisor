from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from trading_advisor.models import FundamentalSnapshot, MarketBar, ProviderRun, SourceItem

# Matches the annual bound in analytics/fundamental_validation.py: a snapshot whose
# period_end predates this is beyond any legitimate reporting lag, so it is treated
# as absent rather than merely stale.
MAX_SNAPSHOT_PERIOD_AGE_DAYS = 550


@contextmanager
def connect_database(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        yield conn
        conn.commit()
    finally:
        conn.close()


def initialize_database(conn: sqlite3.Connection, schema_path: Path) -> None:
    conn.executescript(schema_path.read_text())
    _ensure_column(
        conn,
        table="fundamental_snapshot",
        column="metric_provenance_json",
        definition="TEXT NOT NULL DEFAULT '{}'",
    )
    _ensure_column(
        conn,
        table="fundamental_snapshot",
        column="is_stale",
        definition="INTEGER NOT NULL DEFAULT 0",
    )


def _ensure_column(
    conn: sqlite3.Connection,
    *,
    table: str,
    column: str,
    definition: str,
) -> None:
    columns = {str(row[1]) for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def upsert_source_items(conn: sqlite3.Connection, items: list[SourceItem]) -> None:
    for item in items:
        conn.execute(
            """
            INSERT INTO source_item (
              id, source_type, provider, external_id, url, title,
              published_at, fetched_at, summary, raw_json
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
              source_type = excluded.source_type,
              provider = excluded.provider,
              external_id = excluded.external_id,
              url = excluded.url,
              title = excluded.title,
              published_at = excluded.published_at,
              fetched_at = excluded.fetched_at,
              summary = excluded.summary,
              raw_json = excluded.raw_json
            """,
            (
                item.id,
                item.source_type,
                item.provider,
                item.external_id,
                item.url,
                item.title,
                item.published_at,
                item.fetched_at,
                item.summary,
                json.dumps(item.raw, sort_keys=True),
            ),
        )
        conn.execute("DELETE FROM source_item_symbol WHERE source_item_id = ?", (item.id,))
        conn.executemany(
            "INSERT INTO source_item_symbol (source_item_id, symbol) VALUES (?, ?)",
            [(item.id, symbol) for symbol in item.symbols],
        )


def insert_report(
    conn: sqlite3.Connection,
    *,
    report_type: str,
    report_date: str,
    generated_at: str,
    provider_json: str,
    content_md: str,
    content_html: str,
    json_payload: str,
) -> None:
    conn.execute(
        """
        INSERT INTO report (
          report_type, report_date, generated_at, provider_json,
          content_md, content_html, json_payload
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(report_type, report_date) DO UPDATE SET
          generated_at = excluded.generated_at,
          provider_json = excluded.provider_json,
          content_md = excluded.content_md,
          content_html = excluded.content_html,
          json_payload = excluded.json_payload
        """,
        (
            report_type,
            report_date,
            generated_at,
            provider_json,
            content_md,
            content_html,
            json_payload,
        ),
    )


def upsert_market_bars(conn: sqlite3.Connection, bars: list[MarketBar]) -> None:
    conn.executemany(
        """
        INSERT INTO market_bar (
          symbol, bar_date, open, high, low, close, volume, provider, fetched_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(symbol, bar_date, provider) DO UPDATE SET
          open = excluded.open,
          high = excluded.high,
          low = excluded.low,
          close = excluded.close,
          volume = excluded.volume,
          fetched_at = excluded.fetched_at
        """,
        [
            (
                bar.symbol,
                bar.date,
                bar.open,
                bar.high,
                bar.low,
                bar.close,
                bar.volume,
                bar.provider,
                bar.fetched_at,
            )
            for bar in bars
        ],
    )


def load_market_bars(conn: sqlite3.Connection, *, symbol: str) -> list[MarketBar]:
    rows = conn.execute(
        """
        SELECT symbol, bar_date, open, high, low, close, volume, provider, fetched_at
        FROM market_bar
        WHERE symbol = ?
        ORDER BY bar_date
        """,
        (symbol.strip().upper(),),
    ).fetchall()
    bars = [
        MarketBar(
            symbol=row["symbol"],
            date=row["bar_date"],
            open=float(row["open"]),
            high=float(row["high"]),
            low=float(row["low"]),
            close=float(row["close"]),
            volume=int(row["volume"]),
            provider=row["provider"],
            fetched_at=row["fetched_at"],
        )
        for row in rows
    ]
    precedence = {"twelve-data": 3, "yahoo": 2, "stooq": 1, "stooq-backfill": 1}
    best_by_date: dict[str, MarketBar] = {}
    for bar in bars:
        current = best_by_date.get(bar.date)
        if current is None or precedence.get(bar.provider, 0) > precedence.get(current.provider, 0):
            best_by_date[bar.date] = bar
    return [best_by_date[bar_date] for bar_date in sorted(best_by_date)]


def upsert_provider_run(conn: sqlite3.Connection, run: ProviderRun) -> None:
    conn.execute(
        """
        INSERT INTO provider_run (
          run_id, provider, status, requests_used, expected_count,
          succeeded_count, fallback_count, latest_data_at, warning
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id, provider) DO UPDATE SET
          status = excluded.status,
          requests_used = excluded.requests_used,
          expected_count = excluded.expected_count,
          succeeded_count = excluded.succeeded_count,
          fallback_count = excluded.fallback_count,
          latest_data_at = excluded.latest_data_at,
          warning = excluded.warning
        """,
        (
            run.run_id,
            run.provider,
            run.status,
            run.requests_used,
            run.expected_count,
            run.succeeded_count,
            run.fallback_count,
            run.latest_data_at,
            run.warning,
        ),
    )


def load_provider_runs(conn: sqlite3.Connection, *, run_id: str) -> list[ProviderRun]:
    rows = conn.execute(
        """
        SELECT run_id, provider, status, requests_used, expected_count,
               succeeded_count, fallback_count, latest_data_at, warning
        FROM provider_run
        WHERE run_id = ?
        ORDER BY provider
        """,
        (run_id,),
    ).fetchall()
    return [
        ProviderRun(
            run_id=row["run_id"],
            provider=row["provider"],
            status=row["status"],
            requests_used=int(row["requests_used"]),
            expected_count=int(row["expected_count"]),
            succeeded_count=int(row["succeeded_count"]),
            fallback_count=int(row["fallback_count"]),
            latest_data_at=row["latest_data_at"],
            warning=row["warning"],
        )
        for row in rows
    ]


def upsert_fundamental_snapshots(
    conn: sqlite3.Connection,
    snapshots: list[FundamentalSnapshot],
) -> None:
    conn.executemany(
        """
        INSERT INTO fundamental_snapshot (
          id, symbol, period_end, period_type, taxonomy, currency,
          metrics_json, metric_provenance_json, is_stale, source_item_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
          period_type = excluded.period_type,
          taxonomy = excluded.taxonomy,
          currency = excluded.currency,
          metrics_json = excluded.metrics_json,
          metric_provenance_json = excluded.metric_provenance_json,
          is_stale = excluded.is_stale,
          source_item_id = excluded.source_item_id,
          created_at = excluded.created_at
        """,
        [
            (
                snapshot.id,
                snapshot.symbol,
                snapshot.period_end,
                snapshot.period_type,
                snapshot.taxonomy,
                snapshot.currency,
                json.dumps(snapshot.metrics, sort_keys=True),
                json.dumps(snapshot.metric_provenance or {}, sort_keys=True),
                int(snapshot.is_stale),
                snapshot.source_item_id,
                snapshot.created_at,
            )
            for snapshot in snapshots
        ],
    )


def load_latest_fundamental_snapshot(
    conn: sqlite3.Connection,
    *,
    symbol: str,
    as_of_date: str | None = None,
    max_period_age_days: int = MAX_SNAPSHOT_PERIOD_AGE_DAYS,
) -> FundamentalSnapshot | None:
    """Load the newest stored snapshot, ignoring ones whose period is absurdly old.

    ``ORDER BY period_end DESC`` alone meant that when SEC period alignment failed
    for a symbol -- no new row gets written -- the loader kept resurrecting
    whatever ancient row happened to be in the table. JPM sat on a 2014 period for
    months that way, reported as `stale` every single run with no path back to
    `valid`. Anything past the annual staleness bound is not degraded data, it is
    no data, so callers that pass ``as_of_date`` get None (status `missing`)
    instead of a snapshot no downstream consumer should trust.
    """
    parameters: list[object] = [symbol.strip().upper()]
    age_clause = ""
    if as_of_date:
        try:
            cutoff = date.fromisoformat(as_of_date) - timedelta(days=max_period_age_days)
        except ValueError:
            cutoff = None
        if cutoff is not None:
            age_clause = " AND period_end >= ?"
            parameters.append(cutoff.isoformat())
    row = conn.execute(
        f"""
        SELECT id, symbol, period_end, period_type, taxonomy, currency,
               metrics_json, metric_provenance_json, is_stale, source_item_id, created_at
        FROM fundamental_snapshot
        WHERE symbol = ?{age_clause}
        ORDER BY period_end DESC, created_at DESC
        LIMIT 1
        """,
        tuple(parameters),
    ).fetchone()
    if row is None:
        return None
    return FundamentalSnapshot(
        id=row["id"],
        symbol=row["symbol"],
        period_end=row["period_end"],
        period_type=row["period_type"],
        taxonomy=row["taxonomy"],
        currency=row["currency"],
        metrics=json.loads(row["metrics_json"]),
        source_item_id=row["source_item_id"],
        created_at=row["created_at"],
        metric_provenance=json.loads(row["metric_provenance_json"]),
        is_stale=bool(row["is_stale"]),
    )


def load_cached_finnhub_market_caps(
    conn: sqlite3.Connection,
    *,
    symbols: list[str],
    as_of_date: str,
    ttl_days: int = 7,
) -> dict[str, float]:
    allowed = {symbol.strip().upper() for symbol in symbols}
    cutoff = date.fromisoformat(as_of_date).toordinal() - ttl_days
    rows = conn.execute(
        """
        SELECT raw_json, fetched_at
        FROM source_item
        WHERE provider = 'finnhub' AND source_type = 'fundamentals'
        ORDER BY fetched_at DESC
        """
    ).fetchall()
    result: dict[str, float] = {}
    for row in rows:
        fetched_date = _source_item_date(row["fetched_at"])
        if fetched_date is None or fetched_date.toordinal() < cutoff:
            continue
        raw = json.loads(row["raw_json"])
        symbol = str(raw.get("ticker") or raw.get("symbol") or "").strip().upper()
        market_cap = raw.get("market_cap_millions")
        if symbol in allowed and symbol not in result and isinstance(market_cap, int | float):
            result[symbol] = float(market_cap)
    return result


def load_source_items_for_window(
    conn: sqlite3.Connection,
    *,
    window_start: str,
    window_end: str,
) -> list[SourceItem]:
    start_date = date.fromisoformat(window_start)
    end_date = date.fromisoformat(window_end)
    rows = conn.execute(
        """
        SELECT id, source_type, provider, external_id, url, title,
               published_at, fetched_at, summary, raw_json
        FROM source_item
        ORDER BY published_at, id
        """
    ).fetchall()
    items: list[SourceItem] = []
    for row in rows:
        item_date = _source_item_date(row["published_at"] or row["fetched_at"])
        if item_date is None or not start_date <= item_date <= end_date:
            continue
        symbol_rows = conn.execute(
            """
            SELECT symbol
            FROM source_item_symbol
            WHERE source_item_id = ?
            ORDER BY symbol
            """,
            (row["id"],),
        ).fetchall()
        items.append(
            SourceItem(
                id=row["id"],
                source_type=row["source_type"],
                provider=row["provider"],
                external_id=row["external_id"],
                url=row["url"],
                title=row["title"],
                published_at=row["published_at"],
                fetched_at=row["fetched_at"],
                summary=row["summary"],
                symbols=tuple(symbol_row["symbol"] for symbol_row in symbol_rows),
                raw=json.loads(row["raw_json"]),
            )
        )
    return items


def load_latest_report_payload(
    conn: sqlite3.Connection,
    *,
    report_type: str,
    before_date: str,
) -> dict[str, object] | None:
    row = conn.execute(
        """
        SELECT json_payload
        FROM report
        WHERE report_type = ? AND report_date < ?
        ORDER BY report_date DESC
        LIMIT 1
        """,
        (report_type, before_date),
    ).fetchone()
    if row is None:
        return None
    payload = json.loads(row["json_payload"])
    return payload if isinstance(payload, dict) else None


def _source_item_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return None
