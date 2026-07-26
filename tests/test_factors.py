from datetime import date, timedelta

import pytest

from trading_advisor.analytics import factors
from trading_advisor.models import EarningsSurprise, MarketBar


def _bars(
    symbol: str,
    closes: list[float],
    *,
    volumes: list[int] | None = None,
    start: date = date(2020, 1, 1),
) -> list[MarketBar]:
    volumes = volumes or [1_000_000] * len(closes)
    return [
        MarketBar(
            symbol=symbol,
            date=(start + timedelta(days=index)).isoformat(),
            open=close,
            high=close,
            low=close,
            close=close,
            volume=volume,
            provider="test",
            fetched_at="2026-01-01T00:00:00+00:00",
        )
        for index, (close, volume) in enumerate(zip(closes, volumes, strict=True))
    ]


def _flat_series(
    symbol: str,
    *,
    length: int,
    price: float = 100.0,
    start: date = date(2020, 1, 1),
) -> list[MarketBar]:
    return _bars(symbol, [price] * length, start=start)


# ---------------------------------------------------------------------------
# Raw factor computation: warmup thresholds and analytic golden values
# ---------------------------------------------------------------------------


def test_short_history_leaves_long_lookback_factors_as_none() -> None:
    bars = _flat_series("TEST", length=30)

    series = factors.compute_raw_factor_series(bars)
    snapshot = factors.standardize_snapshot(series)

    assert snapshot.raw["mom_12_1"] is None
    assert snapshot.raw["high_52w_prox"] is None
    assert snapshot.raw["trend_dist_cross"] is None
    # str_reversal only needs 5 bars, so it should already be populated (at 0
    # for a flat series).
    assert snapshot.raw["str_reversal"] == 0.0


def test_flat_price_series_produces_zero_valued_raw_factors_once_warmed_up() -> None:
    bars = _flat_series("TEST", length=280)

    series = factors.compute_raw_factor_series(bars)
    snapshot = factors.standardize_snapshot(series)

    assert snapshot.raw["mom_12_1"] == 0.0
    assert snapshot.raw["str_reversal"] == 0.0
    assert snapshot.raw["high_52w_prox"] == 0.0
    assert snapshot.raw["trend_dist_price"] == 0.0
    assert snapshot.raw["trend_dist_cross"] == 0.0
    assert snapshot.raw["low_vol"] == 0.0
    # ret_20d == 0 -> sign(0) == 0 -> volume_conf raw is exactly 0.
    assert snapshot.raw["volume_conf"] == 0.0


def test_mom_12_1_matches_hand_computed_return() -> None:
    # 273 bars: index 272 is the "as of" date. mom_12_1 compares close[272-21]
    # (one month back) against close[272-252] (twelve months back).
    closes = [100.0] * 273
    closes[20] = 90.0  # close[272 - 252]
    closes[251] = 120.0  # close[272 - 21]
    closes[272] = 150.0
    bars = _bars("TEST", closes)

    series = factors.compute_raw_factor_series(bars)
    snapshot = factors.standardize_snapshot(series)

    expected = (closes[251] / closes[20] - 1) * 100
    assert snapshot.raw["mom_12_1"] == pytest.approx(expected)


def test_str_reversal_is_negative_of_five_day_return() -> None:
    closes = [100.0] * 10
    closes[9] = 110.0  # up 10% over the last 5 sessions vs closes[4]
    bars = _bars("TEST", closes)

    series = factors.compute_raw_factor_series(bars)
    snapshot = factors.standardize_snapshot(series)

    assert snapshot.raw["str_reversal"] == pytest.approx(-10.0)


def test_high_52w_prox_is_zero_at_the_trailing_high() -> None:
    closes = [100.0] * 251 + [110.0]
    bars = _bars("TEST", closes)

    series = factors.compute_raw_factor_series(bars)
    snapshot = factors.standardize_snapshot(series)

    # The new close *is* the 252-session high, so proximity is 0.
    assert snapshot.raw["high_52w_prox"] == pytest.approx(0.0)


def test_rel_strength_63d_is_symbol_return_minus_benchmark_return() -> None:
    symbol_closes = [100.0] * 63 + [110.0]  # +10% over 63 sessions
    benchmark_closes = [50.0] * 63 + [52.0]  # +4% over 63 sessions
    bars = _bars("TEST", symbol_closes)
    benchmark = _bars("SPY", benchmark_closes)

    series = factors.compute_raw_factor_series(bars, benchmark)
    snapshot = factors.standardize_snapshot(series)

    assert snapshot.raw["rel_strength_63d"] == pytest.approx(10.0 - 4.0, abs=1e-6)


