from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.db import connect_database, initialize_database, upsert_source_items
from trading_advisor.memory.evidence import select_evidence_for_symbol
from trading_advisor.memory.retrieval import index_source_items, search_chunks

ROOT = Path(__file__).resolve().parents[1]


def test_sqlite_fts_retrieves_relevant_chunks(tmp_path: Path) -> None:
    db_path = tmp_path / "app.db"
    fixture_path = ROOT / "tests/fixtures/sample_report/source_items.json"
    items = load_fixture_source_items(fixture_path)

    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        upsert_source_items(conn, items)
        index_source_items(conn, items)
        results = search_chunks(conn, "delivery incentives", limit=3)

    assert results
    assert results[0].source_item_id == "fixture-tsla-delivery-risk"
    assert "delivery" in results[0].chunk_text.lower()


def test_retrieval_evidence_selection_supports_ticker_and_market_context() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")

    direct_matches = select_evidence_for_symbol("TSLA", items)
    context_matches = select_evidence_for_symbol("CRWV", items)

    assert direct_matches[0].relationship == "direct"
    assert direct_matches[0].source_item.id == "fixture-tsla-delivery-risk"
    assert context_matches[0].relationship == "market_context"
    assert context_matches[0].source_item.id == "fixture-spy-market-breadth"
