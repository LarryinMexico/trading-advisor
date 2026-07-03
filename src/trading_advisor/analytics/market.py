from __future__ import annotations

import math
import statistics
from collections.abc import Mapping

from trading_advisor.models import MarketBar


def compute_market_metrics(
    bars: list[MarketBar],
    *,
    benchmark_bars: list[MarketBar] | None = None,
) -> dict[str, float | str]:
    ordered = sorted(bars, key=lambda bar: bar.date)
    if len(ordered) < 50:
        raise ValueError("at least 50 market bars are required")
    closes = [bar.close for bar in ordered]
    volumes = [bar.volume for bar in ordered]
    metrics: dict[str, float | str] = {
        "close": closes[-1],
        "return_1d": _return(closes, 1),
        "return_5d": _return(closes, 5),
        "return_20d": _return(closes, 20),
        "sma20": statistics.fmean(closes[-20:]),
        "sma50": statistics.fmean(closes[-50:]),
        "atr14": _atr(ordered, 14),
        "realized_volatility_20d": _realized_volatility(closes, 20),
        "volume_ratio_20d": volumes[-1] / statistics.fmean(volumes[-20:]),
        "high_20d": max(bar.high for bar in ordered[-20:]),
        "low_20d": min(bar.low for bar in ordered[-20:]),
        "latest_date": ordered[-1].date,
    }
    benchmark_return = 0.0
    if benchmark_bars:
        benchmark = sorted(benchmark_bars, key=lambda bar: bar.date)
        if len(benchmark) >= 21:
            benchmark_return = _return([bar.close for bar in benchmark], 20)
    metrics["relative_strength_20d"] = float(metrics["return_20d"]) - benchmark_return
    return {
        key: round(value, 6) if isinstance(value, float) else value
        for key, value in metrics.items()
    }


def compute_market_regime(
    metrics_by_symbol: Mapping[str, Mapping[str, float | str]],
    *,
    vix_value: float | None = None,
    vix_change: float | None = None,
) -> dict[str, object]:
    signals: dict[str, int | None] = {
        "trend": _trend_signal(metrics_by_symbol),
        "breadth": _spread_signal(metrics_by_symbol, ("RSP", "SPY"), ("IWM", "SPY")),
        "credit": _spread_signal(metrics_by_symbol, ("HYG", "LQD")),
        "rates": _single_trend(metrics_by_symbol.get("TLT")),
        "volatility": _volatility_signal(vix_value, vix_change),
        "sectors": _sector_signal(metrics_by_symbol),
    }
    available = [value for value in signals.values() if value is not None]
    score = sum(available)
    label = "neutral"
    if score >= 2:
        label = "risk-on"
    elif score <= -2:
        label = "risk-off"
    positive = sum(value > 0 for value in available)
    negative = sum(value < 0 for value in available)
    agreement = max(positive, negative) / len(available) if available else 0.0
    return {
        "label": label,
        "score": score,
        "coverage": round(len(available) / len(signals), 3),
        "agreement": round(agreement, 3),
        "signals": signals,
    }


def _return(closes: list[float], periods: int) -> float:
    prior = closes[-periods - 1]
    return ((closes[-1] / prior) - 1) * 100 if prior else 0.0


def _atr(bars: list[MarketBar], periods: int) -> float:
    true_ranges: list[float] = []
    for index in range(1, len(bars)):
        current = bars[index]
        prior_close = bars[index - 1].close
        true_ranges.append(
            max(
                current.high - current.low,
                abs(current.high - prior_close),
                abs(current.low - prior_close),
            )
        )
    return statistics.fmean(true_ranges[-periods:])


def _realized_volatility(closes: list[float], periods: int) -> float:
    returns = [math.log(closes[index] / closes[index - 1]) for index in range(1, len(closes))]
    window = returns[-periods:]
    return statistics.stdev(window) * math.sqrt(252) * 100 if len(window) > 1 else 0.0


def _trend_signal(metrics: Mapping[str, Mapping[str, float | str]]) -> int | None:
    values = [_single_trend(metrics.get(symbol)) for symbol in ("SPY", "QQQ", "IWM")]
    available = [value for value in values if value is not None]
    if not available:
        return None
    total = sum(available)
    return 1 if total > 0 else -1 if total < 0 else 0


def _single_trend(metrics: Mapping[str, float | str] | None) -> int | None:
    if not metrics:
        return None
    try:
        close = float(metrics["close"])
        sma20 = float(metrics["sma20"])
        sma50 = float(metrics["sma50"])
        return20 = float(metrics["return_20d"])
    except (KeyError, TypeError, ValueError):
        return None
    if close > sma20 > sma50 and return20 > 0:
        return 1
    if close < sma20 < sma50 and return20 < 0:
        return -1
    return 0


def _spread_signal(
    metrics: Mapping[str, Mapping[str, float | str]],
    *pairs: tuple[str, str],
) -> int | None:
    spreads: list[float] = []
    for numerator, denominator in pairs:
        try:
            spreads.append(
                float(metrics[numerator]["return_20d"]) - float(metrics[denominator]["return_20d"])
            )
        except (KeyError, TypeError, ValueError):
            continue
    if not spreads:
        return None
    average = statistics.fmean(spreads)
    return 1 if average > 0 else -1 if average < 0 else 0


def _volatility_signal(value: float | None, change: float | None) -> int | None:
    if value is None:
        return None
    if value < 20 and (change is None or change <= 0):
        return 1
    if value > 25 and (change is None or change >= 0):
        return -1
    return 0


def _sector_signal(metrics: Mapping[str, Mapping[str, float | str]]) -> int | None:
    sector_returns = [
        float(values["return_20d"])
        for symbol, values in metrics.items()
        if symbol.startswith("XL") and "return_20d" in values
    ]
    if not sector_returns:
        return None
    positive_share = sum(value > 0 for value in sector_returns) / len(sector_returns)
    if positive_share >= 0.6:
        return 1
    if positive_share <= 0.4:
        return -1
    return 0
