"""Continuous, academically-grounded factor library.

This is the single source of truth for factor computation: both the live
report pipeline (reports/evidence_first.py) and the walk-forward calibration
harness (analytics/calibration.py) call `compute_raw_factor_series` /
`standardize_snapshot` / `compute_factor_snapshot`, so backtest and
production can never silently diverge the way the old bucketed scoring and
its hand-rolled backtest features did.

Design notes (see the project plan for the full rationale):

- Price/volume factors are standardized with a *time-series* robust z-score
  (median/MAD over each symbol's own trailing 252 sessions), not a
  cross-sectional z. A 16-symbol watchlist is far too small a cross-section
  for a cross-sectional z to mean anything; a symbol's own history is not.
  Short-history symbols get their MAD shrunk toward a peer-pooled MAD
  (`pooled_mad_by_factor`) so they don't get an overconfident z-score before
  they have much history of their own.
- `xs_rank_momentum` is the one genuinely cross-sectional feature: a
  percentile rank of `mom_12_1` among whatever peer set the caller supplies,
  mapped to [-1, 1]. It's an additive extra feature, not the standardization
  method for everything else.
- Fundamental factors (quarterly cadence) don't have enough independent
  time-series observations for a meaningful rolling 252-session MAD, so they
  use a fixed, documented scale instead (see `_FUNDAMENTAL_FACTOR_SCALES`).
- `earnings_surprise_pead` is SUE-style (standardized against the symbol's
  own trailing-8-quarter surprise dispersion) and decays with time since the
  report. Nothing in this codebase collects Finnhub earnings-surprise data
  live yet (see collectors/finnhub.py::parse_earnings_surprises), so in
  practice `earnings_events` is usually empty and this factor is `None` --
  which honestly reduces coverage rather than silently defaulting to 0.
- `earnings_proximity_dampener` is deliberately *not* a factor: an
  imminent earnings report is unpriceable binary risk, not a directional
  signal, so it only dampens confidence.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from trading_advisor.models import EarningsSurprise, FactorSnapshot, MarketBar

PRICE_FACTOR_NAMES = (
    "mom_12_1",
    "mom_vol_adj",
    "str_reversal",
    "high_52w_prox",
    "trend_dist",
    "rel_strength_63d",
    "low_vol",
    "volume_conf",
)

FUNDAMENTAL_FACTOR_NAMES = (
    "quality_gpa",
    "fcf_yield_cont",
    "balance_cont",
)

EVENT_FACTOR_NAMES = ("earnings_surprise_pead",)

FACTOR_NAMES = (
    *PRICE_FACTOR_NAMES,
    "xs_rank_momentum",
    *FUNDAMENTAL_FACTOR_NAMES,
    *EVENT_FACTOR_NAMES,
)

# `trend_dist` is derived from two sub-components that are each standardized
# independently (see module docstring) rather than computed as one raw
# value; they are kept in raw/standardized output for transparency but are
# not part of FACTOR_NAMES themselves.
_TREND_SUBCOMPONENTS = ("trend_dist_price", "trend_dist_cross")
_RAW_SERIES_KEYS = (
    *(name for name in PRICE_FACTOR_NAMES if name != "trend_dist"),
    *_TREND_SUBCOMPONENTS,
)

# Prior weights used until a validated calibration artifact supplies IC-fitted
# weights (analytics/calibration.py freezes those into the manifest).
#
# xs_rank_momentum and earnings_surprise_pead are pinned at 0.0 in both
# profiles: nothing currently supplies peer_momentum_values or
# earnings_events (see module docstring), so they would always read None.
# scoring.py's coverage calculation only counts factors with weight > 0 in
# the active profile, so a 0-weight factor can never be "missing" in a way
# that drags a symbol below the 0.75 coverage bar -- it simply isn't part
# of this profile's model.
#
# Tactical (daily) stays purely price/volume-driven, matching the old
# bucketed scorer's split (TACTICAL never weighted fundamentals) -- ETFs
# have no fundamentals at all, so a daily read must not depend on them.
DEFAULT_FACTOR_WEIGHTS: dict[str, float] = {
    "mom_12_1": 0.18,
    "mom_vol_adj": 0.12,
    "str_reversal": 0.08,
    "high_52w_prox": 0.12,
    "trend_dist": 0.16,
    "rel_strength_63d": 0.16,
    "low_vol": 0.10,
    "volume_conf": 0.08,
    "xs_rank_momentum": 0.0,
    "quality_gpa": 0.0,
    "fcf_yield_cont": 0.0,
    "balance_cont": 0.0,
    "earnings_surprise_pead": 0.0,
}

# Weekly/medium-horizon weight profile over the *same* factor set: leans
# toward fundamentals and medium-term trend/relative-strength, away from
# fast, noisy daily factors (short-term reversal, volume confirmation).
# ETFs have no fundamentals, so their weekly coverage ceiling is lower here
# than in the tactical profile -- that mirrors fundamental_validation.py's
# existing `not_applicable=asset_type == "etf"` treatment elsewhere.
STRATEGIC_FACTOR_WEIGHTS: dict[str, float] = {
    "mom_12_1": 0.12,
    "mom_vol_adj": 0.06,
    "str_reversal": 0.02,
    "high_52w_prox": 0.06,
    "trend_dist": 0.16,
    "rel_strength_63d": 0.14,
    "low_vol": 0.08,
    "volume_conf": 0.02,
    "xs_rank_momentum": 0.0,
    "quality_gpa": 0.16,
    "fcf_yield_cont": 0.14,
    "balance_cont": 0.04,
    "earnings_surprise_pead": 0.0,
}

MIN_STANDARDIZATION_OBS = 60
STANDARDIZATION_WINDOW = 252
_MOM_12_1_MIN_BARS = 273  # ~12 months of trailing daily bars plus a 1-month skip
_TREND200_MIN_BARS = 200
_REL_STRENGTH_WINDOW = 63
_LOW_VOL_WINDOW = 60

_FUNDAMENTAL_FACTOR_SCALES: dict[str, float] = {
    # Typical real-world spread of each metric (percent), used as a fixed
    # standardization scale. Quarterly-cadence fundamentals don't have
    # enough independent observations for a meaningful rolling 252-session
    # MAD the way daily price factors do.
    "quality_gpa": 20.0,
    "fcf_yield_cont": 5.0,
    "balance_cont": 25.0,
}

_PEAD_TRAILING_QUARTERS = 8
_PEAD_HALF_LIFE_DAYS = 60


@dataclass(frozen=True)
class RawFactorSeries:
    """Every price-factor raw value at every date in `bars`, one pass.

    Built once per symbol; `standardize_snapshot` can then be called cheaply
    for many different `as_of` dates (e.g. one call per walk-forward
    observation) without recomputing the raw series each time.
    """

    symbol: str
    dates: list[str]
    values: dict[str, list[float | None]]


def compute_raw_factor_series(
    bars: list[MarketBar],
    benchmark_bars: list[MarketBar] | None = None,
) -> RawFactorSeries:
    ordered = sorted(bars, key=lambda bar: bar.date)
    if not ordered:
        raise ValueError("at least one market bar is required")
    closes = [bar.close for bar in ordered]
    volumes = [float(bar.volume) for bar in ordered]
    dates = [bar.date for bar in ordered]
    benchmark_close_by_date = (
        {bar.date: bar.close for bar in benchmark_bars} if benchmark_bars else None
    )
    values: dict[str, list[float | None]] = {name: [] for name in _RAW_SERIES_KEYS}
    for index in range(len(ordered)):
        raw_at_index = _raw_price_factors_at(
            closes,
            volumes,
            index,
            dates=dates,
            benchmark_close_by_date=benchmark_close_by_date,
        )
        for name in _RAW_SERIES_KEYS:
            values[name].append(raw_at_index.get(name))
    return RawFactorSeries(symbol=ordered[0].symbol, dates=dates, values=values)


def standardize_snapshot(
    series: RawFactorSeries,
    *,
    index: int | None = None,
    fundamentals: Mapping[str, float | None] | None = None,
    earnings_events: Sequence[EarningsSurprise] | None = None,
    pooled_mad_by_factor: Mapping[str, float] | None = None,
    peer_momentum_values: Sequence[float] | None = None,
) -> FactorSnapshot:
    idx = index if index is not None else len(series.dates) - 1
    if not series.dates or idx < 0 or idx >= len(series.dates):
        raise ValueError("index out of range for factor series")
    as_of = series.dates[idx]
    pooled = pooled_mad_by_factor or {}

    raw: dict[str, float | None] = {}
    standardized: dict[str, float | None] = {}
    warmup_ok: dict[str, bool] = {}

    for name in _RAW_SERIES_KEYS:
        history = series.values[name][: idx + 1]
        raw[name] = history[-1] if history else None
        z, ok = _standardize_series(history, pooled_mad=pooled.get(name))
        standardized[name] = z
        warmup_ok[name] = ok

    trend_raw = [raw.get(name) for name in _TREND_SUBCOMPONENTS]
    trend_raw_available = [value for value in trend_raw if value is not None]
    raw["trend_dist"] = statistics.fmean(trend_raw_available) if trend_raw_available else None
    trend_z = [standardized.get(name) for name in _TREND_SUBCOMPONENTS]
    trend_z_available = [value for value in trend_z if value is not None]
    standardized["trend_dist"] = statistics.fmean(trend_z_available) if trend_z_available else None
    warmup_ok["trend_dist"] = bool(trend_z_available)

    mom_12_1_raw = raw.get("mom_12_1")
    raw["xs_rank_momentum"] = mom_12_1_raw
    if mom_12_1_raw is not None and peer_momentum_values:
        standardized["xs_rank_momentum"] = _cross_sectional_rank(mom_12_1_raw, peer_momentum_values)
        warmup_ok["xs_rank_momentum"] = True
    else:
        standardized["xs_rank_momentum"] = None
        warmup_ok["xs_rank_momentum"] = False

    for name, value in _raw_fundamental_factors(fundamentals).items():
        raw[name] = value
        if value is None:
            standardized[name] = None
            warmup_ok[name] = False
        else:
            standardized[name] = _fixed_scale_standardize(
                value, scale=_FUNDAMENTAL_FACTOR_SCALES[name]
            )
            warmup_ok[name] = True

    pead_raw, pead_ok = _earnings_surprise_pead(earnings_events, as_of=as_of)
    raw["earnings_surprise_pead"] = pead_raw
    standardized["earnings_surprise_pead"] = (
        max(-3.0, min(3.0, pead_raw)) if pead_raw is not None else None
    )
    warmup_ok["earnings_surprise_pead"] = pead_ok

    covered = sum(1 for name in FACTOR_NAMES if standardized.get(name) is not None)
    coverage = covered / len(FACTOR_NAMES) if FACTOR_NAMES else 0.0

    return FactorSnapshot(
        symbol=series.symbol,
        as_of=as_of,
        raw=raw,
        standardized=standardized,
        coverage=round(coverage, 3),
        warmup_ok=warmup_ok,
    )


def compute_factor_snapshot(
    bars: list[MarketBar],
    benchmark_bars: list[MarketBar] | None = None,
    *,
    fundamentals: Mapping[str, float | None] | None = None,
    earnings_events: Sequence[EarningsSurprise] | None = None,
    as_of: str | None = None,
    pooled_mad_by_factor: Mapping[str, float] | None = None,
    peer_momentum_values: Sequence[float] | None = None,
) -> FactorSnapshot:
    """Convenience single-date wrapper over compute_raw_factor_series +

    standardize_snapshot. For repeated calls across many dates for the same
    symbol (e.g. a walk-forward backtest), call compute_raw_factor_series
    once and standardize_snapshot per date instead -- this wrapper rebuilds
    the whole raw series on every call.

    `as_of` need not be an exact bar date (weekends, holidays, or a report
    date slightly ahead of the last collected bar are all common) -- the
    latest available date on or before `as_of` is used.
    """
    series = compute_raw_factor_series(bars, benchmark_bars)
    if as_of is None:
        index = len(series.dates) - 1
    else:
        eligible = [position for position, bar_date in enumerate(series.dates) if bar_date <= as_of]
        if not eligible:
            raise ValueError(f"no bars available on or before {as_of}")
        index = eligible[-1]
    return standardize_snapshot(
        series,
        index=index,
        fundamentals=fundamentals,
        earnings_events=earnings_events,
        pooled_mad_by_factor=pooled_mad_by_factor,
        peer_momentum_values=peer_momentum_values,
    )


def composite_score(
    standardized: Mapping[str, float | None],
    *,
    weights: Mapping[str, float] | None = None,
) -> float:
    """`100 * tanh(sum(w*z) / 1.5)`, renormalized over available factors."""
    active_weights = weights or DEFAULT_FACTOR_WEIGHTS
    contributions = [
        (standardized[name], active_weights.get(name, 0.0))
        for name in FACTOR_NAMES
        if standardized.get(name) is not None and active_weights.get(name, 0.0) > 0
    ]
    total_weight = sum(weight for _z, weight in contributions)
    if total_weight <= 0:
        return 0.0
    weighted_mean = sum(z * weight for z, weight in contributions) / total_weight
    return round(100 * math.tanh(weighted_mean / 1.5), 2)


def composite_strength(
    standardized: Mapping[str, float | None],
    *,
    weights: Mapping[str, float] | None = None,
) -> float:
    """How far the weighted signal sits from zero, capped at 1.0."""
    active_weights = weights or DEFAULT_FACTOR_WEIGHTS
    contributions = [
        standardized[name] * active_weights.get(name, 0.0)
        for name in FACTOR_NAMES
        if standardized.get(name) is not None
    ]
    if not contributions:
        return 0.0
    return round(min(1.0, abs(sum(contributions)) / 2.0), 3)


def signal_agreement(standardized: Mapping[str, float | None]) -> float:
    """Share of available factors pointing the same direction as the majority.

    0.5 (no information) when no factor has a non-zero standardized value.
    """
    non_zero = [value for value in standardized.values() if value]
    if not non_zero:
        return 0.5
    positive = sum(value > 0 for value in non_zero)
    negative = sum(value < 0 for value in non_zero)
    return max(positive, negative) / len(non_zero)


def reliability_from_hit_rate(
    hits: int,
    total: int,
    *,
    prior_observations: float = 5.0,
    prior_rate: float = 0.5,
) -> float:
    """Shrink an empirical hit rate toward `prior_rate` by sample size."""
    if total < 0 or hits < 0:
        raise ValueError("hits and total must be non-negative")
    return round((hits + prior_observations * prior_rate) / (total + prior_observations), 3)


def composite_confidence(
    *,
    coverage: float,
    strength: float,
    reliability: float = 0.5,
    freshness: float = 1.0,
    earnings_dampener: float = 1.0,
    regime_dampener: float = 1.0,
) -> float:
    """`coverage * strength * reliability * freshness`, then dampeners,

    capped at 0.9 -- nothing this system produces deserves 0.95.
    """
    value = coverage * strength * reliability * freshness * earnings_dampener * regime_dampener
    return round(min(0.9, max(0.0, value)), 3)


def earnings_proximity_dampener(
    *,
    sessions_until_earnings: int | None,
) -> tuple[float, str | None]:
    """Confidence multiplier for an imminent earnings report.

    Not an alpha factor: a report due within 3 sessions is unpriceable
    binary risk, so it dampens confidence in the current reading rather than
    pushing the score in either direction.
    """
    if sessions_until_earnings is None or sessions_until_earnings < 0:
        return 1.0, None
    if sessions_until_earnings <= 3:
        return 0.7, "財報將於 3 個交易日內公布，信心已下修。"
    return 1.0, None


def regime_confidence_dampener(
    *,
    score: float,
    market_regime: str,
) -> tuple[float, str | None]:
    """Confidence multiplier when the score direction fights the regime.

    Market regime is a market-wide state, not a stock-specific factor, so it
    is not time-series standardized and weighted like the others (see module
    docstring) -- it only dampens confidence when a bullish score shows up
    during risk-off, or a bearish score during risk-on.
    """
    if market_regime == "risk-off" and score > 0:
        return 0.85, "市場處於風險趨避環境，偏多訊號信心已下修。"
    if market_regime == "risk-on" and score < 0:
        return 0.85, "市場處於風險偏好環境，偏空訊號信心已下修。"
    return 1.0, None


def _raw_price_factors_at(
    closes: Sequence[float],
    volumes: Sequence[float],
    index: int,
    *,
    dates: Sequence[str],
    benchmark_close_by_date: Mapping[str, float] | None,
) -> dict[str, float | None]:
    values: dict[str, float | None] = dict.fromkeys(_RAW_SERIES_KEYS)

    if index >= _MOM_12_1_MIN_BARS - 1:
        c_1m = closes[index - 21]
        c_12m = closes[index - 252]
        if c_12m:
            mom = (c_1m / c_12m - 1) * 100
            values["mom_12_1"] = mom
            vol = _annualized_vol(closes, index, window=STANDARDIZATION_WINDOW)
            if vol and vol > 1e-9:
                values["mom_vol_adj"] = mom / vol

    if index >= 5 and closes[index - 5]:
        values["str_reversal"] = -((closes[index] / closes[index - 5] - 1) * 100)

    if index >= STANDARDIZATION_WINDOW - 1:
        window_high = max(closes[index - STANDARDIZATION_WINDOW + 1 : index + 1])
        if window_high:
            values["high_52w_prox"] = (closes[index] / window_high - 1) * 100

    if index >= 49:
        sma50 = statistics.fmean(closes[index - 49 : index + 1])
        if sma50:
            values["trend_dist_price"] = (closes[index] / sma50 - 1) * 100
        if index >= _TREND200_MIN_BARS - 1:
            sma200 = statistics.fmean(closes[index - _TREND200_MIN_BARS + 1 : index + 1])
            if sma200:
                values["trend_dist_cross"] = (sma50 / sma200 - 1) * 100

    if (
        index >= _REL_STRENGTH_WINDOW
        and benchmark_close_by_date is not None
        and closes[index - _REL_STRENGTH_WINDOW]
    ):
        own_return = (closes[index] / closes[index - _REL_STRENGTH_WINDOW] - 1) * 100
        bench_now = benchmark_close_by_date.get(dates[index])
        bench_then = benchmark_close_by_date.get(dates[index - _REL_STRENGTH_WINDOW])
        if bench_now is not None and bench_then:
            values["rel_strength_63d"] = own_return - ((bench_now / bench_then - 1) * 100)

    if index >= _LOW_VOL_WINDOW:
        vol60 = _annualized_vol(closes, index, window=_LOW_VOL_WINDOW)
        if vol60 is not None:
            values["low_vol"] = -vol60

    if index >= 20 and closes[index - 20]:
        ret20 = closes[index] / closes[index - 20] - 1
        avg_volume = statistics.fmean(volumes[index - 19 : index + 1])
        current_volume = volumes[index]
        if avg_volume > 0 and current_volume > 0:
            sign = 1.0 if ret20 > 0 else -1.0 if ret20 < 0 else 0.0
            values["volume_conf"] = sign * math.log(current_volume / avg_volume)

    return values


def _annualized_vol(closes: Sequence[float], index: int, *, window: int) -> float | None:
    start = index - window + 1
    if start < 1:
        return None
    log_returns = [
        math.log(closes[i] / closes[i - 1])
        for i in range(start, index + 1)
        if closes[i - 1] > 0 and closes[i] > 0
    ]
    if len(log_returns) < 2:
        return None
    return statistics.stdev(log_returns) * math.sqrt(252) * 100


def _standardize_series(
    history: Sequence[float | None],
    *,
    pooled_mad: float | None = None,
    min_obs: int = MIN_STANDARDIZATION_OBS,
    window: int = STANDARDIZATION_WINDOW,
) -> tuple[float | None, bool]:
    current = history[-1] if history else None
    valid = [value for value in history if value is not None]
    warmup_ok = current is not None and len(valid) >= min_obs
    if not warmup_ok:
        return None, warmup_ok
    window_values = valid[-window:]
    median = statistics.median(window_values)
    own_mad = statistics.median([abs(value - median) for value in window_values]) * 1.4826
    shrinkage = min(1.0, len(window_values) / window)
    denom = (
        shrinkage * own_mad + (1 - shrinkage) * pooled_mad
        if pooled_mad is not None and pooled_mad > 0
        else own_mad
    )
    deviation = current - median
    if denom <= 1e-9:
        if abs(deviation) <= 1e-9:
            return 0.0, warmup_ok
        return (3.0 if deviation > 0 else -3.0), warmup_ok
    return max(-3.0, min(3.0, deviation / denom)), warmup_ok


def _cross_sectional_rank(value: float, peer_values: Sequence[float]) -> float:
    pool = sorted([*peer_values, value])
    n = len(pool)
    if n <= 1:
        return 0.0
    matches = [index for index, pool_value in enumerate(pool) if pool_value == value]
    average_rank = statistics.fmean(matches)
    return (2 * average_rank / (n - 1)) - 1


def _raw_fundamental_factors(
    fundamentals: Mapping[str, float | None] | None,
) -> dict[str, float | None]:
    if not fundamentals:
        return dict.fromkeys(FUNDAMENTAL_FACTOR_NAMES)
    quality = fundamentals.get("gross_profit_to_assets_pct")
    if quality is None:
        quality = fundamentals.get("roa_pct")
    return {
        "quality_gpa": quality,
        "fcf_yield_cont": fundamentals.get("free_cash_flow_yield_pct"),
        "balance_cont": fundamentals.get("net_cash_to_assets_pct"),
    }


def _fixed_scale_standardize(value: float, *, scale: float) -> float:
    return max(-3.0, min(3.0, value / scale))


def _earnings_surprise_pead(
    events: Sequence[EarningsSurprise] | None,
    *,
    as_of: str,
) -> tuple[float | None, bool]:
    if not events:
        return None, False
    past = sorted(
        (event for event in events if event.report_date <= as_of), key=lambda e: e.report_date
    )
    if not past:
        return None, False
    latest = past[-1]
    trailing = past[-(_PEAD_TRAILING_QUARTERS + 1) : -1]
    if len(trailing) < 4:
        return None, False
    surprises = [event.surprise_pct for event in trailing]
    mean = statistics.fmean(surprises)
    stdev = statistics.pstdev(surprises) if len(surprises) > 1 else 0.0
    sue = (latest.surprise_pct - mean) / stdev if stdev > 1e-9 else 0.0
    try:
        days_since = (date.fromisoformat(as_of) - date.fromisoformat(latest.report_date)).days
    except ValueError:
        return None, False
    if days_since < 0:
        return None, False
    return sue * math.exp(-days_since / _PEAD_HALF_LIFE_DAYS), True
