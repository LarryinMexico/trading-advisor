from __future__ import annotations

import json
import math
import random
import statistics
from collections import defaultdict
from collections.abc import Iterable
from datetime import date
from pathlib import Path

from trading_advisor.analytics import factors
from trading_advisor.analytics.market import compute_market_metrics, compute_market_regime
from trading_advisor.analytics.scoring import build_tactical_signal
from trading_advisor.models import MarketBar

SCORE_BUCKETS = (
    ("strong_sell", -math.inf, -50.0),
    ("sell", -50.0, -25.0),
    ("watch", -25.0, 25.0),
    ("buy", 25.0, 50.0),
    ("strong_buy", 50.0, math.inf),
)

V2_COST_BPS = (0, 10, 25)


def load_calibration_status(
    path: Path | None,
    *,
    as_of_date: str | None = None,
    expected_model_version: str = "deterministic-quant-v1",
    max_age_days: int = 90,
) -> str:
    """Load the live-gating calibration status.

    `path is None` means no manifest has ever been produced -- genuinely
    "we have never validated this," which is why that case alone returns
    "unvalidated" (the one status that still allows rule-based buy/sell
    labels through _signal_label). An *expired* manifest is a different,
    worse situation: it means calibration ran, and it either passed or
    failed, but nobody has re-run it recently enough to trust that
    conclusion still holds. That must fail closed as "stale" -- callers
    (reports/evidence_first.py) treat "stale" exactly like "failed," never
    falling back to a status that permits live signals.

    `expected_model_version` still defaults to v1: the committed
    data/artifacts/quant-calibration-latest.json is v1-versioned, and the
    live daily/weekly pipeline calls this with no override. Cutting the
    live default over to v2 is a deployment step (regenerate a v2 manifest
    against backfilled calibration_universe.yml history, confirm it either
    validates or fails closed, then update the pipeline call sites) --
    doing it in this signature alone, with no v2 artifact yet on disk,
    would make load_calibration_status raise on every scheduled run instead
    of gracefully reporting "unvalidated"/"stale".
    """
    if path is None:
        return "unvalidated"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("calibration manifest must be an object")
    model_version = str(payload.get("model_version", ""))
    if model_version != expected_model_version:
        raise ValueError("calibration model version is invalid")
    status = str(payload.get("predictive_value_status", ""))
    if status not in {"validated", "failed", "insufficient"}:
        raise ValueError("calibration status is invalid")
    if _manifest_is_too_old(payload, as_of_date=as_of_date, max_age_days=max_age_days):
        return "stale"
    return status


def _manifest_is_too_old(
    payload: dict[str, object],
    *,
    as_of_date: str | None,
    max_age_days: int,
) -> bool:
    history_end = payload.get("history_end")
    if not isinstance(history_end, str):
        return True
    try:
        history_end_date = date.fromisoformat(history_end)
        current_date = date.fromisoformat(as_of_date) if as_of_date else date.today()
    except ValueError:
        return True
    return (current_date - history_end_date).days > max_age_days


def evaluate_walk_forward(
    bars_by_symbol: dict[str, list[MarketBar]],
    *,
    watchlist: list[str],
    core_symbols: list[str],
    sector_symbols: list[str],
    train_days: int = 252,
    test_days: int = 63,
    horizons: tuple[int, ...] = (5, 20),
) -> dict[str, object]:
    if not horizons or min(horizons) <= 0:
        raise ValueError("calibration horizons must be positive")
    ordered = {
        symbol: sorted(values, key=lambda bar: bar.date)
        for symbol, values in bars_by_symbol.items()
        if values
    }
    benchmark = ordered.get("SPY")
    if benchmark is None:
        raise ValueError("SPY history is required for calibration")
    signal_dates = _eligible_signal_dates(benchmark, max_horizon=max(horizons))
    folds = _walk_forward_folds(signal_dates, train_days=train_days, test_days=test_days)
    evaluation_dates = {value for fold in folds for value in fold["test_dates"]}
    observations = _signal_observations(
        ordered,
        watchlist=watchlist,
        market_symbols=list(dict.fromkeys([*core_symbols, *sector_symbols])),
        signal_dates=evaluation_dates,
        horizons=horizons,
    )
    metrics = {
        f"{horizon}d": _horizon_metrics(observations, horizon=horizon) for horizon in horizons
    }
    serialized_folds = [
        {
            "train_start": fold["train_dates"][0],
            "train_end": fold["train_dates"][-1],
            "test_start": fold["test_dates"][0],
            "test_end": fold["test_dates"][-1],
            "sample_count": sum(
                observation["date"] in set(fold["test_dates"]) for observation in observations
            ),
        }
        for fold in folds
    ]
    return {
        "model_version": "deterministic-quant-v1",
        "evaluation_scope": "price-regime-only",
        "history_start": benchmark[0].date,
        "history_end": benchmark[-1].date,
        "first_signal_date": min(evaluation_dates) if evaluation_dates else None,
        "last_signal_date": max(evaluation_dates) if evaluation_dates else None,
        "sample_count": len(observations),
        "horizons": list(horizons),
        "metrics": metrics,
        "folds": serialized_folds,
        "weights_adjusted": False,
    }


