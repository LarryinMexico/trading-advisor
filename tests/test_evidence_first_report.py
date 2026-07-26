from datetime import date
from pathlib import Path

from trading_advisor.analytics import factors
from trading_advisor.analytics.scoring import STRATEGIC_WEIGHTS, TACTICAL_WEIGHTS
from trading_advisor.models import FundamentalSnapshot, MarketBar, SourceItem
from trading_advisor.reports.evidence_first import build_evidence_first_payload
from trading_advisor.settings import load_market_universe_config, load_symbol_config

ROOT = Path(__file__).resolve().parents[1]


def _expected_coverage(snapshot: factors.FactorSnapshot, weights: dict[str, float]) -> float:
    # Mirrors analytics/scoring.py::_coverage: only factors with non-zero
    # weight in the active profile count toward the denominator.
    names = [name for name in factors.FACTOR_NAMES if weights.get(name, 0.0) > 0]
    covered = sum(1 for name in names if snapshot.standardized.get(name) is not None)
    return round(covered / len(names), 2)


def test_evidence_first_report_contains_market_regime_and_quant_fields() -> None:
    watchlist = ["SPY", "NVDA"]
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {
        symbol: _bars(symbol, step=2 if symbol == "NVDA" else 1)
        for symbol in set([*watchlist, *universe.all_symbols])
    }
    items = [
        SourceItem(
            id="news-nvda-demand",
            source_type="news",
            provider="finnhub",
            external_id="1",
            url="https://example.test/nvda",
            title="NVIDIA demand update",
            published_at="2026-06-30",
            fetched_at="2026-07-01T08:00:00+08:00",
            summary="NVIDIA enterprise demand update.",
            symbols=("NVDA",),
            raw={"event_direction": 1},
        )
    ]

    payload = build_evidence_first_payload(
        items=items,
        bars_by_symbol=bars,
        fundamentals_by_symbol={},
        watchlist=watchlist,
        symbol_config=symbols,
        universe=universe,
        report_type="daily",
        report_date="2026-07-01",
    )

    nvda = next(row for row in payload["tickers"] if row["symbol"] == "NVDA")
    assert payload["market_overview"]["regime"] in {"risk-on", "neutral", "risk-off"}
    assert nvda["quant_stance"] == nvda["stance"]
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], as_of="2026-07-01"
    )
    assert nvda["score"] == factors.composite_score(
        expected_snapshot.standardized, weights=TACTICAL_WEIGHTS
    )
    assert nvda["coverage"] == _expected_coverage(expected_snapshot, TACTICAL_WEIGHTS)
    assert nvda["market_metrics"]["return_20d"] > 0
    assert nvda["trigger_condition"]
    assert nvda["invalidation_condition"]
    assert "news-nvda-demand" in {source["id"] for source in payload["source_catalog"]}
    assert "fixture" not in {source["provider"] for source in payload["source_catalog"]}
    assert nvda["quality_components"]["confirmed_event_coverage"] == 1.0


def test_news_without_confirmed_direction_does_not_inflate_event_coverage() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {
        symbol: _bars(symbol, step=2 if symbol == "NVDA" else 1)
        for symbol in set(["NVDA", *universe.all_symbols])
    }
    item = SourceItem(
        id="news-nvda-update",
        source_type="news",
        provider="finnhub",
        external_id="2",
        url="https://example.test/nvda-update",
        title="NVIDIA update",
        published_at="2026-06-30",
        fetched_at="2026-07-01T08:00:00+08:00",
        summary="NVIDIA company update without verified direction.",
        symbols=("NVDA",),
        raw={"subject_status": "confirmed", "observation_only": False},
    )

    payload = build_evidence_first_payload(
        items=[item],
        bars_by_symbol=bars,
        fundamentals_by_symbol={},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="daily",
        report_date="2026-07-01",
    )

    row = payload["tickers"][0]
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], as_of="2026-07-01"
    )
    assert row["coverage"] == _expected_coverage(expected_snapshot, TACTICAL_WEIGHTS)
    # No earnings-surprise data is wired into live collection yet (see
    # collectors/finnhub.py::parse_earnings_surprises), so this factor stays
    # None honestly rather than being inflated by unconfirmed news.
    assert row["score_dimensions"]["earnings_surprise_pead"] is None
    assert row["quality_components"]["confirmed_event_coverage"] == 0.0


