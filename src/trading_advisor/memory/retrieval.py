from __future__ import annotations

import re
import sqlite3

from trading_advisor.memory.chunking import chunk_text
from trading_advisor.models import SearchResult, SourceItem


def index_source_items(conn: sqlite3.Connection, items: list[SourceItem]) -> None:
    for item in items:
        conn.execute("DELETE FROM memory_chunk WHERE source_item_id = ?", (item.id,))
        conn.execute("DELETE FROM memory_fts WHERE source_item_id = ?", (item.id,))
        for chunk_index, chunk in enumerate(chunk_text(item.summary)):
            cursor = conn.execute(
                """
                INSERT INTO memory_chunk (source_item_id, chunk_index, chunk_text)
                VALUES (?, ?, ?)
                """,
                (item.id, chunk_index, chunk),
            )
            conn.execute(
                """
                INSERT INTO memory_fts (rowid, chunk_text, source_item_id, chunk_index)
                VALUES (?, ?, ?, ?)
                """,
                (cursor.lastrowid, chunk, item.id, chunk_index),
            )


def search_chunks(conn: sqlite3.Connection, query: str, *, limit: int = 5) -> list[SearchResult]:
    fts_query = _to_fts_query(query)
    if not fts_query:
        return []
    rows = conn.execute(
        """
        SELECT source_item_id, chunk_index, chunk_text, bm25(memory_fts) AS score
        FROM memory_fts
        WHERE memory_fts MATCH ?
        ORDER BY score
        LIMIT ?
        """,
        (fts_query, limit),
    ).fetchall()
    return [
        SearchResult(
            source_item_id=str(row["source_item_id"]),
            chunk_index=int(row["chunk_index"]),
            chunk_text=str(row["chunk_text"]),
            score=float(row["score"]),
        )
        for row in rows
    ]


def _to_fts_query(query: str) -> str:
    terms = re.findall(r"[A-Za-z0-9]+", query)
    return " OR ".join(terms)