def evaluate_walk_forward_v2(
    bars_by_symbol: dict[str, list[MarketBar]],
    *,
    watchlist: list[str],
    train_days: int = 252,
    test_days: int = 63,
    horizons: tuple[int, ...] = (5, 20),
) -> dict[str, object]:
    """Evaluate deterministic-quant-v2 as a shadow-only, price/volume model.

    The v2 contract intentionally does not feed live report stances yet. It
    records train-only weights, next-session-open entry outcomes, cost
    sensitivity, and strict validation gates so a weak historical result cannot
    be displayed as a validated trading signal.
    """

    if not horizons or min(horizons) <= 0:
        raise ValueError("calibration horizons must be positive")
    ordered = {
        symbol: sorted(values, key=lambda bar: bar.date)
        for symbol, values in bars_by_symbol.items()
        if values
    }
    benchmark = ordered.get("SPY")
    if benchmark is None:
        raise ValueError("SPY history is required for calibration")
    max_horizon = max(horizons)
    signal_dates = _eligible_signal_dates(benchmark, max_horizon=max_horizon)
    folds = _walk_forward_folds(signal_dates, train_days=train_days, test_days=test_days)
    observations = _v2_observations(
        ordered,
        watchlist=watchlist,
        signal_dates=set(signal_dates),
        horizons=horizons,
    )
    by_date = _observations_by_date(observations)
    scored_observations: list[dict[str, object]] = []
    serialized_folds: list[dict[str, object]] = []
    for fold in folds:
        train_label_dates = fold["train_dates"][:-max_horizon]
        train_observations = [
            observation
            for signal_date in train_label_dates
            for observation in by_date.get(signal_date, [])
        ]
        if not train_observations:
            continue
        weights = _v2_train_weights(
            train_observations, horizon=20 if 20 in horizons else horizons[-1]
        )
        train_scores = [_v2_score(observation, weights) for observation in train_observations]
        thresholds = _v2_thresholds(train_scores)
        test_observations = [
            observation
            for signal_date in fold["test_dates"]
            for observation in by_date.get(signal_date, [])
        ]
        fold_scored: list[dict[str, object]] = []
        for observation in test_observations:
            score = _v2_score(observation, weights)
            label = _v2_score_label(score, thresholds)
            fold_scored.append({**observation, "score": score, "bucket": label})
        scored_observations.extend(fold_scored)
        serialized_folds.append(
            {
                "train_start": train_label_dates[0] if train_label_dates else None,
                "train_end": train_label_dates[-1] if train_label_dates else None,
                "test_start": fold["test_dates"][0],
                "test_end": fold["test_dates"][-1],
                "sample_count": len(fold_scored),
                "thresholds_from": "train",
                "thresholds": thresholds,
                "weight_fit_window": {
                    "train_start": train_label_dates[0] if train_label_dates else None,
                    "train_end": train_label_dates[-1] if train_label_dates else None,
                },
                "feature_weights": weights,
            }
        )
    metrics = {
        f"{horizon}d": _v2_horizon_metrics(scored_observations, horizon=horizon)
        for horizon in horizons
    }
    gates = _v2_gates(scored_observations, serialized_folds, metrics)
    status = _v2_predictive_value_status(gates)
    # The last fold's IC-fitted weights are what production would freeze and
    # use going forward (the most recent, most information-rich training
    # window) -- kept here even while shadow_mode/live_signal_enabled stay
    # False, so promotion is just flipping those flags once gates pass.
    frozen_weights = serialized_folds[-1]["feature_weights"] if serialized_folds else {}
    return {
        "model_version": "deterministic-quant-v2",
        "evaluation_scope": "price-volume-only-shadow",
        "shadow_mode": True,
        "live_signal_enabled": False,
        "history_start": benchmark[0].date,
        "history_end": benchmark[-1].date,
        "first_signal_date": min((item["date"] for item in scored_observations), default=None),
        "last_signal_date": max((item["date"] for item in scored_observations), default=None),
        "sample_count": len(scored_observations),
        "horizons": list(horizons),
        "factors": list(factors.FACTOR_NAMES),
        "weights": frozen_weights,
        "cost_bps": list(V2_COST_BPS),
        "timing": {
            "signal": "close_t",
            "entry": "next_session_open",
            "outcomes": [f"{horizon}d_close" for horizon in horizons],
            "return_types": ["absolute", "excess_vs_spy"],
        },
        "metrics": metrics,
        "folds": serialized_folds,
        "gates": gates,
        "predictive_value_status": status,
    }


