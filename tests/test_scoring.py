import math

from trading_advisor.analytics import factors
from trading_advisor.analytics.scoring import (
    build_strategic_signal,
    build_tactical_signal,
    map_stance,
)
from trading_advisor.models import FactorSnapshot


def _base_metrics() -> dict[str, float | str]:
    return {
        "close": 120.0,
        "sma20": 112.0,
        "sma50": 105.0,
        "high_20d": 121.0,
        "low_20d": 98.0,
        "latest_date": "2026-06-30",
    }


def _snapshot(symbol: str, standardized: dict[str, float | None]) -> FactorSnapshot:
    full = dict.fromkeys(factors.FACTOR_NAMES)
    full.update(standardized)
    covered = sum(1 for value in full.values() if value is not None)
    coverage = covered / len(factors.FACTOR_NAMES)
    return FactorSnapshot(
        symbol=symbol,
        as_of="2026-06-30",
        raw=dict(full),
        standardized=full,
        coverage=round(coverage, 3),
        warmup_ok=dict.fromkeys(full, True),
    )


def _full_coverage_snapshot(symbol: str, *, value: float) -> FactorSnapshot:
    return _snapshot(symbol, dict.fromkeys(factors.FACTOR_NAMES, value))


def test_tactical_signal_uses_strong_positive_factors_and_conditions() -> None:
    snapshot = _full_coverage_snapshot("NVDA", value=2.0)

    signal = build_tactical_signal(
        "NVDA",
        _base_metrics(),
        factor_snapshot=snapshot,
        market_regime="risk-on",
    )

    assert signal["score"] >= 25
    assert signal["stance"] == "buy"
    assert signal["confidence"] > 0
    assert "121.00" in signal["trigger_condition"]
    assert "105.00" in signal["invalidation_condition"]


def test_buy_signal_keeps_breakout_trigger() -> None:
    snapshot = _full_coverage_snapshot("NVDA", value=2.0)

    signal = build_tactical_signal(
        "NVDA",
        _base_metrics(),
        factor_snapshot=snapshot,
        market_regime="risk-on",
    )

    assert signal["stance"] == "buy"
    assert "站上20日高點 121.00" in signal["trigger_condition"]
    assert "跌破50日均線 105.00" in signal["invalidation_condition"]


def test_sell_signal_uses_downside_trigger_and_upside_invalidation() -> None:
    snapshot = _full_coverage_snapshot("NVDA", value=-2.0)

    signal = build_tactical_signal(
        "NVDA",
        _base_metrics(),
        factor_snapshot=snapshot,
        market_regime="risk-off",
    )

    assert signal["stance"] == "sell"
    assert "跌破20日低點 98.00" in signal["trigger_condition"]
    assert "收復20日高點 121.00" in signal["invalidation_condition"]


def test_watch_signal_uses_neutral_observation_conditions() -> None:
    snapshot = _full_coverage_snapshot("NVDA", value=0.0)

    signal = build_tactical_signal(
        "NVDA",
        _base_metrics(),
        factor_snapshot=snapshot,
        market_regime="neutral",
    )

    assert signal["stance"] == "watch"
    assert "等待收盤站上20日高點 121.00" in signal["trigger_condition"]
    assert "跌破20日低點 98.00" in signal["trigger_condition"]
    assert "區間突破或跌破後重新評估" in signal["invalidation_condition"]


def test_spy_does_not_score_self_relative_strength() -> None:
    snapshot = _full_coverage_snapshot("SPY", value=1.0)

    signal = build_tactical_signal(
        "SPY",
        _base_metrics(),
        factor_snapshot=snapshot,
        market_regime="neutral",
    )

    assert signal["dimensions"]["rel_strength_63d"] is None
    # All remaining factors are still at z=1.0, so the weighted mean is still
    # exactly 1.0 once renormalized over the available (non-excluded) ones.
    expected = round(100 * math.tanh(1.0 / 1.5), 2)
    assert signal["score"] == expected
    # coverage excludes the dropped factor from the denominator too.
    assert signal["coverage"] == round(
        sum(1 for name in factors.FACTOR_NAMES if name != "rel_strength_63d")
        / (len(factors.FACTOR_NAMES) - 1),
        3,
    )


def test_strategic_signal_uses_strategic_weight_profile() -> None:
    snapshot = _full_coverage_snapshot("MSFT", value=1.5)

    tactical = build_tactical_signal(
        "MSFT", _base_metrics(), factor_snapshot=snapshot, market_regime="neutral"
    )
    strategic = build_strategic_signal("MSFT", factor_snapshot=snapshot, market_regime="neutral")

    # Same underlying factor snapshot, different weight profiles -- scores
    # need not match, but both should be directionally positive here.
    assert tactical["score"] > 0
    assert strategic["score"] > 0
    assert strategic["dimensions"] == tactical["dimensions"]


def test_low_coverage_forces_watch_regardless_of_score() -> None:
    snapshot = _snapshot("NVDA", {"mom_12_1": 3.0})  # only one of many factors available

    signal = build_tactical_signal(
        "NVDA", _base_metrics(), factor_snapshot=snapshot, market_regime="neutral"
    )

    assert signal["coverage"] < 0.75
    assert signal["stance"] == "watch"


def test_stance_is_watch_when_coverage_is_insufficient() -> None:
    assert map_stance(80.0, coverage=0.5) == "watch"


def test_neutral_stance_is_watch_without_portfolio_holdings() -> None:
    assert map_stance(0.0, coverage=1.0) == "watch"
