from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items


def test_fixture_source_items_are_normalized() -> None:
    fixture_path = Path(__file__).parent / "fixtures/sample_report/source_items.json"

    items = load_fixture_source_items(fixture_path)

    assert [item.id for item in items] == [
        "fixture-msft-ai-capex",
        "fixture-tsla-delivery-risk",
        "fixture-spy-market-breadth",
    ]
    assert items[0].symbols == ("MSFT",)
    assert items[1].symbols == ("TSLA",)
    assert "AI infrastructure" in items[0].summary
