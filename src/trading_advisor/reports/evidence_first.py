from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from trading_advisor.analytics import factors
from trading_advisor.analytics.fundamental_validation import validate_fundamental_snapshot
from trading_advisor.analytics.market import compute_market_metrics, compute_market_regime
from trading_advisor.analytics.market_session import completed_daily_bar_cutoff
from trading_advisor.analytics.scoring import build_strategic_signal, build_tactical_signal
from trading_advisor.collectors.live_data import market_bars_source_item
from trading_advisor.memory.evidence import evidence_source_payload, select_evidence_for_symbol
from trading_advisor.models import FundamentalSnapshot, MarketBar, SourceItem
from trading_advisor.reports.builder import validate_report_payload
from trading_advisor.settings import MarketUniverseConfig, SymbolConfig

_STANCE_SUPPRESSING_CALIBRATION_STATUSES = frozenset({"failed", "stale"})


def build_evidence_first_payload(
    *,
    items: list[SourceItem],
    bars_by_symbol: dict[str, list[MarketBar]],
    fundamentals_by_symbol: dict[str, FundamentalSnapshot],
    watchlist: list[str],
    symbol_config: SymbolConfig,
    universe: MarketUniverseConfig,
    report_type: str,
    report_date: str,
    timezone: str = "Asia/Taipei",
    generated_at: datetime | None = None,
    calibration_status: str = "unvalidated",
) -> dict[str, object]:
    generated_at = generated_at or datetime.now(ZoneInfo(timezone))
    live_items = [item for item in items if item.provider not in {"fixture", "local-fixture"}]
    market_items = [market_bars_source_item(bars) for bars in bars_by_symbol.values() if bars]
    all_items = _dedupe_items([*live_items, *market_items])
    benchmark = bars_by_symbol.get("SPY")
    metrics_by_symbol: dict[str, dict[str, float | str]] = {}
    for symbol, bars in bars_by_symbol.items():
        try:
            metrics_by_symbol[symbol] = compute_market_metrics(
                bars,
                benchmark_bars=None if symbol == "SPY" else benchmark,
            )
        except ValueError:
            continue
    vix_value, vix_change = _vix_values(all_items)
    regime = compute_market_regime(
        metrics_by_symbol,
        vix_value=vix_value,
        vix_change=vix_change,
    )
    rows = [
        _ticker_row(
            symbol=symbol,
            items=all_items,
            bars=bars_by_symbol.get(symbol),
            benchmark_bars=None if symbol == "SPY" else benchmark,
            metrics=metrics_by_symbol.get(symbol),
            fundamental=fundamentals_by_symbol.get(symbol),
            market_regime=str(regime["label"]),
            report_date=report_date,
            company_name=symbol_config.company_name_by_symbol.get(symbol, symbol),
            asset_type=symbol_config.asset_type_by_symbol.get(symbol, "equity"),
            report_type=report_type,
            calibration_status=calibration_status,
        )
        for symbol in watchlist
    ]
    source_catalog = [_catalog_item(item, report_date=report_date) for item in all_items]
    payload: dict[str, object] = {
        "report_type": report_type,
        "report_date": report_date,
        "generated_at": generated_at.isoformat(timespec="seconds"),
        "provider": {
            "name": "evidence-first",
            "model": "deterministic-quant-v1",
            "live_api_enabled": True,
        },
        "market_overview": {
            "completed_bar_cutoff": completed_daily_bar_cutoff(generated_at).isoformat(),
            "session_basis": "completed_us_session",
            "regime": regime["label"],
            "score": regime["score"],
            "coverage": regime["coverage"],
            "agreement": regime["agreement"],
            "signals": regime["signals"],
            "benchmarks": {
                symbol: metrics_by_symbol[symbol]
                for symbol in universe.core_symbols
                if symbol in metrics_by_symbol
            },
            "sectors": {
                symbol: metrics_by_symbol[symbol]
                for symbol in universe.sector_symbols
                if symbol in metrics_by_symbol
            },
            "macro": _macro_snapshot(all_items),
        },
        "quant_calibration_status": calibration_status,
        "calibration": {
            "model_version": "deterministic-quant-v1",
            "status": calibration_status,
            "evaluation_scope": "price-regime-only",
        },
        "warnings": _warnings(rows, regime),
        "tickers": rows,
        "source_catalog": source_catalog,
        "upcoming_events": _upcoming_events(all_items, report_date=report_date),
    }
    validate_report_payload(payload)
    return payload


