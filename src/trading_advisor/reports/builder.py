from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from zoneinfo import ZoneInfo

from trading_advisor.llm.guardrails import assert_no_prohibited_content
from trading_advisor.memory.evidence import (
    EvidenceMatch,
    evidence_source_payload,
    has_direct_evidence,
    select_evidence_for_symbol,
)
from trading_advisor.models import SourceItem

VALID_STANCES = {"buy", "hold", "sell", "watch"}
VALID_HORIZONS = {"swing", "long-term"}


def build_sample_report_payload(
    items: list[SourceItem],
    *,
    report_date: str,
    timezone: str = "Asia/Taipei",
) -> dict[str, object]:
    by_symbol: dict[str, list[SourceItem]] = defaultdict(list)
    for item in items:
        for symbol in item.symbols:
            by_symbol[symbol].append(item)

    tickers = [
        _build_ticker_row(symbol, symbol_items)
        for symbol, symbol_items in sorted(by_symbol.items(), key=lambda pair: pair[0])
    ]
    payload: dict[str, object] = {
        "report_type": "sample",
        "report_date": report_date,
        "generated_at": datetime.now(ZoneInfo(timezone)).isoformat(timespec="seconds"),
        "provider": {
            "name": "fixture",
            "model": "deterministic-local",
            "live_api_enabled": False,
        },
        "warnings": [
            "Fixture-driven V0 report; not based on live market data.",
            "Research stance only; no trade execution, sizing, allocation, or broker actions.",
        ],
        "tickers": tickers,
    }
    validate_report_payload(payload)
    return payload


def build_watchlist_report_payload(
    items: list[SourceItem],
    *,
    watchlist: list[str],
    report_type: str,
    report_date: str,
    timezone: str = "Asia/Taipei",
) -> dict[str, object]:
    evidence_by_symbol = {symbol: select_evidence_for_symbol(symbol, items) for symbol in watchlist}
    missing_direct_symbols = [
        symbol for symbol, matches in evidence_by_symbol.items() if not has_direct_evidence(matches)
    ]
    tickers = [
        _build_ticker_row_from_matches(symbol, matches)
        for symbol, matches in evidence_by_symbol.items()
    ]
    payload: dict[str, object] = {
        "report_type": report_type,
        "report_date": report_date,
        "generated_at": datetime.now(ZoneInfo(timezone)).isoformat(timespec="seconds"),
        "provider": {
            "name": "fixture",
            "model": "deterministic-local",
            "live_api_enabled": False,
        },
        "warnings": _watchlist_warnings(missing_direct_symbols),
        "tickers": tickers,
    }
    validate_report_payload(payload)
    return payload


def validate_report_payload(payload: dict[str, object]) -> None:
    tickers = payload.get("tickers")
    if not isinstance(tickers, list) or not tickers:
        raise ValueError("report payload must include non-empty tickers")

    for row in tickers:
        if not isinstance(row, dict):
            raise ValueError("ticker row must be a mapping")
        stance = row.get("stance")
        if stance not in VALID_STANCES:
            raise ValueError(f"invalid stance: {stance!r}")
        horizon = row.get("horizon")
        if horizon not in VALID_HORIZONS:
            raise ValueError(f"invalid horizon: {horizon!r}")
        confidence = row.get("confidence")
        if not isinstance(confidence, int | float) or not 0 <= float(confidence) <= 1:
            raise ValueError("confidence must be between 0 and 1")
        for required in [
            "symbol",
            "company_name",
            "rationale",
            "evidence",
            "evidence_sources",
            "risks",
            "source_ids",
        ]:
            if required not in row:
                raise ValueError(f"ticker row missing required field: {required}")
        _assert_text_fields_safe(row)


def _build_ticker_row(symbol: str, items: list[SourceItem]) -> dict[str, object]:
    if not items:
        return {
            "symbol": symbol,
            "company_name": symbol,
            "stance": "watch",
            "horizon": "swing",
            "confidence": 0.0,
            "rationale": (
                f"{symbol} is marked watch because no direct source evidence is available."
            ),
            "evidence": [f"No direct source evidence found for {symbol}."],
            "risks": ["No current source evidence is available for this ticker."],
            "source_ids": ["missing-fixture-evidence"],
            "evidence_sources": [],
        }

    combined = " ".join(item.summary for item in items).lower()
    stance = _classify_stance(combined)
    confidence = _confidence_for_stance(stance, len(items))
    evidence = [item.summary for item in items[:3]]
    risks = _risks_for_text(combined)
    rationale = _rationale_for(symbol, stance, evidence)
    return {
        "symbol": symbol,
        "company_name": symbol,
        "stance": stance,
        "horizon": "swing",
        "confidence": confidence,
        "rationale": rationale,
        "evidence": evidence,
        "evidence_sources": [
            {
                "source_id": item.id,
                "relationship": "direct",
                "score": 100.0,
                "provider": item.provider,
                "source_type": item.source_type,
            }
            for item in items
        ],
        "risks": risks,
        "source_ids": [item.id for item in items],
    }


