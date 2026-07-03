import json
from datetime import date, timedelta

import pytest

from trading_advisor.analytics.calibration import evaluate_walk_forward, load_calibration_status
from trading_advisor.models import MarketBar


def test_walk_forward_calibration_computes_forward_returns_without_lookahead() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
    }

    manifest = evaluate_walk_forward(
        bars,
        watchlist=["AAA", "BBB"],
        core_symbols=["SPY"],
        sector_symbols=[],
        train_days=60,
        test_days=20,
        horizons=(5, 20),
    )

    assert manifest["model_version"] == "deterministic-quant-v1"
    assert manifest["evaluation_scope"] == "price-regime-only"
    assert manifest["sample_count"] > 0
    assert manifest["metrics"]["5d"]["rank_ic"] > 0
    assert manifest["metrics"]["5d"]["buy_hit_rate"] == 1.0
    assert manifest["metrics"]["5d"]["sell_hit_rate"] == 1.0
    assert manifest["last_signal_date"] <= bars["SPY"][-21].date
    assert manifest["folds"]


def test_walk_forward_calibration_reports_score_bucket_samples() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
    }

    manifest = evaluate_walk_forward(
        bars,
        watchlist=["AAA", "BBB"],
        core_symbols=["SPY"],
        sector_symbols=[],
        train_days=60,
        test_days=20,
        horizons=(5,),
    )

    buckets = manifest["metrics"]["5d"]["score_buckets"]
    assert sum(bucket["sample_count"] for bucket in buckets.values()) == manifest["sample_count"]
    assert any(bucket["sample_count"] for bucket in buckets.values())


def test_calibration_manifest_status_is_validated_before_use(tmp_path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(json.dumps({"predictive_value_status": "failed"}))

    assert load_calibration_status(path) == "failed"

    path.write_text(json.dumps({"predictive_value_status": "unknown"}))
    with pytest.raises(ValueError, match="calibration status"):
        load_calibration_status(path)


def _bars(symbol: str, *, daily_step: float) -> list[MarketBar]:
    start = date(2025, 1, 1)
    bars: list[MarketBar] = []
    for index in range(180):
        close = max(10.0, 100.0 + index * daily_step)
        bars.append(
            MarketBar(
                symbol=symbol,
                date=(start + timedelta(days=index)).isoformat(),
                open=close - 0.5,
                high=close + 1.0,
                low=close - 1.0,
                close=close,
                volume=1_000_000 + index * 1_000,
                provider="fixture",
                fetched_at="2026-01-01T00:00:00Z",
            )
        )
    return bars
