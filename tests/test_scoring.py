from trading_advisor.analytics.scoring import build_tactical_signal, map_stance


def _base_metrics() -> dict[str, float | str]:
    return {
        "close": 120.0,
        "sma20": 112.0,
        "sma50": 105.0,
        "return_5d": 6.0,
        "return_20d": 15.0,
        "relative_strength_20d": 8.0,
        "volume_ratio_20d": 1.6,
        "realized_volatility_20d": 35.0,
        "high_20d": 121.0,
        "low_20d": 98.0,
        "atr14": 4.0,
        "latest_date": "2026-06-30",
    }


def test_tactical_signal_uses_weighted_dimensions_and_conditions() -> None:
    metrics = _base_metrics()

    signal = build_tactical_signal(
        "NVDA",
        metrics,
        market_regime="risk-on",
        event_score=50.0,
        coverage=1.0,
        freshness=1.0,
    )

    assert signal["score"] >= 25
    assert signal["stance"] == "buy"
    assert signal["confidence"] > 0.7
    assert "121.00" in signal["trigger_condition"]
    assert "105.00" in signal["invalidation_condition"]


def test_buy_signal_keeps_breakout_trigger() -> None:
    signal = build_tactical_signal(
        "NVDA",
        _base_metrics(),
        market_regime="risk-on",
        event_score=50.0,
        coverage=1.0,
        freshness=1.0,
    )

    assert signal["stance"] == "buy"
    assert "站上20日高點 121.00" in signal["trigger_condition"]
    assert "跌破50日均線 105.00" in signal["invalidation_condition"]


def test_sell_signal_uses_downside_trigger_and_upside_invalidation() -> None:
    metrics = {
        **_base_metrics(),
        "close": 94.0,
        "sma20": 110.0,
        "sma50": 105.0,
        "return_5d": -8.0,
        "return_20d": -15.0,
        "relative_strength_20d": -12.0,
        "volume_ratio_20d": 1.4,
    }

    signal = build_tactical_signal(
        "NVDA",
        metrics,
        market_regime="risk-off",
        event_score=-50.0,
        coverage=1.0,
        freshness=1.0,
    )

    assert signal["stance"] == "sell"
    assert "跌破20日低點 98.00" in signal["trigger_condition"]
    assert "收復20日高點 121.00" in signal["invalidation_condition"]


def test_watch_signal_uses_neutral_observation_conditions() -> None:
    metrics = {
        **_base_metrics(),
        "close": 108.0,
        "sma20": 110.0,
        "sma50": 105.0,
        "return_5d": 0.2,
        "return_20d": 0.1,
        "relative_strength_20d": 0.0,
        "volume_ratio_20d": 1.0,
    }

    signal = build_tactical_signal(
        "NVDA",
        metrics,
        market_regime="neutral",
        event_score=0.0,
        coverage=1.0,
        freshness=1.0,
    )

    assert signal["stance"] == "watch"
    assert "等待收盤站上20日高點 121.00" in signal["trigger_condition"]
    assert "跌破20日低點 98.00" in signal["trigger_condition"]
    assert "區間突破或跌破後重新評估" in signal["invalidation_condition"]


def test_spy_does_not_score_self_relative_strength() -> None:
    signal = build_tactical_signal(
        "SPY",
        _base_metrics(),
        market_regime="neutral",
        event_score=0.0,
        coverage=1.0,
        freshness=1.0,
    )

    assert signal["dimensions"]["relative_strength"] == 0.0
    active_weights = {
        "trend": 0.25,
        "momentum": 0.15,
        "volume_volatility": 0.10,
        "events": 0.20,
        "regime": 0.10,
    }
    expected = sum(signal["dimensions"][name] * weight for name, weight in active_weights.items())
    assert signal["score"] == round(expected / sum(active_weights.values()), 2)


def test_stance_is_watch_when_coverage_is_insufficient() -> None:
    assert map_stance(80.0, coverage=0.5) == "watch"


def test_neutral_stance_is_watch_without_portfolio_holdings() -> None:
    assert map_stance(0.0, coverage=1.0) == "watch"
