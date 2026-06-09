from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SourceItem:
    id: str
    source_type: str
    provider: str
    external_id: str | None
    url: str | None
    title: str
    published_at: str | None
    fetched_at: str
    summary: str
    symbols: tuple[str, ...]
    raw: dict[str, object]


@dataclass(frozen=True)
class SearchResult:
    source_item_id: str
    chunk_index: int
    chunk_text: str
    score: float


@dataclass(frozen=True)
class PipelineResult:
    json_path: object
    html_path: object
    db_path: object
    synthesis_status: str | None = None
