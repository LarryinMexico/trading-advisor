import json
from datetime import date, timedelta
from pathlib import Path
from runpy import run_path

import pytest

from trading_advisor.analytics.calibration import (
    evaluate_walk_forward,
    evaluate_walk_forward_v2,
    load_calibration_status,
)
from trading_advisor.models import MarketBar

_SCRIPT_HELPERS = run_path(
    str(Path(__file__).resolve().parents[1] / "scripts/calibrate_quant_scores.py")
)
_default_output_for_model = _SCRIPT_HELPERS["_default_output_for_model"]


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
    # A steady constant-drift synthetic series intentionally does not force
    # an extreme buy/sell classification under the new time-series
    # self-relative standardization (analytics/factors.py): a factor's
    # z-score reflects how unusual today's reading is *relative to that
    # symbol's own history*, not an absolute momentum threshold, so a
    # smoothly trending fixture can legitimately stay near z=0 and never
    # cross the buy/sell score cutoff. rank_ic > 0 is still the meaningful
    # "no lookahead, scores correlate with subsequent returns" check.
    assert manifest["metrics"]["5d"]["rank_ic"] > 0
    for hit_rate in (
        manifest["metrics"]["5d"]["buy_hit_rate"],
        manifest["metrics"]["5d"]["sell_hit_rate"],
    ):
        assert hit_rate is None or 0.0 <= hit_rate <= 1.0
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


def test_v2_walk_forward_records_next_open_excess_return_contract() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
    }

    manifest = evaluate_walk_forward_v2(
        bars,
        watchlist=["AAA", "BBB"],
        train_days=60,
        test_days=20,
        horizons=(5, 20),
    )

    assert manifest["model_version"] == "deterministic-quant-v2"
    assert manifest["evaluation_scope"] == "price-volume-only-shadow"
    assert manifest["shadow_mode"] is True
    assert manifest["live_signal_enabled"] is False
    assert manifest["timing"] == {
        "signal": "close_t",
        "entry": "next_session_open",
        "outcomes": ["5d_close", "20d_close"],
        "return_types": ["absolute", "excess_vs_spy"],
    }
    assert manifest["cost_bps"] == [0, 10, 25]
    assert manifest["sample_count"] > 0
    assert manifest["metrics"]["20d"]["rank_ic"] is not None


def test_v2_walk_forward_locks_train_only_weights_before_test_scores() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
        "CCC": _bars("CCC", daily_step=0.6),
    }

    manifest = evaluate_walk_forward_v2(
        bars,
        watchlist=["AAA", "BBB", "CCC"],
        train_days=60,
        test_days=20,
        horizons=(5, 20),
    )

    assert manifest["folds"]
    for fold in manifest["folds"]:
        assert fold["thresholds_from"] == "train"
        assert fold["weight_fit_window"]["train_end"] < fold["test_start"]
        weights = fold["feature_weights"]
        assert weights
        assert all(weight <= 0.35 for weight in weights.values())
        assert sum(weights.values()) == pytest.approx(1.0)


def test_v2_manifest_stays_shadow_until_strict_gates_pass() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
    }

    manifest = evaluate_walk_forward_v2(
        bars,
        watchlist=["AAA", "BBB"],
        train_days=60,
        test_days=20,
        horizons=(5, 20),
    )

    assert manifest["predictive_value_status"] in {"failed", "insufficient"}
    assert manifest["shadow_mode"] is True
    assert manifest["live_signal_enabled"] is False
    gates = manifest["gates"]
    assert gates["required_folds"]["required"] == 12
    assert gates["extreme_bucket_samples"]["required_each"] == 300
    assert gates["failure_reasons"]


def test_v2_records_cost_sensitive_strong_minus_weak_gate() -> None:
    bars = {
        "SPY": _bars("SPY", daily_step=0.2),
        "AAA": _bars("AAA", daily_step=1.0),
        "BBB": _bars("BBB", daily_step=-0.3),
        "CCC": _bars("CCC", daily_step=0.6),
    }

    manifest = evaluate_walk_forward_v2(
        bars,
        watchlist=["AAA", "BBB", "CCC"],
        train_days=60,
        test_days=20,
        horizons=(5, 20),
    )

    cost_metrics = manifest["metrics"]["20d"]["cost_bps"]
    assert set(cost_metrics) == {"0", "10", "25"}
    assert "strong_minus_weak_net_excess_return" in cost_metrics["25"]
    assert manifest["gates"]["strong_minus_weak_20d_25bps"]["cost_bps"] == 25


def test_v2_calibration_script_defaults_to_shadow_artifact_path() -> None:
    assert (
        _default_output_for_model("deterministic-quant-v1").name == "quant-calibration-latest.json"
    )
    assert (
        _default_output_for_model("deterministic-quant-v2").name
        == "quant-calibration-v2-shadow.json"
    )


def test_calibration_manifest_status_is_validated_before_use(tmp_path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(
        json.dumps(
            {
                "model_version": "deterministic-quant-v1",
                "history_end": "2026-07-01",
                "predictive_value_status": "failed",
            }
        )
    )

    assert load_calibration_status(path, as_of_date="2026-07-09") == "failed"

    path.write_text(
        json.dumps(
            {
                "model_version": "deterministic-quant-v1",
                "history_end": "2026-07-01",
                "predictive_value_status": "unknown",
            }
        )
    )
    with pytest.raises(ValueError, match="calibration status"):
        load_calibration_status(path, as_of_date="2026-07-09")


def test_calibration_manifest_rejects_wrong_model_and_expires_old_history(tmp_path) -> None:
    path = tmp_path / "calibration.json"
    path.write_text(
        json.dumps(
            {
                "model_version": "deterministic-quant-v2",
                "history_end": "2026-07-01",
                "predictive_value_status": "validated",
            }
        )
    )
    with pytest.raises(ValueError, match="model version"):
        load_calibration_status(path, as_of_date="2026-07-09")

    path.write_text(
        json.dumps(
            {
                "model_version": "deterministic-quant-v1",
                "history_end": "2026-01-01",
                "predictive_value_status": "validated",
            }
        )
    )
    # An expired-but-otherwise-valid manifest fails closed as "stale", never
    # back to "unvalidated" (which would let rule-based buy/sell labels
    # through again).
    assert load_calibration_status(path, as_of_date="2026-07-09") == "stale"

    path.write_text(
        json.dumps(
            {
                "model_version": "deterministic-quant-v1",
                "history_end": "2026-01-01",
                "predictive_value_status": "unknown",
            }
        )
    )
    with pytest.raises(ValueError, match="calibration status"):
        load_calibration_status(path, as_of_date="2026-07-09")


def _bars(symbol: str, *, daily_step: float, days: int = 400) -> list[MarketBar]:
    # analytics/factors.py factors need deep history (mom_12_1 alone needs
    # 273 bars) to warm up and reach the >=0.75 coverage map_stance requires
    # for a buy/sell classification, not just a raw score.
    # A high starting price keeps a declining fixture (e.g. BBB) well clear
    # of the max(10.0, ...) floor -- hitting that floor mid-series turns a
    # decline into a sudden flat/flattening move, which the new time-series
    # self-relative standardization correctly reads as a bullish surprise
    # relative to the stock's own (declining) recent history. That's a
    # fixture artifact, not a real signal, so keep prices away from it.
    start = date(2025, 1, 1)
    bars: list[MarketBar] = []
    for index in range(days):
        close = max(10.0, 200.0 + index * daily_step)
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
