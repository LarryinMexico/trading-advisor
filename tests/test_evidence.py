from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.collectors.stooq import load_stooq_csv_dir_items
from trading_advisor.memory.evidence import select_evidence_for_symbol
from trading_advisor.models import SourceItem
from trading_advisor.reports.builder import build_watchlist_report_payload

ROOT = Path(__file__).resolve().parents[1]


def test_evidence_selection_uses_market_context_when_direct_evidence_is_missing() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")

    matches = select_evidence_for_symbol("CRWV", items)

    assert [match.relationship for match in matches] == ["market_context"]
    assert matches[0].source_item.id == "fixture-spy-market-breadth"
    assert matches[0].score > 0


def test_evidence_selection_prioritizes_direct_evidence_over_market_context() -> None:
    fixture_items = load_fixture_source_items(
        ROOT / "tests/fixtures/sample_report/source_items.json"
    )
    stooq_items = load_stooq_csv_dir_items(
        ["NBIS"],
        ROOT / "tests/fixtures/stooq",
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    matches = select_evidence_for_symbol("NBIS", fixture_items + stooq_items)

    assert matches[0].relationship == "direct"
    assert matches[0].source_item.id == "stooq-nbis-2026-06-09"
    assert any(match.relationship == "market_context" for match in matches[1:])


def test_watchlist_report_records_evidence_sources_with_relationships() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")

    payload = build_watchlist_report_payload(
        items,
        watchlist=["CRWV"],
        report_type="daily",
        report_date="2026-06-09",
    )
    row = payload["tickers"][0]

    assert row["symbol"] == "CRWV"
    assert row["stance"] == "watch"
    assert row["source_ids"] == ["fixture-spy-market-breadth"]
    assert row["evidence_sources"] == [
        {
            "source_id": "fixture-spy-market-breadth",
            "relationship": "market_context",
            "score": row["evidence_sources"][0]["score"],
            "relationship_score": row["evidence_sources"][0]["relationship_score"],
            "relevance_score": row["evidence_sources"][0]["relevance_score"],
            "freshness_score": row["evidence_sources"][0]["freshness_score"],
            "quality_score": row["evidence_sources"][0]["quality_score"],
            "provider": "local-fixture",
            "source_type": "fixture",
        }
    ]


def test_watchlist_report_never_fabricates_stance_when_direct_evidence_exists() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")

    payload = build_watchlist_report_payload(
        items,
        watchlist=["MSFT"],
        report_type="daily",
        report_date="2026-06-09",
    )
    row = payload["tickers"][0]

    # MSFT's fixture summary contains "resilient" and "margin pressure";
    # keyword matching used to read that as a buy or hold signal. Without a
    # deterministic quant score, the degraded payload must stay honest.
    assert row["stance"] == "watch"
    assert row["confidence"] == 0.0
    assert row["degraded_reason"]


def test_evidence_score_breakdown_exposes_freshness_relevance_and_quality() -> None:
    fixture_items = load_fixture_source_items(
        ROOT / "tests/fixtures/sample_report/source_items.json"
    )
    stooq_items = load_stooq_csv_dir_items(
        ["NBIS"],
        ROOT / "tests/fixtures/stooq",
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    match = select_evidence_for_symbol("NBIS", fixture_items + stooq_items)[0]

    assert match.source_item.id == "stooq-nbis-2026-06-09"
    assert match.relevance_score > 0
    assert match.freshness_score > 0
    assert match.quality_score > 0
    assert match.score == round(
        match.relationship_score
        + match.relevance_score
        + match.freshness_score
        + match.quality_score,
        3,
    )


def test_freshness_score_decays_meaningfully_with_age_and_is_not_a_flat_constant() -> None:
    fresh = _source_item(
        id="fresh-item",
        symbol="MSFT",
        published_at="2026-07-26T00:00:00+00:00",
        summary="Fresh update.",
        source_type="news",
        url="https://example.test/fresh-item",
    )
    three_days_old = _source_item(
        id="three-days-old-item",
        symbol="MSFT",
        published_at="2026-07-23T00:00:00+00:00",
        summary="Three days old update.",
        source_type="news",
        url="https://example.test/three-days-old-item",
    )
    ancient = _source_item(
        id="ancient-item",
        symbol="MSFT",
        published_at="2020-01-01T00:00:00+00:00",
        summary="Very old update.",
        source_type="news",
        url="https://example.test/ancient-item",
    )

    matches = select_evidence_for_symbol(
        "MSFT",
        [fresh, three_days_old, ancient],
        as_of_date="2026-07-26",
    )
    scores = {match.source_item.id: match.freshness_score for match in matches}

    # A same-day item should score near the 5.0 ceiling.
    assert scores["fresh-item"] > 4.5
    # A 3-day-old news item is at the news half-life: roughly half the fresh score.
    assert 2.0 < scores["three-days-old-item"] < 3.0
    # A multi-year-old item should have decayed to nearly nothing, not ~0.18 for everything.
    assert scores["ancient-item"] < 0.01
    assert scores["fresh-item"] > scores["three-days-old-item"] > scores["ancient-item"]


def test_freshness_score_uses_slower_decay_for_non_news_source_types() -> None:
    filing = _source_item(
        id="filing-item",
        symbol="MSFT",
        published_at="2026-06-26T00:00:00+00:00",
        summary="30 days old filing.",
        source_type="filing",
        url="https://example.test/filing-item",
    )
    news = _source_item(
        id="news-item",
        symbol="MSFT",
        published_at="2026-06-26T00:00:00+00:00",
        summary="30 days old news.",
        source_type="news",
        url="https://example.test/news-item",
    )

    matches = select_evidence_for_symbol(
        "MSFT",
        [filing, news],
        as_of_date="2026-07-26",
    )
    scores = {match.source_item.id: match.freshness_score for match in matches}

    # Both are 30 days old, but filings decay on a 30-day half-life while
    # news decays on a 3-day half-life, so the filing should score much higher.
    assert scores["filing-item"] > scores["news-item"]


def test_evidence_selection_ranks_newer_direct_sources_when_quality_is_equal() -> None:
    older = _source_item(
        id="fixture-msft-old",
        symbol="MSFT",
        published_at="2026-06-01T00:00:00Z",
        summary="Microsoft cloud demand was stable earlier in the month.",
        url="https://example.test/msft-old",
    )
    newer = _source_item(
        id="fixture-msft-new",
        symbol="MSFT",
        published_at="2026-06-09T00:00:00Z",
        summary="Microsoft cloud demand improved in the latest update.",
        url="https://example.test/msft-new",
    )

    matches = select_evidence_for_symbol("MSFT", [older, newer])

    assert matches[0].source_item.id == "fixture-msft-new"
    assert matches[0].freshness_score > matches[1].freshness_score


def test_evidence_selection_dedupes_same_source_and_keeps_best_match() -> None:
    older_duplicate = _source_item(
        id="fixture-msft-duplicate-old",
        symbol="MSFT",
        published_at="2026-06-01T00:00:00Z",
        summary="Microsoft cloud demand was stable earlier in the month.",
        url="https://example.test/msft-duplicate",
    )
    newer_duplicate = _source_item(
        id="fixture-msft-duplicate-new",
        symbol="MSFT",
        published_at="2026-06-09T00:00:00Z",
        summary="Microsoft cloud demand improved in the latest update.",
        url="https://example.test/msft-duplicate",
    )

    matches = select_evidence_for_symbol("MSFT", [older_duplicate, newer_duplicate])

    assert [match.source_item.id for match in matches] == ["fixture-msft-duplicate-new"]


def test_evidence_selection_filters_market_context_below_threshold() -> None:
    weak_market_context = _source_item(
        id="weak-market-context",
        symbol="SPY",
        published_at="2020-01-01T00:00:00Z",
        summary="Broad market context without ticker-specific relevance.",
        provider="unknown-provider",
        source_type="unknown",
    )

    matches = select_evidence_for_symbol(
        "CRWV",
        [weak_market_context],
        min_market_context_score=60.0,
    )

    assert matches == []


def test_sec_filing_is_not_cross_ticker_market_context() -> None:
    tlt_filing = _source_item(
        id="sec-tlt-filing",
        symbol="TLT",
        published_at="2026-07-02",
        summary="TLT filed N-CSR with the SEC.",
        provider="sec",
        source_type="filing",
    )

    assert select_evidence_for_symbol("AAPL", [tlt_filing]) == []


def test_macro_source_can_be_cross_ticker_market_context() -> None:
    rates = _source_item(
        id="fred-dgs10",
        symbol="TLT",
        published_at="2026-07-02",
        summary="The 10-year Treasury yield is 4.48%.",
        provider="fred",
        source_type="macro",
    )

    matches = select_evidence_for_symbol("AAPL", [rates])

    assert [match.relationship for match in matches] == ["market_context"]


def _source_item(
    *,
    id: str,
    symbol: str,
    published_at: str,
    summary: str,
    provider: str = "local-fixture",
    source_type: str = "research",
    url: str = "https://example.test/source",
) -> SourceItem:
    return SourceItem(
        id=id,
        source_type=source_type,
        provider=provider,
        external_id=id,
        url=url,
        title=f"{symbol} research update",
        published_at=published_at,
        fetched_at="2026-06-09T22:00:00+08:00",
        summary=summary,
        symbols=(symbol,),
        raw={},
    )