def _eligible_signal_dates(bars: list[MarketBar], *, max_horizon: int) -> list[str]:
    if len(bars) < 50 + max_horizon:
        raise ValueError("insufficient market history for calibration")
    return [bar.date for bar in bars[49:-max_horizon]]


def _walk_forward_folds(
    dates: list[str],
    *,
    train_days: int,
    test_days: int,
) -> list[dict[str, list[str]]]:
    if train_days < 50 or test_days <= 0:
        raise ValueError("walk-forward windows are invalid")
    folds: list[dict[str, list[str]]] = []
    test_start = train_days
    while test_start < len(dates):
        test_end = min(len(dates), test_start + test_days)
        test_dates = dates[test_start:test_end]
        if not test_dates:
            break
        folds.append(
            {
                "train_dates": dates[:test_start],
                "test_dates": test_dates,
            }
        )
        test_start = test_end
    if not folds:
        raise ValueError("history does not contain a complete walk-forward fold")
    return folds


def _signal_observations(
    ordered: dict[str, list[MarketBar]],
    *,
    watchlist: list[str],
    market_symbols: list[str],
    signal_dates: set[str],
    horizons: tuple[int, ...],
) -> list[dict[str, object]]:
    by_symbol_date = {
        symbol: {bar.date: index for index, bar in enumerate(values)}
        for symbol, values in ordered.items()
    }
    benchmark = ordered["SPY"]
    # Precomputed once per symbol and reused across every signal date for
    # that symbol -- this is the same compute_raw_factor_series/
    # standardize_snapshot pair reports/evidence_first.py uses in
    # production, so the backtest can never silently diverge from what a
    # live report would have scored on the same bars.
    raw_series_by_symbol = {
        symbol: factors.compute_raw_factor_series(
            ordered[symbol], benchmark_bars=None if symbol == "SPY" else benchmark
        )
        for symbol in watchlist
        if symbol in ordered
    }
    observations: list[dict[str, object]] = []
    for signal_date in sorted(signal_dates):
        market_metrics: dict[str, dict[str, float | str]] = {}
        for symbol in market_symbols:
            index = by_symbol_date.get(symbol, {}).get(signal_date)
            if index is None or index < 49:
                continue
            market_metrics[symbol] = compute_market_metrics(
                ordered[symbol][: index + 1],
                benchmark_bars=None if symbol == "SPY" else _bars_through(benchmark, signal_date),
            )
        regime = compute_market_regime(market_metrics)
        for symbol in watchlist:
            index = by_symbol_date.get(symbol, {}).get(signal_date)
            values = ordered.get(symbol)
            series = raw_series_by_symbol.get(symbol)
            if values is None or index is None or index < 49 or series is None:
                continue
            if any(index + horizon >= len(values) for horizon in horizons):
                continue
            metrics = compute_market_metrics(
                values[: index + 1],
                benchmark_bars=_bars_through(benchmark, signal_date),
            )
            factor_snapshot = factors.standardize_snapshot(series, index=index)
            signal = build_tactical_signal(
                symbol,
                metrics,
                factor_snapshot=factor_snapshot,
                market_regime=str(regime["label"]),
            )
            close = values[index].close
            observations.append(
                {
                    "date": signal_date,
                    "symbol": symbol,
                    "score": float(signal["score"]),
                    "stance": str(signal["stance"]),
                    "coverage": float(signal["coverage"]),
                    "forward_returns": {
                        horizon: ((values[index + horizon].close / close) - 1) * 100
                        for horizon in horizons
                    },
                }
            )
    return observations


