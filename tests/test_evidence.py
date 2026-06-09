from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.collectors.stooq import load_stooq_csv_dir_items
from trading_advisor.memory.evidence import select_evidence_for_symbol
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
            "provider": "local-fixture",
            "source_type": "fixture",
        }
    ]