def test_volume_conf_sign_follows_twenty_day_return_direction() -> None:
    closes_up = [100.0] * 20 + [110.0]
    volumes_up = [1_000_000] * 20 + [2_000_000]
    bars_up = _bars("TEST", closes_up, volumes=volumes_up)

    snapshot_up = factors.standardize_snapshot(factors.compute_raw_factor_series(bars_up))
    assert snapshot_up.raw["volume_conf"] is not None
    assert snapshot_up.raw["volume_conf"] > 0

    closes_down = [100.0] * 20 + [90.0]
    bars_down = _bars("TEST", closes_down, volumes=volumes_up)
    snapshot_down = factors.standardize_snapshot(factors.compute_raw_factor_series(bars_down))
    assert snapshot_down.raw["volume_conf"] is not None
    assert snapshot_down.raw["volume_conf"] < 0


# ---------------------------------------------------------------------------
# Standardization: analytic median/MAD z-score, shrinkage, warmup
# ---------------------------------------------------------------------------


def test_standardize_series_matches_hand_computed_median_mad_z_score() -> None:
    history = [float(value) for value in range(1, 21)]  # 1..20, min_obs satisfied at 60? no.
    # min_obs default is 60; use a smaller min_obs to exercise the formula directly.
    z, warmup_ok = factors._standardize_series(history, min_obs=20, window=20)

    median = 10.5
    mad = 7.413  # median absolute deviation of 1..20 scaled by 1.4826
    expected = (20.0 - median) / mad
    assert warmup_ok is True
    assert z == pytest.approx(expected, abs=1e-3)


def test_standardize_series_returns_none_below_min_obs() -> None:
    history = [1.0, 2.0, 3.0]

    z, warmup_ok = factors._standardize_series(history, min_obs=60)

    assert z is None
    assert warmup_ok is False


def test_standardize_series_returns_none_when_current_value_missing() -> None:
    history = [1.0] * 100 + [None]

    z, warmup_ok = factors._standardize_series(history, min_obs=60)

    assert z is None
    assert warmup_ok is False


def test_standardize_series_z_score_is_clipped_to_plus_minus_three() -> None:
    history = [0.0] * 99 + [1_000_000.0]

    z, warmup_ok = factors._standardize_series(history, min_obs=60)

    assert warmup_ok is True
    assert z == 3.0


def test_standardize_series_shrinks_short_history_denominator_toward_pooled_mad() -> None:
    # 60 observations (the min_obs floor), constant except the last value.
    history = [10.0] * 59 + [20.0]

    z_no_pool, _ = factors._standardize_series(history, min_obs=60, window=252)
    z_with_pool, _ = factors._standardize_series(history, min_obs=60, window=252, pooled_mad=50.0)

    # A large pooled MAD widens the denominator, so the shrunk z-score must
    # be smaller in magnitude than the own-MAD-only z-score.
    assert z_no_pool is not None
    assert z_with_pool is not None
    assert abs(z_with_pool) < abs(z_no_pool)


def test_standardize_series_shrinkage_vanishes_at_full_window() -> None:
    history = [10.0] * 251 + [20.0]  # exactly `window` observations

    z_no_pool, _ = factors._standardize_series(history, min_obs=60, window=252)
    z_with_pool, _ = factors._standardize_series(history, min_obs=60, window=252, pooled_mad=999.0)

    # lambda = min(1, n/window) == 1 at a full window, so pooled_mad should
    # have no effect at all.
    assert z_no_pool == pytest.approx(z_with_pool)


# ---------------------------------------------------------------------------
# Cross-sectional rank
# ---------------------------------------------------------------------------


def test_cross_sectional_rank_bounds_and_midpoint() -> None:
    peers = [1.0, 2.0, 3.0, 4.0]

    assert factors._cross_sectional_rank(0.0, peers) == pytest.approx(-1.0)
    assert factors._cross_sectional_rank(5.0, peers) == pytest.approx(1.0)


def test_cross_sectional_rank_handles_ties_via_average_rank() -> None:
    peers = [1.0, 1.0, 1.0]

    # value ties all three peers: pool = [1,1,1,1] (0-indexed positions 0..3),
    # average rank of all tied positions = 1.5 -> (2*1.5/3) - 1 = 0.0
    assert factors._cross_sectional_rank(1.0, peers) == pytest.approx(0.0)


