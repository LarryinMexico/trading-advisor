from __future__ import annotations

from collections.abc import Mapping

TACTICAL_WEIGHTS = {
    "trend": 0.25,
    "relative_strength": 0.20,
    "momentum": 0.15,
    "volume_volatility": 0.10,
    "events": 0.20,
    "regime": 0.10,
}

STRATEGIC_WEIGHTS = {
    "growth": 0.20,
    "profitability_cashflow": 0.20,
    "balance_sheet": 0.15,
    "valuation": 0.15,
    "catalysts": 0.10,
    "medium_trend": 0.10,
    "macro": 0.10,
}


def build_tactical_signal(
    symbol: str,
    metrics: Mapping[str, float | str],
    *,
    market_regime: str,
    event_score: float,
    coverage: float,
    freshness: float,
) -> dict[str, object]:
    normalized_symbol = symbol.strip().upper()
    dimensions = {
        "trend": _trend(metrics),
        "relative_strength": (
            0.0
            if normalized_symbol == "SPY"
            else _threshold(float(metrics.get("relative_strength_20d", 0)))
        ),
        "momentum": _momentum(metrics),
        "volume_volatility": _volume_volatility(metrics),
        "events": _clamp(event_score),
        "regime": {"risk-on": 100.0, "neutral": 0.0, "risk-off": -100.0}.get(market_regime, 0.0),
    }
    active_dimensions = (
        {name: value for name, value in dimensions.items() if name != "relative_strength"}
        if normalized_symbol == "SPY"
        else dimensions
    )
    active_weight = sum(TACTICAL_WEIGHTS[name] for name in active_dimensions)
    score = round(
        sum(active_dimensions[name] * TACTICAL_WEIGHTS[name] for name in active_dimensions)
        / active_weight,
        2,
    )
    confidence = _confidence(active_dimensions, coverage=coverage, freshness=freshness)
    stance = map_stance(score, coverage=coverage)
    trigger_condition, invalidation_condition = _observation_conditions(stance, metrics)
    return {
        "symbol": normalized_symbol,
        "score": score,
        "stance": stance,
        "confidence": confidence,
        "dimensions": dimensions,
        "trigger_condition": trigger_condition,
        "invalidation_condition": invalidation_condition,
    }


def _observation_conditions(
    stance: str,
    metrics: Mapping[str, float | str],
) -> tuple[str, str]:
    high_20d = float(metrics.get("high_20d", 0))
    low_20d = float(metrics.get("low_20d", 0))
    sma50 = float(metrics.get("sma50", 0))
    if stance == "buy":
        return (
            f"收盤站上20日高點 {high_20d:.2f}，且量比高於1.20。",
            f"收盤跌破50日均線 {sma50:.2f}，或20日低點 {low_20d:.2f}。",
        )
    if stance == "sell":
        return (
            f"收盤跌破20日低點 {low_20d:.2f}，或跌破50日均線 {sma50:.2f}。",
            f"收盤收復20日高點 {high_20d:.2f}，或站回50日均線 {sma50:.2f}。",
        )
    return (
        f"等待收盤站上20日高點 {high_20d:.2f}，或跌破20日低點 {low_20d:.2f}。",
        "區間突破或跌破後重新評估。",
    )


def build_strategic_signal(
    symbol: str,
    components: Mapping[str, float],
    *,
    coverage: float,
    freshness: float,
) -> dict[str, object]:
    dimensions = {name: _clamp(float(components.get(name, 0.0))) for name in STRATEGIC_WEIGHTS}
    score = round(sum(dimensions[name] * weight for name, weight in STRATEGIC_WEIGHTS.items()), 2)
    return {
        "symbol": symbol.strip().upper(),
        "score": score,
        "stance": map_stance(score, coverage=coverage),
        "confidence": _confidence(dimensions, coverage=coverage, freshness=freshness),
        "dimensions": dimensions,
    }


