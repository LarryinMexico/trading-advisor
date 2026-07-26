from __future__ import annotations

from dataclasses import dataclass
from datetime import date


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
class ProviderResult[T]:
    provider: str
    status: str
    as_of: str
    fetched_at: str
    requests_used: int
    expected_count: int
    succeeded_count: int
    fallback_count: int
    coverage: float
    freshness: float
    latest_data_at: str | None
    warnings: tuple[str, ...]
    records: tuple[T, ...]

    @classmethod
    def from_run(
        cls,
        run: ProviderRun,
        *,
        as_of: str,
        fetched_at: str,
        records: tuple[T, ...],
    ) -> ProviderResult[T]:
        coverage = run.succeeded_count / run.expected_count if run.expected_count else 0.0
        return cls(
            provider=run.provider,
            status=run.status,
            as_of=as_of,
            fetched_at=fetched_at,
            requests_used=run.requests_used,
            expected_count=run.expected_count,
            succeeded_count=run.succeeded_count,
            fallback_count=run.fallback_count,
            coverage=round(coverage, 3),
            freshness=_provider_freshness(run.latest_data_at, as_of=as_of),
            latest_data_at=run.latest_data_at,
            warnings=(run.warning,) if run.warning else (),
            records=records,
        )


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
    metric_provenance: dict[str, dict[str, object]] | None = None
    is_stale: bool = False


@dataclass(frozen=True)
class FactorSnapshot:
    """A symbol's factor values at one date: raw, then standardized.

    `coverage` is the share of factors with a non-None standardized value;
    `warmup_ok` tracks, per factor, whether enough history existed to
    standardize it at all (vs. genuinely unavailable input data) -- useful
    for diagnosing why a factor is None.
    """

    symbol: str
    as_of: str
    raw: dict[str, float | None]
    standardized: dict[str, float | None]
    coverage: float
    warmup_ok: dict[str, bool]


@dataclass(frozen=True)
class EarningsSurprise:
    symbol: str
    report_date: str
    surprise_pct: float


def _provider_freshness(latest_data_at: str | None, *, as_of: str) -> float:
    if not latest_data_at:
        return 0.0
    try:
        age = (date.fromisoformat(as_of) - date.fromisoformat(latest_data_at[:10])).days
    except ValueError:
        return 0.0
    if age < 0:
        return 0.0
    if age <= 4:
        return 1.0
    if age <= 7:
        return 0.5
    return 0.25