def _bars_through(bars: list[MarketBar], signal_date: str) -> list[MarketBar]:
    return [bar for bar in bars if bar.date <= signal_date]


def _v2_observations(
    ordered: dict[str, list[MarketBar]],
    *,
    watchlist: list[str],
    signal_dates: set[str],
    horizons: tuple[int, ...],
) -> list[dict[str, object]]:
    benchmark = ordered["SPY"]
    by_symbol_date = {
        symbol: {bar.date: index for index, bar in enumerate(values)}
        for symbol, values in ordered.items()
    }
    # Same rationale as _signal_observations: one raw factor series per
    # symbol, reused across every signal date, computed with the exact
    # function reports/evidence_first.py calls in production.
    raw_series_by_symbol = {
        symbol: factors.compute_raw_factor_series(ordered[symbol], benchmark_bars=benchmark)
        for symbol in watchlist
        if symbol in ordered
    }
    observations: list[dict[str, object]] = []
    for signal_date in sorted(signal_dates):
        benchmark_index = by_symbol_date["SPY"].get(signal_date)
        if benchmark_index is None or benchmark_index < 49:
            continue
        if benchmark_index + max(horizons) >= len(benchmark):
            continue
        benchmark_entry = benchmark[benchmark_index + 1].open
        if benchmark_entry <= 0:
            continue
        benchmark_returns = {
            horizon: ((benchmark[benchmark_index + horizon].close / benchmark_entry) - 1) * 100
            for horizon in horizons
        }
        for symbol in watchlist:
            values = ordered.get(symbol)
            index = by_symbol_date.get(symbol, {}).get(signal_date)
            series = raw_series_by_symbol.get(symbol)
            if values is None or index is None or index < 49 or series is None:
                continue
            if index + max(horizons) >= len(values):
                continue
            entry = values[index + 1].open
            if entry <= 0:
                continue
            snapshot = factors.standardize_snapshot(series, index=index)
            absolute_returns = {
                horizon: ((values[index + horizon].close / entry) - 1) * 100 for horizon in horizons
            }
            observations.append(
                {
                    "date": signal_date,
                    "symbol": symbol,
                    "standardized": snapshot.standardized,
                    "coverage": snapshot.coverage,
                    "forward_returns": {
                        horizon: {
                            "absolute": absolute_returns[horizon],
                            "excess_vs_spy": absolute_returns[horizon] - benchmark_returns[horizon],
                        }
                        for horizon in horizons
                    },
                }
            )
    return observations


def _observations_by_date(
    observations: list[dict[str, object]],
) -> dict[str, list[dict[str, object]]]:
    grouped: dict[str, list[dict[str, object]]] = defaultdict(list)
    for observation in observations:
        grouped[str(observation["date"])].append(observation)
    return grouped


def _v2_train_weights(observations: list[dict[str, object]], *, horizon: int) -> dict[str, float]:
    feature_ics: dict[str, float] = {}
    for factor_name in factors.FACTOR_NAMES:
        pairs = [
            (value, float(_forward_return(observation, horizon, "excess_vs_spy")))
            for observation in observations
            if (value := _standardized(observation).get(factor_name)) is not None
        ]
        feature_ics[factor_name] = (_spearman(pairs) or 0.0) if len(pairs) >= 2 else 0.0
    selected = [factor_name for factor_name, value in feature_ics.items() if value > 0]
    if len(selected) < 3:
        selected = [
            factor_name
            for factor_name, _value in sorted(
                feature_ics.items(), key=lambda item: item[1], reverse=True
            )[:3]
        ]
    raw = {factor_name: max(feature_ics[factor_name], 0.0) + 0.001 for factor_name in selected}
    total = sum(raw.values())
    weights = {
        factor_name: raw.get(factor_name, 0.0) / total for factor_name in factors.FACTOR_NAMES
    }
    return _cap_weights(weights, cap=0.35)


