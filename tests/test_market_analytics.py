from trading_advisor.analytics.market import compute_market_metrics, compute_market_regime
from trading_advisor.models import MarketBar


def test_market_metrics_compute_returns_trend_volatility_and_relative_strength() -> None:
    spy = _bars("SPY", start=100.0, daily_step=1.0)
    nvda = _bars("NVDA", start=100.0, daily_step=2.0)

    metrics = compute_market_metrics(nvda, benchmark_bars=spy)

    assert metrics["return_1d"] > 0
    assert metrics["return_5d"] > 0
    assert metrics["return_20d"] > 0
    assert metrics["sma20"] > metrics["sma50"]
    assert metrics["relative_strength_20d"] > 0
    assert metrics["atr14"] > 0
    assert metrics["volume_ratio_20d"] > 1


def test_market_regime_uses_trend_breadth_credit_and_sector_signals() -> None:
    positive = {
        "close": 120.0,
        "sma20": 115.0,
        "sma50": 110.0,
        "return_20d": 8.0,
        "relative_strength_20d": 2.0,
    }
    metrics = {
        symbol: dict(positive)
        for symbol in [
            "SPY",
            "QQQ",
            "IWM",
            "RSP",
            "HYG",
            "LQD",
            "TLT",
            "XLK",
            "XLF",
            "XLE",
            "XLV",
        ]
    }
    metrics["RSP"]["return_20d"] = 10.0
    metrics["IWM"]["return_20d"] = 9.0
    metrics["HYG"]["return_20d"] = 4.0
    metrics["LQD"]["return_20d"] = 1.0

    regime = compute_market_regime(metrics, vix_value=17.0, vix_change=-1.5)

    assert regime["label"] == "risk-on"
    assert regime["score"] >= 2
    assert regime["coverage"] == 1.0
    assert set(regime["signals"]) == {
        "trend",
        "breadth",
        "credit",
        "rates",
        "volatility",
        "sectors",
    }


def _bars(symbol: str, *, start: float, daily_step: float) -> list[MarketBar]:
    bars = []
    for index in range(60):
        close = start + index * daily_step
        bars.append(
            MarketBar(
                symbol=symbol,
                date=f"2026-{4 + index // 28:02d}-{1 + index % 28:02d}",
                open=close - 0.5,
                high=close + 1.0,
                low=close - 1.0,
                close=close,
                volume=1_000_000 + index * 20_000,
                provider="fixture",
                fetched_at="2026-07-01T08:00:00+08:00",
            )
        )
    return bars
