from trading_advisor.analytics.scoring import build_tactical_signal, map_stance


def test_tactical_signal_uses_weighted_dimensions_and_conditions() -> None:
    metrics = {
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


def test_stance_is_watch_when_coverage_is_insufficient() -> None:
    assert map_stance(80.0, coverage=0.5) == "watch"


def test_neutral_stance_is_watch_without_portfolio_holdings() -> None:
    assert map_stance(0.0, coverage=1.0) == "watch"