def test_weekly_evidence_report_uses_strategic_score() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {
        symbol: _bars(symbol, step=2 if symbol == "NVDA" else 1)
        for symbol in set(["NVDA", *universe.all_symbols])
    }
    fundamental = FundamentalSnapshot(
        id="fundamental-nvda-2026-03-31",
        symbol="NVDA",
        period_end="2026-03-31",
        period_type="ttm",
        taxonomy="us-gaap",
        currency="USD",
        metrics={
            "revenue_yoy_pct": 30.0,
            "free_cash_flow_ttm": 20.0,
            "net_income_ttm": 15.0,
            "net_cash": 10.0,
            "price_to_earnings": 24.0,
            "free_cash_flow_yield_pct": 5.0,
        },
        source_item_id="sec-nvda-facts",
        created_at="2026-04-30T08:00:00+08:00",
        metric_provenance={
            "revenue_yoy_pct": {
                "taxonomy": "us-gaap",
                "period_end": "2026-03-31",
                "source_item_id": "sec-nvda-facts",
            }
        },
    )

    payload = build_evidence_first_payload(
        items=[],
        bars_by_symbol=bars,
        fundamentals_by_symbol={"NVDA": fundamental},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="weekly",
        report_date="2026-07-01",
    )

    row = payload["tickers"][0]
    assert row["horizon"] == "long-term"
    assert row["tactical_stance"] in {"buy", "hold", "sell", "watch"}
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], fundamentals=fundamental.metrics, as_of="2026-07-01"
    )
    assert row["score"] == factors.composite_score(
        expected_snapshot.standardized, weights=STRATEGIC_WEIGHTS
    )
    assert row["strategic_score_dimensions"]["fcf_yield_cont"] is not None


def test_stale_fundamentals_do_not_increase_coverage_or_strategic_score() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {symbol: _bars(symbol, step=1) for symbol in set(["NVDA", *universe.all_symbols])}
    stale = FundamentalSnapshot(
        id="fundamental-nvda-2018-12-31",
        symbol="NVDA",
        period_end="2018-12-31",
        period_type="annual",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_yoy_pct": 100.0, "net_income_ttm": 100.0},
        source_item_id="sec-nvda-old",
        created_at="2026-07-01T08:00:00+08:00",
        is_stale=True,
    )
    stale_item = SourceItem(
        id="sec-nvda-old",
        source_type="fundamentals",
        provider="sec",
        external_id="companyfacts:nvda:2018-12-31",
        url="https://data.sec.gov/example",
        title="NVDA stale company facts",
        published_at="2018-12-31",
        fetched_at="2026-07-01T08:00:00+08:00",
        summary="NVDA stale company facts.",
        symbols=("NVDA",),
        raw={"period_valid": False},
    )

    payload = build_evidence_first_payload(
        items=[stale_item],
        bars_by_symbol=bars,
        fundamentals_by_symbol={"NVDA": stale},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="weekly",
        report_date="2026-07-03",
    )

    row = payload["tickers"][0]
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], fundamentals=None, as_of="2026-07-03"
    )
    assert row["coverage"] == _expected_coverage(expected_snapshot, STRATEGIC_WEIGHTS)
    assert row["fundamental_is_stale"] is True
    assert "sec-nvda-old" not in row["source_ids"]
    assert any(source["id"] == "sec-nvda-old" for source in payload["source_catalog"])
    # A stale snapshot must never leak into the fundamental factors.
    assert row["strategic_score_dimensions"]["quality_gpa"] is None
    assert row["strategic_score_dimensions"]["fcf_yield_cont"] is None


def test_old_fundamentals_are_revalidated_even_if_persisted_flag_is_fresh() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {symbol: _bars(symbol, step=1) for symbol in set(["NVDA", *universe.all_symbols])}
    stale = FundamentalSnapshot(
        id="fundamental-nvda-2018-12-31",
        symbol="NVDA",
        period_end="2018-12-31",
        period_type="annual",
        taxonomy="us-gaap",
        currency="USD",
        metrics={"revenue_yoy_pct": 100.0, "net_income_ttm": 100.0},
        source_item_id="sec-nvda-old",
        created_at="2026-07-01T08:00:00+08:00",
        metric_provenance={
            "revenue_yoy_pct": {
                "taxonomy": "us-gaap",
                "period_end": "2018-12-31",
                "source_item_id": "sec-nvda-old",
            }
        },
        is_stale=False,
    )

    payload = build_evidence_first_payload(
        items=[],
        bars_by_symbol=bars,
        fundamentals_by_symbol={"NVDA": stale},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="weekly",
        report_date="2026-07-03",
    )

    row = payload["tickers"][0]
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], fundamentals=None, as_of="2026-07-03"
    )
    assert row["coverage"] == _expected_coverage(expected_snapshot, STRATEGIC_WEIGHTS)
    assert row["fundamental_status"] == "stale"
    assert row["fundamental_is_stale"] is True
    assert row["strategic_score_dimensions"]["quality_gpa"] is None


def test_failed_calibration_downgrades_stance_but_keeps_factor_score() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {
        symbol: _bars(symbol, step=2 if symbol == "NVDA" else 1)
        for symbol in set(["NVDA", *universe.all_symbols])
    }

    payload = build_evidence_first_payload(
        items=[],
        bars_by_symbol=bars,
        fundamentals_by_symbol={},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="daily",
        report_date="2026-07-03",
        calibration_status="failed",
    )

    row = payload["tickers"][0]
    expected_snapshot = factors.compute_factor_snapshot(
        bars["NVDA"], bars["SPY"], as_of="2026-07-03"
    )
    expected_score = factors.composite_score(
        expected_snapshot.standardized, weights=TACTICAL_WEIGHTS
    )
    assert row["score"] == expected_score
    # A failed calibration must force the reported (quant_stance/stance) to
    # watch, but must NOT hide the underlying tactical read -- that's what
    # tactical_stance/signal_label are for.
    tactical_stance = (
        "buy" if expected_score >= 25 else "sell" if expected_score <= -25 else "watch"
    )
    assert row["tactical_stance"] == tactical_stance
    assert row["quant_stance"] == "watch"
    assert row["stance"] == "watch"
    expected_label = (
        "strong" if expected_score >= 25 else "weak" if expected_score <= -25 else "neutral"
    )
    assert row["signal_label"] == expected_label
    assert payload["quant_calibration_status"] == "failed"
    assert payload["calibration"]["status"] == "failed"