def _build_ticker_row_from_matches(
    symbol: str,
    matches: list[EvidenceMatch],
) -> dict[str, object]:
    if not matches:
        return _build_ticker_row(symbol, [])

    direct_matches = [match for match in matches if match.relationship == "direct"]
    source_items = [match.source_item for match in matches]
    combined = " ".join(item.summary for item in source_items).lower()
    has_direct = bool(direct_matches)
    stance = _classify_stance(combined) if has_direct else "watch"
    confidence = _confidence_for_stance(stance, len(direct_matches or matches))
    if not has_direct:
        confidence = min(confidence, 0.35)
    evidence = [_evidence_text(symbol, match, has_direct=has_direct) for match in matches]
    risks = _risks_for_text(combined)
    rationale = _rationale_for(symbol, stance, evidence)
    if not has_direct:
        rationale = f"{symbol} is marked watch because only market-context evidence is available."
    return {
        "symbol": symbol,
        "company_name": symbol,
        "stance": stance,
        "horizon": "swing",
        "confidence": confidence,
        "rationale": rationale,
        "evidence": evidence,
        "evidence_sources": [evidence_source_payload(match) for match in matches],
        "risks": risks,
        "source_ids": [match.source_item.id for match in matches],
    }


def _classify_stance(text: str) -> str:
    positive = any(term in text for term in ["resilient", "improved", "firm", "demand"])
    negative = any(
        term in text
        for term in ["revised lower", "weakened", "price incentives", "margin pressure", "risk"]
    )
    if positive and not negative:
        return "buy"
    if negative and not positive:
        return "sell"
    if positive and negative:
        return "hold"
    return "watch"


def _confidence_for_stance(stance: str, evidence_count: int) -> float:
    base = {"buy": 0.62, "hold": 0.58, "sell": 0.61, "watch": 0.5}[stance]
    return min(0.85, round(base + evidence_count * 0.03, 2))


def _risks_for_text(text: str) -> list[str]:
    risks: list[str] = []
    if "rate" in text:
        risks.append("Rate uncertainty can change market risk appetite.")
    if "margin" in text or "capex" in text:
        risks.append("Higher spending may pressure margins.")
    if "weakened" in text or "revised lower" in text:
        risks.append("Demand revisions may continue if source data deteriorates.")
    if not risks:
        risks.append("Evidence is limited; validate the stance with fresh source data.")
    return risks


def _rationale_for(symbol: str, stance: str, evidence: list[str]) -> str:
    first_evidence = evidence[0] if evidence else "No evidence available."
    return f"{symbol} is marked {stance} based on direct evidence: {first_evidence}"


def _watchlist_warnings(missing_direct_symbols: list[str]) -> list[str]:
    warnings = [
        "Evidence coverage depends on the source items stored for this report window.",
        "Research stance only; no trade execution, sizing, allocation, or broker actions.",
    ]
    if missing_direct_symbols:
        warnings.append(
            "No direct evidence found for: " + ", ".join(sorted(missing_direct_symbols)) + "."
        )
    return warnings


def _evidence_text(symbol: str, match: EvidenceMatch, *, has_direct: bool) -> str:
    if match.relationship == "market_context":
        if has_direct:
            return f"Market context: {match.source_item.summary}"
        return (
            f"No direct evidence found for {symbol}; using market context. "
            f"{match.source_item.summary}"
        )
    return match.source_item.summary


def _assert_text_fields_safe(row: dict[str, object]) -> None:
    text_parts: list[str] = []
    for field in ["rationale"]:
        value = row.get(field)
        if isinstance(value, str):
            text_parts.append(value)
    for field in ["evidence", "risks"]:
        values = row.get(field)
        if isinstance(values, list):
            text_parts.extend(str(value) for value in values)
    assert_no_prohibited_content("\n".join(text_parts))
