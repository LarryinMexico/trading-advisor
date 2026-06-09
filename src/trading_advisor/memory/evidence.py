from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from trading_advisor.models import SourceItem

MARKET_CONTEXT_SYMBOLS = {"SPY", "QQQ", "TLT"}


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
) -> list[EvidenceMatch]:
    normalized_symbol = symbol.strip().upper()
    direct_matches: list[EvidenceMatch] = []
    market_context_matches: list[EvidenceMatch] = []

    for item in items:
        symbols = set(item.symbols)
        if normalized_symbol in symbols:
            direct_matches.append(_build_match(normalized_symbol, item, relationship="direct"))
        elif symbols.intersection(MARKET_CONTEXT_SYMBOLS):
            market_context_matches.append(
                _build_match(normalized_symbol, item, relationship="market_context")
            )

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


def _build_match(symbol: str, item: SourceItem, *, relationship: str) -> EvidenceMatch:
    relationship_score = 100.0 if relationship == "direct" else 35.0
    relevance_score = _relevance_score(symbol, item)
    freshness_score = _freshness_score(item)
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


def _freshness_score(item: SourceItem) -> float:
    if not item.published_at:
        return 0.0
    return min(5.0, max(0.0, _date_score(item.published_at)))


def _quality_score(item: SourceItem) -> float:
    provider_scores = {
        "stooq": 12.0,
        "local-fixture": 4.0,
    }
    source_type_scores = {
        "filing": 10.0,
        "market": 8.0,
        "news": 6.0,
        "research": 6.0,
        "fixture": 2.0,
    }
    return provider_scores.get(item.provider, 5.0) + source_type_scores.get(
        item.source_type,
        4.0,
    )


def _date_score(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromisoformat(f"{value}T00:00:00+00:00")
        except ValueError:
            return 0.0
    return parsed.timestamp() / 10_000_000_000


def _published_sort_key(item: SourceItem) -> float:
    if not item.published_at:
        return 0.0
    try:
        return datetime.fromisoformat(item.published_at.replace("Z", "+00:00")).timestamp()
    except ValueError:
        try:
            return datetime.fromisoformat(f"{item.published_at}T00:00:00+00:00").timestamp()
        except ValueError:
            return 0.0