def _cap_weights(weights: dict[str, float], *, cap: float) -> dict[str, float]:
    capped: dict[str, float] = {}
    remaining = dict(weights)
    remaining_total = 1.0
    while remaining:
        subtotal = sum(remaining.values())
        if subtotal <= 0:
            equal = remaining_total / len(remaining)
            capped.update({factor_name: equal for factor_name in remaining})
            break
        scaled = {
            factor_name: value / subtotal * remaining_total
            for factor_name, value in remaining.items()
        }
        over_cap = {factor_name: value for factor_name, value in scaled.items() if value > cap}
        if not over_cap:
            capped.update(scaled)
            break
        for factor_name in over_cap:
            capped[factor_name] = cap
            remaining_total -= cap
            remaining.pop(factor_name)
    rounded = {
        factor_name: round(capped.get(factor_name, 0.0), 6) for factor_name in factors.FACTOR_NAMES
    }
    drift = 1.0 - sum(rounded.values())
    if rounded:
        candidates = {
            factor_name: value for factor_name, value in rounded.items() if value + drift <= cap
        }
        recipient = max(candidates or rounded, key=rounded.get)
        rounded[recipient] = round(rounded[recipient] + drift, 6)
    return rounded


def _v2_score(observation: dict[str, object], weights: dict[str, float]) -> float:
    # Backtest and production must score off the exact same function --
    # this is the fix for the P1 mismatch (calibration used to hand-roll a
    # different linear-combination formula than the live report).
    return factors.composite_score(_standardized(observation), weights=weights)


def _v2_thresholds(scores: list[float]) -> dict[str, float]:
    if not scores:
        return {"weak": -25.0, "strong": 25.0}
    return {
        "weak": round(_quantile(scores, 0.3), 6),
        "strong": round(_quantile(scores, 0.7), 6),
    }


def _v2_score_label(score: float, thresholds: dict[str, float]) -> str:
    if score <= thresholds["weak"]:
        return "weak"
    if score >= thresholds["strong"]:
        return "strong"
    return "neutral"


def _v2_horizon_metrics(
    observations: list[dict[str, object]],
    *,
    horizon: int,
) -> dict[str, object]:
    grouped: dict[str, list[tuple[float, float]]] = defaultdict(list)
    bucket_returns: dict[str, list[float]] = {"weak": [], "neutral": [], "strong": []}
    daily_spreads_25bps: list[float] = []
    for observation in observations:
        score = float(observation["score"])
        excess_return = float(_forward_return(observation, horizon, "excess_vs_spy"))
        grouped[str(observation["date"])].append((score, excess_return))
        bucket_returns[str(observation["bucket"])].append(excess_return)
    for values in _group_buckets_by_date(observations, horizon=horizon).values():
        spread = _strong_minus_weak(values, cost_bps=25)
        if spread is not None:
            daily_spreads_25bps.append(spread)
    daily_ics = [
        rank_ic
        for values in grouped.values()
        if len(values) >= 2
        for rank_ic in [_spearman(values)]
        if rank_ic is not None
    ]
    rank_ic = statistics.fmean(daily_ics) if daily_ics else None
    return {
        "rank_ic": rank_ic,
        "rank_ic_95_lower_bound": _lower_confidence_bound(daily_ics),
        "score_buckets": {
            name: {
                "sample_count": len(values),
                "average_excess_return": statistics.fmean(values) if values else None,
            }
            for name, values in bucket_returns.items()
        },
        "cost_bps": {
            str(cost): _v2_cost_metrics(bucket_returns, cost_bps=cost) for cost in V2_COST_BPS
        },
        "positive_spread_share_25bps": _mean_bool([value > 0 for value in daily_spreads_25bps]),
        "strong_minus_weak_25bps_95_lower_bound": _lower_confidence_bound(daily_spreads_25bps),
    }