def test_payload_builds_deterministic_upcoming_events_from_source_catalog() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {symbol: _bars(symbol, step=1) for symbol in set(["NVDA", *universe.all_symbols])}
    items = [
        SourceItem(
            id="bls-ppi-2026-07-15",
            source_type="event",
            provider="bls",
            external_id="PPI:2026-07-15",
            url="https://www.bls.gov/schedule/news_release/ppi.htm",
            title="Producer Price Index release",
            published_at="2026-07-15",
            fetched_at="2026-07-09T08:00:00+08:00",
            summary="PPI is scheduled for 2026-07-15.",
            symbols=(),
            raw={
                "event_type": "macro_release",
                "event_date": "2026-07-15",
                "subject_status": "market",
                "market_context": True,
            },
        ),
        SourceItem(
            id="event-nvda-too-far",
            source_type="event",
            provider="finnhub",
            external_id="earnings:NVDA:2026-07-20",
            url=None,
            title="NVDA earnings scheduled",
            published_at="2026-07-20",
            fetched_at="2026-07-09T08:00:00+08:00",
            summary="NVDA earnings are scheduled for 2026-07-20.",
            symbols=("NVDA",),
            raw={"event_type": "earnings", "event_date": "2026-07-20"},
        ),
    ]

    payload = build_evidence_first_payload(
        items=items,
        bars_by_symbol=bars,
        fundamentals_by_symbol={},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="daily",
        report_date="2026-07-09",
    )

    assert payload["upcoming_events"] == [
        {
            "id": "bls-ppi-2026-07-15",
            "date": "2026-07-15",
            "event_type": "macro_release",
            "title": "Producer Price Index release",
            "symbols": [],
            "verification_status": "confirmed",
            "event_scope": "macro_market",
            "source_ids": ["bls-ppi-2026-07-15"],
        }
    ]


def test_source_catalog_preserves_subject_and_future_event_eligibility() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    bars = {symbol: _bars(symbol, step=1) for symbol in set(["NVDA", *universe.all_symbols])}
    items = [
        SourceItem(
            id="news-nvda-launch",
            source_type="news",
            provider="finnhub",
            external_id="news-1",
            url="https://example.test/nvda-launch",
            title="NVIDIA launches a platform",
            published_at="2026-07-01",
            fetched_at="2026-07-01T08:00:00+08:00",
            summary="NVIDIA launched a platform.",
            symbols=("NVDA",),
            raw={
                "subject_symbol": "NVDA",
                "subject_status": "confirmed",
                "observation_only": False,
            },
        ),
        SourceItem(
            id="event-nvda-earnings",
            source_type="event",
            provider="finnhub",
            external_id="earnings:NVDA:2026-07-08",
            url=None,
            title="NVDA earnings scheduled",
            published_at="2026-07-08",
            fetched_at="2026-07-01T08:00:00+08:00",
            summary="NVDA earnings are scheduled for 2026-07-08.",
            symbols=("NVDA",),
            raw={"event_type": "earnings", "event_date": "2026-07-08"},
        ),
    ]

    payload = build_evidence_first_payload(
        items=items,
        bars_by_symbol=bars,
        fundamentals_by_symbol={},
        watchlist=["NVDA"],
        symbol_config=symbols,
        universe=universe,
        report_type="daily",
        report_date="2026-07-03",
    )
    catalog = {item["id"]: item for item in payload["source_catalog"]}

    assert catalog["news-nvda-launch"]["subject_symbol"] == "NVDA"
    assert catalog["news-nvda-launch"]["eligible_claim_types"] == ["news_event"]
    assert catalog["event-nvda-earnings"]["future_event"] is True
    assert catalog["event-nvda-earnings"]["event_date"] == "2026-07-08"


def _bars(
    symbol: str, *, step: float, days: int = 320, end: date = date(2026, 7, 1)
) -> list[MarketBar]:
    # analytics/factors.py factors need deep history (mom_12_1 alone needs
    # 273 bars) to warm up at all, so these wiring tests need far more
    # history than the old bucketed scorer ever required.
    bars = []
    start = end.toordinal() - days + 1
    for index in range(days):
        close = 100 + index * step
        bars.append(
            MarketBar(
                symbol=symbol,
                date=date.fromordinal(start + index).isoformat(),
                open=close - 1,
                high=close + 1,
                low=close - 1,
                close=close,
                volume=1_000_000 + index * 10_000,
                provider="twelve-data",
                fetched_at="2026-07-01T08:00:00+08:00",
            )
        )
    return bars