def test_cross_sectional_rank_with_single_peer_is_zero() -> None:
    assert factors._cross_sectional_rank(5.0, []) == 0.0


# ---------------------------------------------------------------------------
# Fundamental factors: fixed-scale standardization, None propagation
# ---------------------------------------------------------------------------


def test_fundamental_factors_are_none_without_fundamentals_input() -> None:
    bars = _flat_series("TEST", length=280)

    snapshot = factors.compute_factor_snapshot(bars, fundamentals=None)

    assert snapshot.raw["quality_gpa"] is None
    assert snapshot.raw["fcf_yield_cont"] is None
    assert snapshot.raw["balance_cont"] is None
    assert snapshot.warmup_ok["quality_gpa"] is False


def test_quality_gpa_prefers_gross_profit_to_assets_over_roa_fallback() -> None:
    bars = _flat_series("TEST", length=280)

    with_gpa = factors.compute_factor_snapshot(
        bars, fundamentals={"gross_profit_to_assets_pct": 40.0, "roa_pct": 5.0}
    )
    assert with_gpa.raw["quality_gpa"] == 40.0

    fallback_to_roa = factors.compute_factor_snapshot(
        bars, fundamentals={"gross_profit_to_assets_pct": None, "roa_pct": 5.0}
    )
    assert fallback_to_roa.raw["quality_gpa"] == 5.0


def test_fixed_scale_standardize_clips_to_plus_minus_three() -> None:
    assert factors._fixed_scale_standardize(1000.0, scale=20.0) == 3.0
    assert factors._fixed_scale_standardize(-1000.0, scale=20.0) == -3.0
    assert factors._fixed_scale_standardize(20.0, scale=20.0) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# Earnings surprise PEAD
# ---------------------------------------------------------------------------


def test_earnings_surprise_pead_is_none_without_events() -> None:
    bars = _flat_series("TEST", length=280)

    snapshot = factors.compute_factor_snapshot(bars, earnings_events=None)

    assert snapshot.raw["earnings_surprise_pead"] is None
    assert snapshot.warmup_ok["earnings_surprise_pead"] is False


def test_earnings_surprise_pead_is_sue_scaled_and_decayed() -> None:
    # Bars must extend past the last earnings report date, or every event is
    # filtered out as "future" relative to as_of.
    bars = _flat_series("TEST", length=280, start=date(2026, 1, 1))
    as_of = bars[-1].date
    events = [
        EarningsSurprise(symbol="TEST", report_date="2025-01-01", surprise_pct=1.0),
        EarningsSurprise(symbol="TEST", report_date="2025-04-01", surprise_pct=2.0),
        EarningsSurprise(symbol="TEST", report_date="2025-07-01", surprise_pct=3.0),
        EarningsSurprise(symbol="TEST", report_date="2025-10-01", surprise_pct=4.0),
        EarningsSurprise(symbol="TEST", report_date="2026-01-05", surprise_pct=20.0),
    ]

    snapshot = factors.compute_factor_snapshot(bars, earnings_events=events, as_of=as_of)

    trailing = [1.0, 2.0, 3.0, 4.0]
    import math
    import statistics as stats

    mean = stats.fmean(trailing)
    stdev = stats.pstdev(trailing)
    sue = (20.0 - mean) / stdev
    days_since = (date.fromisoformat(as_of) - date(2026, 1, 5)).days
    expected_raw = sue * math.exp(-days_since / 60)
    assert snapshot.raw["earnings_surprise_pead"] == pytest.approx(expected_raw)
    assert snapshot.warmup_ok["earnings_surprise_pead"] is True


def test_earnings_surprise_pead_ignores_future_events() -> None:
    bars = _flat_series("TEST", length=280, start=date(2026, 1, 1))
    as_of = bars[-1].date
    events = [EarningsSurprise(symbol="TEST", report_date="2099-01-01", surprise_pct=50.0)]

    snapshot = factors.compute_factor_snapshot(bars, earnings_events=events, as_of=as_of)

    assert snapshot.raw["earnings_surprise_pead"] is None


def test_earnings_surprise_pead_needs_at_least_four_trailing_quarters() -> None:
    bars = _flat_series("TEST", length=280, start=date(2026, 1, 1))
    as_of = bars[-1].date
    events = [
        EarningsSurprise(symbol="TEST", report_date="2025-01-01", surprise_pct=1.0),
        EarningsSurprise(symbol="TEST", report_date="2025-04-01", surprise_pct=2.0),
        EarningsSurprise(symbol="TEST", report_date="2026-01-05", surprise_pct=20.0),
    ]

    snapshot = factors.compute_factor_snapshot(bars, earnings_events=events, as_of=as_of)

    assert snapshot.raw["earnings_surprise_pead"] is None
    assert snapshot.warmup_ok["earnings_surprise_pead"] is False


