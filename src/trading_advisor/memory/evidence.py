from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import UTC, datetime

from trading_advisor.models import SourceItem

MARKET_CONTEXT_SYMBOLS = {"SPY", "QQQ", "TLT"}
MARKET_CONTEXT_SOURCE_TYPES = {"market", "macro", "news", "research", "fixture"}

# Freshness decays exponentially with the source's age (in days) at report
# time: score = 5.0 * 2**(-age_days / half_life). Fast-moving news/events use
# a short half-life; filings, fundamentals, and market data decay slower.
_FAST_DECAY_SOURCE_TYPES = {"news", "event"}
_FAST_DECAY_HALF_LIFE_DAYS = 3.0
_SLOW_DECAY_HALF_LIFE_DAYS = 30.0


@dataclass(frozen=True)
class EvidenceMatch:
    source_item: SourceItem
    relationship: str
    score: float
    relationship_score: float
    relevance_score: float
    freshness_score: float
    quality_score: float


def select_evidence_for_symbol(
    symbol: str,
    items: list[SourceItem],
    *,
    max_direct: int = 3,
    max_market_context: int = 2,
    min_direct_score: float = 0.0,
    min_market_context_score: float = 40.0,
    as_of_date: str | None = None,
) -> list[EvidenceMatch]:
    normalized_symbol = symbol.strip().upper()
    direct_matches: list[EvidenceMatch] = []
    market_context_matches: list[EvidenceMatch] = []

    for item in items:
        symbols = set(item.symbols)
        if normalized_symbol in symbols:
            direct_matches.append(
                _build_match(normalized_symbol, item, relationship="direct", as_of_date=as_of_date)
            )
        elif item.source_type in MARKET_CONTEXT_SOURCE_TYPES and symbols.intersection(
            MARKET_CONTEXT_SYMBOLS
        ):
            market_context_matches.append(
                _build_match(
                    normalized_symbol, item, relationship="market_context", as_of_date=as_of_date
                )
            )

    direct_matches = [
        match for match in _dedupe_best_matches(direct_matches) if match.score >= min_direct_score
    ]
    market_context_matches = [
        match
        for match in _dedupe_best_matches(market_context_matches)
        if match.score >= min_market_context_score
    ]

    return [
        *_sort_matches(direct_matches)[:max_direct],
        *_sort_matches(market_context_matches)[:max_market_context],
    ]


def has_direct_evidence(matches: list[EvidenceMatch]) -> bool:
    return any(match.relationship == "direct" for match in matches)


def evidence_source_payload(match: EvidenceMatch) -> dict[str, object]:
    return {
        "source_id": match.source_item.id,
        "relationship": match.relationship,
        "score": round(match.score, 3),
        "relationship_score": round(match.relationship_score, 3),
        "relevance_score": round(match.relevance_score, 3),
        "freshness_score": round(match.freshness_score, 3),
        "quality_score": round(match.quality_score, 3),
        "provider": match.source_item.provider,
        "source_type": match.source_item.source_type,
    }


def _sort_matches(matches: list[EvidenceMatch]) -> list[EvidenceMatch]:
    return sorted(
        matches,
        key=lambda match: (
            -match.score,
            -_published_sort_key(match.source_item),
            match.source_item.id,
        ),
    )


def _dedupe_best_matches(matches: list[EvidenceMatch]) -> list[EvidenceMatch]:
    best_by_key: dict[str, EvidenceMatch] = {}
    for match in matches:
        source_key = _source_key(match.source_item)
        existing = best_by_key.get(source_key)
        if existing is None or _is_better_match(match, existing):
            best_by_key[source_key] = match
    return list(best_by_key.values())


def _is_better_match(candidate: EvidenceMatch, existing: EvidenceMatch) -> bool:
    return (
        candidate.score,
        _published_sort_key(candidate.source_item),
        candidate.source_item.id,
    ) > (
        existing.score,
        _published_sort_key(existing.source_item),
        existing.source_item.id,
    )


def _source_key(item: SourceItem) -> str:
    if item.url:
        return f"url:{item.url}"
    if item.external_id:
        return f"provider-external:{item.provider}:{item.external_id}"
    return f"id:{item.id}"


def _build_match(
    symbol: str,
    item: SourceItem,
    *,
    relationship: str,
    as_of_date: str | None = None,
) -> EvidenceMatch:
    relationship_score = 100.0 if relationship == "direct" else 35.0
    relevance_score = _relevance_score(symbol, item)
    freshness_score = _freshness_score(item, as_of_date=as_of_date)
    quality_score = _quality_score(item)
    score = round(
        relationship_score + relevance_score + freshness_score + quality_score,
        3,
    )
    return EvidenceMatch(
        source_item=item,
        relationship=relationship,
        score=score,
        relationship_score=relationship_score,
        relevance_score=relevance_score,
        freshness_score=freshness_score,
        quality_score=quality_score,
    )


def _relevance_score(symbol: str, item: SourceItem) -> float:
    score = 0.0
    if item.symbols:
        score += 6.0 / len(item.symbols)
    if symbol.lower() in f"{item.title} {item.summary}".lower():
        score += 5.0
    return score


def _freshness_score(item: SourceItem, *, as_of_date: str | None = None) -> float:
    published = _parse_source_datetime(item.published_at)
    if published is None:
        return 0.0
    anchor = _parse_source_datetime(as_of_date) if as_of_date else None
    if anchor is None:
        anchor = datetime.now(UTC)
    age_days = max(0.0, (anchor - published).total_seconds() / 86400.0)
    half_life = (
        _FAST_DECAY_HALF_LIFE_DAYS
        if item.source_type in _FAST_DECAY_SOURCE_TYPES
        else _SLOW_DECAY_HALF_LIFE_DAYS
    )
    return round(min(5.0, max(0.0, 5.0 * math.exp(-age_days * math.log(2) / half_life))), 3)


def _quality_score(item: SourceItem) -> float:
    provider_scores = {
        "stooq": 12.0,
        "sec": 14.0,
        "finnhub": 11.0,
        "fred": 14.0,
        "bls": 14.0,
        "rss:federal-reserve-monetary-policy": 14.0,
        "rss:cnbc-markets": 8.0,
        "twelve-data": 12.0,
        "yahoo": 8.0,
        "local-fixture": 4.0,
    }
    source_type_scores = {
        "filing": 10.0,
        "fundamentals": 10.0,
        "market": 8.0,
        "news": 6.0,
        "research": 6.0,
        "fixture": 2.0,
    }
    return provider_scores.get(item.provider, 5.0) + source_type_scores.get(
        item.source_type,
        4.0,
    )


def _parse_source_datetime(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromisoformat(f"{value}T00:00:00+00:00")
        except ValueError:
            return None
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _published_sort_key(item: SourceItem) -> float:
    parsed = _parse_source_datetime(item.published_at)
    return parsed.timestamp() if parsed is not None else 0.0
