"""Thin adapter over analytics/factors.py's continuous factor library.

This module used to compute scores itself from hand-bucketed dimensions
({-100,-50,0,50,100} per dimension). It now only: (1) picks a weight
profile (tactical vs. strategic), (2) special-cases SPY's self-relative-
strength, (3) formats the Chinese trigger/invalidation condition text, and
(4) shapes the result dict the report/email layers already expect. All
factor computation, standardization, and score/confidence math live in
analytics/factors.py, which is shared with the calibration backtest.
"""

from __future__ import annotations

from collections.abc import Mapping

from trading_advisor.analytics import factors
from trading_advisor.models import FactorSnapshot

TACTICAL_WEIGHTS = dict(factors.DEFAULT_FACTOR_WEIGHTS)
STRATEGIC_WEIGHTS = dict(factors.STRATEGIC_FACTOR_WEIGHTS)


def build_tactical_signal(
    symbol: str,
    metrics: Mapping[str, float | str],
    *,
    factor_snapshot: FactorSnapshot,
    market_regime: str,
    weights: Mapping[str, float] | None = None,
    reliability: float = 0.5,
    freshness: float = 1.0,
) -> dict[str, object]:
    result = _build_signal(
        symbol,
        factor_snapshot=factor_snapshot,
        market_regime=market_regime,
        weights=weights or TACTICAL_WEIGHTS,
        reliability=reliability,
        freshness=freshness,
    )
    trigger_condition, invalidation_condition = _observation_conditions(result["stance"], metrics)
    result["trigger_condition"] = trigger_condition
    result["invalidation_condition"] = invalidation_condition
    return result


def build_strategic_signal(
    symbol: str,
    *,
    factor_snapshot: FactorSnapshot,
    market_regime: str,
    weights: Mapping[str, float] | None = None,
    reliability: float = 0.5,
    freshness: float = 1.0,
) -> dict[str, object]:
    return _build_signal(
        symbol,
        factor_snapshot=factor_snapshot,
        market_regime=market_regime,
        weights=weights or STRATEGIC_WEIGHTS,
        reliability=reliability,
        freshness=freshness,
    )


def _build_signal(
    symbol: str,
    *,
    factor_snapshot: FactorSnapshot,
    market_regime: str,
    weights: Mapping[str, float],
    reliability: float,
    freshness: float,
) -> dict[str, object]:
    normalized_symbol = symbol.strip().upper()
    standardized = dict(factor_snapshot.standardized)
    excluded: set[str] = set()
    if normalized_symbol == "SPY":
        standardized["rel_strength_63d"] = None
        excluded.add("rel_strength_63d")
    coverage = _coverage(standardized, weights=weights, excluded=excluded)
    score = factors.composite_score(standardized, weights=weights)
    strength = factors.composite_strength(standardized, weights=weights)
    stance = map_stance(score, coverage=coverage)
    regime_dampener, regime_note = factors.regime_confidence_dampener(
        score=score, market_regime=market_regime
    )
    confidence = factors.composite_confidence(
        coverage=coverage,
        strength=strength,
        reliability=reliability,
        freshness=freshness,
        regime_dampener=regime_dampener,
    )
    return {
        "symbol": normalized_symbol,
        "score": score,
        "stance": stance,
        "confidence": confidence,
        "coverage": coverage,
        "dimensions": standardized,
        "regime_note": regime_note,
    }


def _coverage(
    standardized: Mapping[str, float | None],
    *,
    weights: Mapping[str, float],
    excluded: set[str],
) -> float:
    # Only factors this weight profile actually uses count toward coverage.
    # A factor at weight 0 (e.g. xs_rank_momentum/earnings_surprise_pead,
    # which nothing currently supplies peer/earnings data for -- see
    # analytics/factors.py's module docstring) can never be "missing" in a
    # way that should force watch; without this an ETF with no fundamentals
    # could never clear the 0.75 coverage bar even with a strong price
    # signal, since quality_gpa/fcf_yield_cont/balance_cont would always be
    # None for it.
    names = [
        name for name in factors.FACTOR_NAMES if name not in excluded and weights.get(name, 0.0) > 0
    ]
    if not names:
        return 0.0
    covered = sum(1 for name in names if standardized.get(name) is not None)
    return round(covered / len(names), 3)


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


def map_stance(score: float, *, coverage: float) -> str:
    if coverage < 0.75:
        return "watch"
    if score >= 25:
        return "buy"
    if score <= -25:
        return "sell"
    return "watch"