# ---------------------------------------------------------------------------
# Coverage
# ---------------------------------------------------------------------------


def test_coverage_is_share_of_factor_names_with_standardized_values() -> None:
    bars = _flat_series("TEST", length=1)

    snapshot = factors.compute_factor_snapshot(bars)

    # Nothing has warmed up at all with a single bar.
    assert snapshot.coverage == 0.0


def test_coverage_increases_as_more_factors_warm_up() -> None:
    short = factors.compute_factor_snapshot(_flat_series("TEST", length=30))
    long = factors.compute_factor_snapshot(_flat_series("TEST", length=280))

    assert long.coverage > short.coverage


# ---------------------------------------------------------------------------
# Composite score / strength / confidence
# ---------------------------------------------------------------------------


def test_composite_score_is_zero_when_nothing_is_available() -> None:
    assert factors.composite_score({}) == 0.0


def test_composite_score_is_positive_for_uniformly_positive_signals() -> None:
    standardized = dict.fromkeys(factors.FACTOR_NAMES, 2.0)

    score = factors.composite_score(standardized)

    assert score > 0
    assert score <= 100.0


def test_composite_score_matches_hand_computed_tanh_formula() -> None:
    standardized = {"mom_12_1": 1.0, "low_vol": -1.0}
    weights = {"mom_12_1": 0.6, "low_vol": 0.4}

    score = factors.composite_score(standardized, weights=weights)

    weighted_mean = (1.0 * 0.6 + -1.0 * 0.4) / 1.0
    import math

    expected = round(100 * math.tanh(weighted_mean / 1.5), 2)
    assert score == expected


def test_composite_score_renormalizes_over_available_factors_only() -> None:
    # Only one factor available, at weight 0.16 (mom_12_1's default weight);
    # the score should be driven entirely by that one factor after
    # renormalizing, not diluted as if the missing factors were zero.
    standardized = {"mom_12_1": 1.5}

    score = factors.composite_score(standardized)

    import math

    expected = round(100 * math.tanh(1.5 / 1.5), 2)
    assert score == expected


def test_composite_strength_is_bounded_at_one() -> None:
    standardized = dict.fromkeys(factors.FACTOR_NAMES, 3.0)

    assert factors.composite_strength(standardized) == 1.0


def test_signal_agreement_is_neutral_without_any_signal() -> None:
    assert factors.signal_agreement({"mom_12_1": None, "low_vol": 0.0}) == 0.5


def test_signal_agreement_reflects_majority_direction() -> None:
    standardized = {"mom_12_1": 1.0, "low_vol": 1.0, "str_reversal": -1.0}

    assert factors.signal_agreement(standardized) == pytest.approx(2 / 3)


def test_reliability_from_hit_rate_shrinks_toward_prior() -> None:
    # No observations at all: reliability is exactly the prior rate.
    assert factors.reliability_from_hit_rate(0, 0) == 0.5
    # A small sample of all-hits should be pulled well below 1.0.
    assert factors.reliability_from_hit_rate(5, 5) < 0.9
    # A large sample of all-hits should approach 1.0.
    assert factors.reliability_from_hit_rate(995, 1000) > 0.95


def test_composite_confidence_multiplies_components_and_caps_at_point_nine() -> None:
    assert factors.composite_confidence(coverage=1.0, strength=1.0, reliability=1.0) == 0.9
    assert factors.composite_confidence(
        coverage=0.5, strength=0.5, reliability=0.5
    ) == pytest.approx(0.125)


def test_composite_confidence_applies_earnings_dampener() -> None:
    # Use inputs well under the 0.9 cap so the dampener's effect is visible.
    baseline = factors.composite_confidence(coverage=0.5, strength=0.6, reliability=0.6)
    dampened = factors.composite_confidence(
        coverage=0.5, strength=0.6, reliability=0.6, earnings_dampener=0.7
    )

    assert dampened == pytest.approx(baseline * 0.7)


def test_earnings_proximity_dampener_triggers_within_three_sessions() -> None:
    multiplier, note = factors.earnings_proximity_dampener(sessions_until_earnings=2)

    assert multiplier == 0.7
    assert note is not None


