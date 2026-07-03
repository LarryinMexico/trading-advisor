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


@dataclass(frozen=True)
class MarketBar:
    symbol: str
    date: str
    open: float
    high: float
    low: float
    close: float
    volume: int
    provider: str
    fetched_at: str


@dataclass(frozen=True)
class ProviderRun:
    run_id: str
    provider: str
    status: str
    requests_used: int
    expected_count: int
    succeeded_count: int
    fallback_count: int
    latest_data_at: str | None
    warning: str | None


@dataclass(frozen=True)
class FundamentalSnapshot:
    id: str
    symbol: str
    period_end: str
    period_type: str
    taxonomy: str
    currency: str
    metrics: dict[str, float | None]
    source_item_id: str | None
    created_at: str