def _ticker_row(
    *,
    symbol: str,
    items: list[SourceItem],
    bars: list[MarketBar] | None,
    benchmark_bars: list[MarketBar] | None,
    metrics: dict[str, float | str] | None,
    fundamental: FundamentalSnapshot | None,
    market_regime: str,
    report_date: str,
    company_name: str,
    asset_type: str,
    report_type: str,
    calibration_status: str,
) -> dict[str, object]:
    fundamental_validation = validate_fundamental_snapshot(
        fundamental,
        report_date=report_date,
        not_applicable=asset_type == "etf",
    )
    usable_fundamental = fundamental if fundamental and fundamental_validation.is_valid else None
    eligible_items = [
        item
        for item in items
        if item.source_type != "fundamentals" or item.raw.get("period_valid") is True
    ]
    matches = select_evidence_for_symbol(
        symbol,
        eligible_items,
        max_direct=5,
        max_market_context=3,
        as_of_date=report_date,
    )
    source_ids = [match.source_item.id for match in matches]
    evidence = [match.source_item.summary for match in matches]
    non_market_direct = [
        match
        for match in matches
        if match.relationship == "direct" and match.source_item.source_type != "market"
    ]
    directional_event_matches = [
        match for match in non_market_direct if _has_confirmed_directional_event(match)
    ]
    freshness = _freshness(metrics, report_date)
    sessions_until_earnings = _sessions_until_earnings(items, symbol, report_date)
    earnings_dampener, earnings_note = factors.earnings_proximity_dampener(
        sessions_until_earnings=sessions_until_earnings
    )

    factor_snapshot: factors.FactorSnapshot | None = None
    if bars:
        try:
            factor_snapshot = factors.compute_factor_snapshot(
                bars,
                benchmark_bars,
                fundamentals=usable_fundamental.metrics if usable_fundamental else None,
                earnings_events=None,
                as_of=report_date,
            )
        except ValueError:
            factor_snapshot = None

    if factor_snapshot is not None:
        signal = build_tactical_signal(
            symbol,
            metrics or {},
            factor_snapshot=factor_snapshot,
            market_regime=market_regime,
            freshness=freshness,
        )
        signal["confidence"] = round(min(0.9, float(signal["confidence"]) * earnings_dampener), 3)
    else:
        signal = {
            "score": 0.0,
            "stance": "watch",
            "confidence": 0.0,
            "coverage": 0.0,
            "dimensions": {},
            "trigger_condition": "行情資料不足，無法建立觸發條件。",
            "invalidation_condition": "行情資料不足，無法建立失效條件。",
        }
    coverage = float(signal["coverage"])
    tactical_stance = str(signal["stance"])
    stance = (
        "watch"
        if calibration_status in _STANCE_SUPPRESSING_CALIBRATION_STATUSES
        else tactical_stance
    )
    strategic_dimensions: dict[str, float] = {}
    strategic_score: float | None = None
    horizon = "swing"
    if report_type == "weekly" and factor_snapshot is not None:
        strategic = build_strategic_signal(
            symbol,
            factor_snapshot=factor_snapshot,
            market_regime=market_regime,
            freshness=freshness,
        )
        strategic["confidence"] = round(
            min(0.9, float(strategic["confidence"]) * earnings_dampener), 3
        )
        stance = (
            "watch"
            if calibration_status in _STANCE_SUPPRESSING_CALIBRATION_STATUSES
            else str(strategic["stance"])
        )
        strategic_score = float(strategic["score"])
        strategic_dimensions = dict(strategic["dimensions"])
        coverage = float(strategic["coverage"])
        signal = {**signal, "score": strategic["score"], "confidence": strategic["confidence"]}
        horizon = "long-term"
    elif report_type == "weekly":
        horizon = "long-term"
    rationale = (
        f"量化分數 {float(signal['score']):.1f}，市場環境為 {market_regime}；"
        f"資料覆蓋率 {coverage:.0%}。"
    )
    risks = ["訊號可能因市場環境或新事件快速改變。"]
    if freshness < 1:
        risks.append("行情新鮮度不足，判斷可信度已下調。")
    if not non_market_direct:
        risks.append("目前缺少高相關個股事件或新聞證據。")
    if calibration_status in _STANCE_SUPPRESSING_CALIBRATION_STATUSES:
        risks.append("歷史校準未顯示穩定預測力，stance 已降級為 watch。")
    if fundamental_validation.issues:
        risks.append("基本面資料未納入分數：" + "、".join(fundamental_validation.issues) + "。")
    if earnings_note:
        risks.append(earnings_note)
    score_value = float(signal["score"])
    quality_dimensions = strategic_dimensions if report_type == "weekly" else signal["dimensions"]
    return {
        "symbol": symbol,
        "company_name": company_name,
        "asset_type": asset_type,
        "stance": stance,
        "quant_stance": stance,
        "horizon": horizon,
        "score": signal["score"],
        "confidence": signal["confidence"],
        "signal_label": _signal_label(
            score=score_value,
            tactical_stance=tactical_stance,
            calibration_status=calibration_status,
        ),
        "coverage": round(coverage, 2),
        "quality_components": {
            "coverage": round(coverage, 2),
            "market_coverage": 1.0 if metrics else 0.0,
            "confirmed_event_coverage": 1.0 if directional_event_matches else 0.0,
            "fundamental_valid": fundamental_validation.is_valid,
            "fundamental_status": fundamental_validation.status,
            "freshness": freshness,
            "signal_agreement": round(factors.signal_agreement(quality_dimensions), 2),
        },
        "rationale": rationale,
        "evidence": evidence,
        "evidence_sources": [evidence_source_payload(match) for match in matches],
        "risks": risks,
        "source_ids": source_ids,
        "market_metrics": metrics or {},
        "data_quality": "ok" if metrics else "missing_bars",
        "fundamentals": usable_fundamental.metrics if usable_fundamental else {},
        "fundamental_period_end": fundamental.period_end if fundamental else None,
        "fundamental_period_type": fundamental.period_type if fundamental else "unavailable",
        "fundamental_taxonomy": fundamental.taxonomy if fundamental else None,
        "fundamental_source_item_id": fundamental.source_item_id if fundamental else None,
        "fundamental_is_stale": fundamental_validation.is_stale if fundamental else False,
        "fundamental_status": fundamental_validation.status,
        "fundamental_issues": list(fundamental_validation.issues),
        "fundamental_provenance": fundamental.metric_provenance if fundamental else {},
        "trigger_condition": signal["trigger_condition"],
        "invalidation_condition": signal["invalidation_condition"],
        "score_dimensions": signal["dimensions"],
        "tactical_stance": tactical_stance,
        "strategic_score": strategic_score,
        "strategic_score_dimensions": strategic_dimensions,
    }