def _v2_cost_metrics(
    bucket_returns: dict[str, list[float]],
    *,
    cost_bps: int,
) -> dict[str, float | None]:
    strong = bucket_returns["strong"]
    weak = bucket_returns["weak"]
    strong_average = statistics.fmean(strong) if strong else None
    weak_average = statistics.fmean(weak) if weak else None
    spread = None
    if strong_average is not None and weak_average is not None:
        spread = strong_average - weak_average - (2 * cost_bps / 100)
    return {
        "strong_average_net_excess_return": (
            strong_average - (cost_bps / 100) if strong_average is not None else None
        ),
        "weak_average_net_excess_return": (
            weak_average + (cost_bps / 100) if weak_average is not None else None
        ),
        "strong_minus_weak_net_excess_return": spread,
    }


def _group_buckets_by_date(
    observations: list[dict[str, object]],
    *,
    horizon: int,
) -> dict[str, dict[str, list[float]]]:
    grouped: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: {"weak": [], "neutral": [], "strong": []}
    )
    for observation in observations:
        grouped[str(observation["date"])][str(observation["bucket"])].append(
            float(_forward_return(observation, horizon, "excess_vs_spy"))
        )
    return grouped


def _strong_minus_weak(
    values: dict[str, list[float]],
    *,
    cost_bps: int,
) -> float | None:
    if not values["strong"] or not values["weak"]:
        return None
    return (
        statistics.fmean(values["strong"]) - statistics.fmean(values["weak"]) - (2 * cost_bps / 100)
    )


def _v2_gates(
    observations: list[dict[str, object]],
    folds: list[dict[str, object]],
    metrics: dict[str, object],
) -> dict[str, object]:
    twenty_day = metrics.get("20d") if isinstance(metrics.get("20d"), dict) else {}
    five_day = metrics.get("5d") if isinstance(metrics.get("5d"), dict) else {}
    twenty_buckets = twenty_day.get("score_buckets", {}) if isinstance(twenty_day, dict) else {}
    strong_count = int(twenty_buckets.get("strong", {}).get("sample_count", 0))
    weak_count = int(twenty_buckets.get("weak", {}).get("sample_count", 0))
    spread_25 = (
        twenty_day.get("cost_bps", {}).get("25", {}).get("strong_minus_weak_net_excess_return")
        if isinstance(twenty_day, dict)
        else None
    )
    failure_reasons: list[str] = []
    if len(folds) < 12:
        failure_reasons.append("fewer_than_12_oos_folds")
    if strong_count < 300 or weak_count < 300:
        failure_reasons.append("fewer_than_300_samples_in_each_extreme_bucket")
    if float(twenty_day.get("rank_ic_95_lower_bound") or 0.0) <= 0:
        failure_reasons.append("20d_rank_ic_lower_bound_not_positive")
    if float(twenty_day.get("strong_minus_weak_25bps_95_lower_bound") or 0.0) <= 0:
        failure_reasons.append("20d_spread_25bps_lower_bound_not_positive")
    if float(twenty_day.get("positive_spread_share_25bps") or 0.0) < 0.6:
        failure_reasons.append("positive_spread_share_below_60_percent")
    if (
        five_day
        and float(five_day.get("rank_ic") or 0.0) < 0
        and float(five_day.get("rank_ic_95_lower_bound") or 0.0) < 0
    ):
        failure_reasons.append("5d_rank_ic_significantly_negative")
    leave_one_symbol_out = _leave_one_symbol_out_gate(observations)
    if not leave_one_symbol_out["passed"]:
        failure_reasons.append("leave_one_symbol_out_does_not_preserve_conclusion")
    confidence_monotonic = _confidence_monotonic_gate(observations, horizon=20)
    if not confidence_monotonic["passed"]:
        failure_reasons.append("confidence_not_monotonic_with_hit_rate")
    return {
        "required_folds": {
            "required": 12,
            "actual": len(folds),
            "passed": len(folds) >= 12,
        },
        "extreme_bucket_samples": {
            "required_each": 300,
            "strong": strong_count,
            "weak": weak_count,
            "passed": strong_count >= 300 and weak_count >= 300,
        },
        "rank_ic_20d": {
            "lower_bound_required_gt": 0,
            "actual": twenty_day.get("rank_ic"),
            "lower_bound_95": twenty_day.get("rank_ic_95_lower_bound"),
            "passed": float(twenty_day.get("rank_ic_95_lower_bound") or 0.0) > 0,
        },
        "strong_minus_weak_20d_25bps": {
            "cost_bps": 25,
            "actual": spread_25,
            "lower_bound_95": twenty_day.get("strong_minus_weak_25bps_95_lower_bound"),
            "passed": float(twenty_day.get("strong_minus_weak_25bps_95_lower_bound") or 0.0) > 0,
        },
        "positive_spread_share": {
            "required": 0.6,
            "actual": twenty_day.get("positive_spread_share_25bps"),
            "passed": float(twenty_day.get("positive_spread_share_25bps") or 0.0) >= 0.6,
        },
        "five_day_not_significantly_negative": {
            "rank_ic": five_day.get("rank_ic") if isinstance(five_day, dict) else None,
            "lower_bound_95": five_day.get("rank_ic_95_lower_bound")
            if isinstance(five_day, dict)
            else None,
            "passed": "5d_rank_ic_significantly_negative" not in failure_reasons,
        },
        "leave_one_symbol_out": leave_one_symbol_out,
        "confidence_monotonic": confidence_monotonic,
        "failure_reasons": failure_reasons,
    }


