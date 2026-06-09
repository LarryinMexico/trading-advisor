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
            direct_matches.append(
                EvidenceMatch(
                    source_item=item,
                    relationship="direct",
                    score=_score_item(normalized_symbol, item, relationship_base=100.0),
                )
            )
        elif symbols.intersection(MARKET_CONTEXT_SYMBOLS):
            market_context_matches.append(
                EvidenceMatch(
                    source_item=item,
                    relationship="market_context",
                    score=_score_item(normalized_symbol, item, relationship_base=35.0),
                )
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
        "provider": match.source_item.provider,
        "source_type": match.source_item.source_type,
    }


def _sort_matches(matches: list[EvidenceMatch]) -> list[EvidenceMatch]:
    return sorted(
        matches,
        key=lambda match: (
            -match.score,
            _published_sort_key(match.source_item),
            match.source_item.id,
        ),
    )


def _score_item(symbol: str, item: SourceItem, *, relationship_base: float) -> float:
    score = relationship_base
    if item.symbols:
        score += 6.0 / len(item.symbols)
    if item.source_type == "market":
        score += 8.0
    if item.provider == "stooq":
        score += 4.0
    if symbol.lower() in f"{item.title} {item.summary}".lower():
        score += 5.0
    if item.published_at:
        score += min(5.0, max(0.0, _date_score(item.published_at)))
    return score


def _date_score(value: str) -> float:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromisoformat(f"{value}T00:00:00+00:00")
        except ValueError:
            return 0.0
    return parsed.timestamp() / 10_000_000_000


def _published_sort_key(item: SourceItem) -> str:
    return item.published_at or ""
