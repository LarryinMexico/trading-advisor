from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from trading_advisor.models import SourceItem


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