def derive_strategic_components(
    fundamentals: Mapping[str, float | None],
    *,
    tactical_score: float,
    event_score: float,
    market_regime: str,
) -> tuple[dict[str, float], float]:
    components: dict[str, float] = {}
    available = 0
    revenue_yoy = fundamentals.get("revenue_yoy_pct")
    if revenue_yoy is not None:
        components["growth"] = _growth(float(revenue_yoy))
        available += 1
    else:
        components["growth"] = 0.0
    fcf = fundamentals.get("free_cash_flow_ttm")
    net_income = fundamentals.get("net_income_ttm")
    if fcf is not None or net_income is not None:
        values = [
            100.0 if value is not None and value > 0 else -100.0 for value in (fcf, net_income)
        ]
        components["profitability_cashflow"] = sum(values) / len(values)
        available += 1
    else:
        components["profitability_cashflow"] = 0.0
    net_cash = fundamentals.get("net_cash")
    if net_cash is not None:
        components["balance_sheet"] = 100.0 if net_cash >= 0 else -50.0
        available += 1
    else:
        components["balance_sheet"] = 0.0
    valuation_values: list[float] = []
    pe = fundamentals.get("price_to_earnings")
    if pe is not None:
        valuation_values.append(_pe_score(float(pe)))
    fcf_yield = fundamentals.get("free_cash_flow_yield_pct")
    if fcf_yield is not None:
        valuation_values.append(_fcf_yield_score(float(fcf_yield)))
    components["valuation"] = (
        sum(valuation_values) / len(valuation_values) if valuation_values else 0.0
    )
    if valuation_values:
        available += 1
    components["catalysts"] = _clamp(event_score)
    if event_score:
        available += 1
    components["medium_trend"] = _clamp(tactical_score)
    available += 1
    components["macro"] = {
        "risk-on": 100.0,
        "neutral": 0.0,
        "risk-off": -100.0,
    }.get(market_regime, 0.0)
    available += 1
    return components, available / len(STRATEGIC_WEIGHTS)


def map_stance(score: float, *, coverage: float) -> str:
    if coverage < 0.75:
        return "watch"
    if score >= 25:
        return "buy"
    if score <= -25:
        return "sell"
    return "watch"


def _trend(metrics: Mapping[str, float | str]) -> float:
    close = float(metrics.get("close", 0))
    sma20 = float(metrics.get("sma20", 0))
    sma50 = float(metrics.get("sma50", 0))
    if close > sma20 > sma50:
        return 100.0
    if close > sma20:
        return 50.0
    if close < sma20 < sma50:
        return -100.0
    if close < sma20:
        return -50.0
    return 0.0


def _threshold(value: float) -> float:
    if value >= 5:
        return 100.0
    if value > 0:
        return 50.0
    if value <= -5:
        return -100.0
    if value < 0:
        return -50.0
    return 0.0


def _momentum(metrics: Mapping[str, float | str]) -> float:
    return5 = float(metrics.get("return_5d", 0))
    return20 = float(metrics.get("return_20d", 0))
    if return5 > 0 and return20 > 0:
        return 100.0
    if return5 < 0 and return20 < 0:
        return -100.0
    return 0.0


def _volume_volatility(metrics: Mapping[str, float | str]) -> float:
    volume_ratio = float(metrics.get("volume_ratio_20d", 1))
    momentum = float(metrics.get("return_5d", 0))
    volatility = float(metrics.get("realized_volatility_20d", 0))
    score = 0.0
    if volume_ratio >= 1.5:
        score = 100.0 if momentum > 0 else -100.0 if momentum < 0 else 0.0
    if volatility > 60:
        score -= 50.0
    return _clamp(score)


def _confidence(
    dimensions: Mapping[str, float],
    *,
    coverage: float,
    freshness: float,
) -> float:
    agreement = signal_agreement(dimensions)
    return round(min(0.95, max(0.0, coverage * freshness * agreement)), 2)


def signal_agreement(dimensions: Mapping[str, float]) -> float:
    non_zero = [value for value in dimensions.values() if value]
    if not non_zero:
        return 0.5
    positive = sum(value > 0 for value in non_zero)
    negative = sum(value < 0 for value in non_zero)
    return max(positive, negative) / len(non_zero)


def _clamp(value: float) -> float:
    return max(-100.0, min(100.0, value))


def _growth(value: float) -> float:
    if value >= 20:
        return 100.0
    if value > 0:
        return 50.0
    if value <= -10:
        return -100.0
    return -50.0


def _pe_score(value: float) -> float:
    if value <= 0:
        return -100.0
    if value <= 25:
        return 50.0
    if value <= 50:
        return 0.0
    return -50.0


def _fcf_yield_score(value: float) -> float:
    if value >= 4:
        return 100.0
    if value > 0:
        return 50.0
    return -50.0