def _confidence_monotonic_gate(
    observations: list[dict[str, object]],
    *,
    horizon: int,
) -> dict[str, object]:
    """Checks that stronger signals actually hit more often.

    True per-observation confidence depends on calibration-derived
    reliability, which would be circular to compute during calibration
    itself. `factors.composite_strength` (the |weighted z-score| term
    confidence is scaled by) is used as the practical stand-in: bucket test
    observations into strength quintiles and require hit-rate not to rank-
    correlate negatively with strength. If a stronger reading doesn't hit
    more often than a weaker one, the confidence score is misleading and
    should not be trusted -- reports/evidence_first.py falls back to
    低/中/高 bands instead of a numeric confidence when this fails.
    """
    scored = sorted(
        (
            factors.composite_strength(_standardized(observation)),
            float(_forward_return(observation, horizon, "excess_vs_spy")) > 0,
        )
        for observation in observations
    )
    if len(scored) < 50:
        return {
            "passed": False,
            "reason": "insufficient_samples",
            "sample_count": len(scored),
            "quintile_hit_rates": [],
            "rank_correlation": None,
        }
    quintile_size = max(1, len(scored) // 5)
    quintile_hit_rates: list[float] = []
    for index in range(5):
        start = index * quintile_size
        end = len(scored) if index == 4 else (index + 1) * quintile_size
        bucket = scored[start:end]
        if bucket:
            quintile_hit_rates.append(sum(hit for _strength, hit in bucket) / len(bucket))
    rank_correlation = (
        _spearman(list(enumerate(quintile_hit_rates))) if len(quintile_hit_rates) >= 2 else None
    )
    passed = rank_correlation is not None and rank_correlation > -0.05
    return {
        "passed": passed,
        "sample_count": len(scored),
        "quintile_hit_rates": quintile_hit_rates,
        "rank_correlation": rank_correlation,
    }


def _leave_one_symbol_out_gate(observations: list[dict[str, object]]) -> dict[str, object]:
    symbols = sorted({str(observation["symbol"]) for observation in observations})
    results: dict[str, float | None] = {}
    for symbol in symbols:
        remaining = [observation for observation in observations if observation["symbol"] != symbol]
        grouped = _group_buckets_by_date(remaining, horizon=20)
        spreads = [
            spread
            for values in grouped.values()
            for spread in [_strong_minus_weak(values, cost_bps=25)]
            if spread is not None
        ]
        results[symbol] = _lower_confidence_bound(spreads)
    passed = bool(results) and all(value is not None and value > 0 for value in results.values())
    return {"passed": passed, "20d_25bps_lower_bounds": results}


def _v2_predictive_value_status(gates: dict[str, object]) -> str:
    failure_reasons = gates.get("failure_reasons")
    if not isinstance(failure_reasons, list):
        return "failed"
    insufficient_reasons = {
        "fewer_than_12_oos_folds",
        "fewer_than_300_samples_in_each_extreme_bucket",
    }
    if any(reason in insufficient_reasons for reason in failure_reasons):
        return "insufficient"
    return "validated" if not failure_reasons else "failed"


def _standardized(observation: dict[str, object]) -> dict[str, float | None]:
    standardized = observation["standardized"]
    assert isinstance(standardized, dict)
    return {
        str(key): (None if value is None else float(value)) for key, value in standardized.items()
    }


def _forward_return(observation: dict[str, object], horizon: int, return_type: str) -> float:
    forward_returns = observation["forward_returns"]
    assert isinstance(forward_returns, dict)
    horizon_returns = forward_returns[horizon]
    assert isinstance(horizon_returns, dict)
    return float(horizon_returns[return_type])


def _quantile(values: list[float], percentile: float) -> float:
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    weight = position - lower
    return ordered[lower] * (1 - weight) + ordered[upper] * weight


def _lower_confidence_bound(values: list[float]) -> float | None:
    if not values:
        return None
    if len(values) == 1:
        return values[0]
    rng = random.Random(1729)
    means = [
        statistics.fmean(values[rng.randrange(len(values))] for _ in values) for _ in range(1000)
    ]
    means.sort()
    return means[49]


def _horizon_metrics(
    observations: list[dict[str, object]],
    *,
    horizon: int,
) -> dict[str, object]:
    grouped: dict[str, list[tuple[float, float]]] = defaultdict(list)
    bucket_returns: dict[str, list[float]] = {name: [] for name, _low, _high in SCORE_BUCKETS}
    buy_results: list[bool] = []
    sell_results: list[bool] = []
    for observation in observations:
        score = float(observation["score"])
        forward_returns = observation["forward_returns"]
        assert isinstance(forward_returns, dict)
        forward_return = float(forward_returns[horizon])
        grouped[str(observation["date"])].append((score, forward_return))
        bucket_returns[_score_bucket(score)].append(forward_return)
        if observation["stance"] == "buy":
            buy_results.append(forward_return > 0)
        elif observation["stance"] == "sell":
            sell_results.append(forward_return < 0)
    daily_ics = [
        _spearman(values)
        for values in grouped.values()
        if len(values) >= 2 and _spearman(values) is not None
    ]
    rank_ic = statistics.fmean(daily_ics) if daily_ics else None
    icir = None
    if len(daily_ics) > 1 and (deviation := statistics.stdev(daily_ics)) > 0:
        icir = statistics.fmean(daily_ics) / deviation
    return {
        "rank_ic": rank_ic,
        "icir": icir,
        "buy_hit_rate": _mean_bool(buy_results),
        "sell_hit_rate": _mean_bool(sell_results),
        "score_buckets": {
            name: {
                "sample_count": len(values),
                "average_forward_return": statistics.fmean(values) if values else None,
            }
            for name, values in bucket_returns.items()
        },
    }


def _score_bucket(score: float) -> str:
    for name, low, high in SCORE_BUCKETS:
        if low <= score < high:
            return name
    raise ValueError("score is outside supported buckets")


def _spearman(values: list[tuple[float, float]]) -> float | None:
    scores = [score for score, _return in values]
    returns = [forward_return for _score, forward_return in values]
    score_ranks = _ranks(scores)
    return_ranks = _ranks(returns)
    if len(set(score_ranks)) < 2 or len(set(return_ranks)) < 2:
        return None
    score_mean = statistics.fmean(score_ranks)
    return_mean = statistics.fmean(return_ranks)
    numerator = sum(
        (score - score_mean) * (forward_return - return_mean)
        for score, forward_return in zip(score_ranks, return_ranks, strict=True)
    )
    denominator = math.sqrt(
        sum((score - score_mean) ** 2 for score in score_ranks)
        * sum((forward_return - return_mean) ** 2 for forward_return in return_ranks)
    )
    return numerator / denominator if denominator else None


def _ranks(values: Iterable[float]) -> list[float]:
    materialized = list(values)
    ordered = sorted(enumerate(materialized), key=lambda item: item[1])
    ranks = [0.0] * len(materialized)
    index = 0
    while index < len(ordered):
        end = index + 1
        while end < len(ordered) and ordered[end][1] == ordered[index][1]:
            end += 1
        average_rank = (index + 1 + end) / 2
        for position in range(index, end):
            ranks[ordered[position][0]] = average_rank
        index = end
    return ranks


def _mean_bool(values: list[bool]) -> float | None:
    return sum(values) / len(values) if values else None