def _signal_label(*, score: float, tactical_stance: str, calibration_status: str) -> str:
    if calibration_status == "validated":
        return tactical_stance
    if calibration_status in {"unvalidated", "insufficient"}:
        if score >= 25:
            return "rule_buy"
        if score <= -25:
            return "rule_sell"
        return "rule_watch"
    if score >= 25:
        return "strong"
    if score <= -25:
        return "weak"
    return "neutral"


def _sessions_until_earnings(
    items: list[SourceItem],
    symbol: str,
    report_date: str,
) -> int | None:
    """Calendar-day distance to the symbol's next scheduled earnings report.

    A rough proxy for trading sessions (earnings_proximity_dampener's ≤3
    threshold isn't sensitive to the calendar/trading-day distinction).
    """
    normalized_symbol = symbol.strip().upper()
    try:
        as_of = date.fromisoformat(report_date)
    except ValueError:
        return None
    upcoming_dates: list[date] = []
    for item in items:
        if item.raw.get("event_type") != "earnings":
            continue
        if normalized_symbol not in {str(value).upper() for value in item.symbols}:
            continue
        event_date_value = item.raw.get("event_date") or item.published_at
        try:
            event_date = date.fromisoformat(str(event_date_value))
        except (TypeError, ValueError):
            continue
        if event_date >= as_of:
            upcoming_dates.append(event_date)
    if not upcoming_dates:
        return None
    return (min(upcoming_dates) - as_of).days


def _has_confirmed_directional_event(match: object) -> bool:
    source_item = getattr(match, "source_item", None)
    raw = getattr(source_item, "raw", {})
    if not isinstance(raw, dict):
        return False
    direction = raw.get("event_direction")
    subject_status = str(raw.get("subject_status", "confirmed"))
    return (
        isinstance(direction, int | float)
        and float(direction) != 0.0
        and subject_status == "confirmed"
        and raw.get("observation_only") is not True
    )


def _freshness(metrics: dict[str, float | str] | None, report_date: str) -> float:
    if not metrics or not metrics.get("latest_date"):
        return 0.0
    try:
        age = (
            date.fromisoformat(report_date) - date.fromisoformat(str(metrics["latest_date"]))
        ).days
    except ValueError:
        return 0.0
    return 1.0 if age <= 4 else 0.5 if age <= 7 else 0.25


def _vix_values(items: list[SourceItem]) -> tuple[float | None, float | None]:
    item = next(
        (
            source
            for source in items
            if source.provider == "fred" and source.external_id == "VIXCLS"
        ),
        None,
    )
    if item is None:
        return None, None
    latest = item.raw.get("latest_value")
    change = item.raw.get("change")
    return (
        float(latest) if isinstance(latest, int | float) else None,
        float(change) if isinstance(change, int | float) else None,
    )