def test_earnings_proximity_dampener_is_neutral_further_out() -> None:
    multiplier, note = factors.earnings_proximity_dampener(sessions_until_earnings=10)

    assert multiplier == 1.0
    assert note is None


def test_earnings_proximity_dampener_is_neutral_when_unknown() -> None:
    multiplier, note = factors.earnings_proximity_dampener(sessions_until_earnings=None)

    assert multiplier == 1.0
    assert note is None


def test_regime_confidence_dampener_dampens_conflicting_bullish_signal() -> None:
    multiplier, note = factors.regime_confidence_dampener(score=30.0, market_regime="risk-off")

    assert multiplier == 0.85
    assert note is not None


def test_regime_confidence_dampener_dampens_conflicting_bearish_signal() -> None:
    multiplier, note = factors.regime_confidence_dampener(score=-30.0, market_regime="risk-on")

    assert multiplier == 0.85
    assert note is not None


def test_regime_confidence_dampener_is_neutral_when_aligned_or_neutral_regime() -> None:
    assert factors.regime_confidence_dampener(score=30.0, market_regime="risk-on") == (1.0, None)
    assert factors.regime_confidence_dampener(score=-30.0, market_regime="risk-off") == (1.0, None)
    assert factors.regime_confidence_dampener(score=30.0, market_regime="neutral") == (1.0, None)


def test_composite_confidence_applies_freshness_and_regime_dampener() -> None:
    baseline = factors.composite_confidence(coverage=0.5, strength=0.6, reliability=0.6)
    with_freshness = factors.composite_confidence(
        coverage=0.5, strength=0.6, reliability=0.6, freshness=0.5
    )
    with_regime = factors.composite_confidence(
        coverage=0.5, strength=0.6, reliability=0.6, regime_dampener=0.85
    )

    assert with_freshness == pytest.approx(baseline * 0.5)
    assert with_regime == pytest.approx(baseline * 0.85)


# ---------------------------------------------------------------------------
# Series/snapshot API contract: reusing a precomputed series across dates
# ---------------------------------------------------------------------------


def test_standardize_snapshot_at_an_earlier_index_matches_a_shorter_series() -> None:
    bars = _bars("TEST", [100.0 + index for index in range(300)])
    full_series = factors.compute_raw_factor_series(bars)

    index = 200
    snapshot_from_full = factors.standardize_snapshot(full_series, index=index)
    snapshot_from_truncated = factors.compute_factor_snapshot(bars[: index + 1])

    assert snapshot_from_full.raw["mom_12_1"] == snapshot_from_truncated.raw["mom_12_1"]
    assert snapshot_from_full.standardized["low_vol"] is not None
    assert snapshot_from_full.standardized["low_vol"] == pytest.approx(
        snapshot_from_truncated.standardized["low_vol"], abs=1e-6
    )


def test_compute_factor_snapshot_as_of_selects_the_matching_date() -> None:
    bars = _bars("TEST", [100.0 + index for index in range(300)])
    all_dates = sorted(bar.date for bar in bars)

    snapshot = factors.compute_factor_snapshot(bars, as_of=all_dates[200])

    assert snapshot.as_of == all_dates[200]


def test_compute_factor_snapshot_as_of_falls_back_to_latest_prior_bar() -> None:
    # Report dates commonly fall on weekends/holidays or just after the last
    # collected bar -- as_of need not be an exact bar date. Simulate a
    # Friday-bar / Monday-report_date gap by skipping two calendar days.
    closes = [100.0 + index for index in range(300)]
    bars = [
        bar
        for bar in _bars("TEST", closes)
        if date.fromisoformat(bar.date) < date(2020, 7, 20)
        or date.fromisoformat(bar.date) > date(2020, 7, 21)
    ]
    all_dates = sorted(bar.date for bar in bars)
    gap_date = "2020-07-21"
    assert gap_date not in all_dates
    assert "2020-07-19" in all_dates

    snapshot = factors.compute_factor_snapshot(bars, as_of=gap_date)

    assert snapshot.as_of == "2020-07-19"


def test_compute_factor_snapshot_raises_when_as_of_precedes_all_bars() -> None:
    bars = _bars("TEST", [100.0 + index for index in range(300)])

    with pytest.raises(ValueError, match="no bars available"):
        factors.compute_factor_snapshot(bars, as_of="2000-01-01")


def test_compute_raw_factor_series_rejects_empty_bars() -> None:
    with pytest.raises(ValueError, match="at least one market bar"):
        factors.compute_raw_factor_series([])
