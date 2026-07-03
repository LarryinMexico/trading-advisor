from __future__ import annotations

import json
import math
import statistics
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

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


def load_calibration_status(path: Path | None) -> str:
    if path is None:
        return "unvalidated"
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("calibration manifest must be an object")
    status = str(payload.get("predictive_value_status", ""))
    if status not in {"validated", "failed", "insufficient"}:
        raise ValueError("calibration status is invalid")
    return status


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
            if values is None or index is None or index < 49:
                continue
            if any(index + horizon >= len(values) for horizon in horizons):
                continue
            metrics = compute_market_metrics(
                values[: index + 1],
                benchmark_bars=_bars_through(benchmark, signal_date),
            )
            signal = build_tactical_signal(
                symbol,
                metrics,
                market_regime=str(regime["label"]),
                event_score=0.0,
                coverage=0.8,
                freshness=1.0,
            )
            close = values[index].close
            observations.append(
                {
                    "date": signal_date,
                    "symbol": symbol,
                    "score": float(signal["score"]),
                    "stance": str(signal["stance"]),
                    "forward_returns": {
                        horizon: ((values[index + horizon].close / close) - 1) * 100
                        for horizon in horizons
                    },
                }
            )
    return observations


def _bars_through(bars: list[MarketBar], signal_date: str) -> list[MarketBar]:
    return [bar for bar in bars if bar.date <= signal_date]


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