def _catalog_item(item: SourceItem, *, report_date: str) -> dict[str, object]:
    event_date = item.raw.get("event_date")
    if not isinstance(event_date, str) and item.source_type == "event":
        event_date = item.published_at
    subject_status = str(
        item.raw.get(
            "subject_status",
            "market" if item.raw.get("market_context") is True else "confirmed",
        )
    )
    observation_only = bool(item.raw.get("observation_only", subject_status == "ambiguous"))
    return {
        "id": item.id,
        "provider": item.provider,
        "source_type": item.source_type,
        "title": item.title,
        "summary": item.summary,
        "url": item.url,
        "published_at": item.published_at,
        "symbols": list(item.symbols),
        "causal_link_explicit": item.raw.get("causal_link_explicit") is True,
        "period_valid": item.raw.get("period_valid"),
        "subject_symbol": item.raw.get("subject_symbol"),
        "subject_status": subject_status,
        "event_date": event_date,
        "future_event": bool(event_date and event_date >= report_date),
        "observation_only": observation_only,
        "eligible_claim_types": _eligible_claim_types(item, observation_only=observation_only),
    }


def _upcoming_events(items: list[SourceItem], *, report_date: str) -> list[dict[str, object]]:
    try:
        start = date.fromisoformat(report_date)
    except ValueError:
        return []
    end = start + timedelta(days=7)
    events: list[dict[str, object]] = []
    seen: set[str] = set()
    for item in items:
        if item.source_type != "event":
            continue
        event_date = item.raw.get("event_date")
        if not isinstance(event_date, str):
            event_date = item.published_at
        try:
            event_date_value = date.fromisoformat(str(event_date))
        except ValueError:
            continue
        if not start <= event_date_value <= end:
            continue
        event_type = str(item.raw.get("event_type") or "event")
        key = item.external_id or f"{item.provider}:{event_date}:{event_type}:{item.title}"
        if key in seen:
            continue
        seen.add(key)
        observation_only = bool(item.raw.get("observation_only"))
        subject_status = str(item.raw.get("subject_status") or "confirmed")
        verification_status = (
            "candidate" if observation_only or subject_status == "ambiguous" else "confirmed"
        )
        events.append(
            {
                "id": item.id,
                "date": event_date_value.isoformat(),
                "event_type": event_type,
                "title": item.title,
                "symbols": list(item.symbols),
                "verification_status": verification_status,
                "event_scope": (
                    "macro_market" if item.raw.get("market_context") is True else "ticker"
                ),
                "source_ids": [item.id],
            }
        )
    return sorted(
        events,
        key=lambda event: (
            str(event["date"]),
            0 if event["verification_status"] == "confirmed" else 1,
            str(event["title"]),
        ),
    )


def _eligible_claim_types(item: SourceItem, *, observation_only: bool) -> list[str]:
    if observation_only:
        return []
    if item.source_type == "market":
        return ["market", "technical"]
    if item.source_type == "macro":
        return ["market", "macro", "risk"]
    if item.source_type == "fundamentals":
        return ["fundamental"] if item.raw.get("period_valid") is True else []
    if item.source_type == "event":
        return ["event", "news_event"]
    if item.source_type in {"news", "filing"}:
        return ["market", "risk"] if item.raw.get("market_context") is True else ["news_event"]
    return []


def _dedupe_items(items: list[SourceItem]) -> list[SourceItem]:
    unique: dict[str, SourceItem] = {}
    for item in items:
        if item.url:
            key = item.url
        elif item.external_id:
            key = f"{item.provider}:{item.external_id}"
        else:
            key = item.id
        unique[key] = item
    return sorted(
        unique.values(), key=lambda item: (item.published_at or "", item.id), reverse=True
    )


def _warnings(rows: list[dict[str, object]], regime: dict[str, object]) -> list[str]:
    warnings = ["本報告為研究用途，不包含交易執行、部位大小或資產配置。"]
    missing = [row["symbol"] for row in rows if not row["market_metrics"]]
    if missing:
        warnings.append("缺少有效行情：" + ", ".join(str(symbol) for symbol in missing) + "。")
    if float(regime["coverage"]) < 1:
        warnings.append("市場環境指標覆蓋不完整。")
    return warnings


def _macro_snapshot(items: list[SourceItem]) -> dict[str, dict[str, object]]:
    result: dict[str, dict[str, object]] = {}
    for item in items:
        if item.provider != "fred" or not item.external_id:
            continue
        result[item.external_id] = {
            "value": item.raw.get("latest_value"),
            "change": item.raw.get("change"),
            "date": item.published_at,
            "source_id": item.id,
        }
    return result
