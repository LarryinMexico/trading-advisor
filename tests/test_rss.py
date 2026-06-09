from pathlib import Path

from trading_advisor.collectors.rss import load_rss_xml_path_items, parse_rss_xml

ROOT = Path(__file__).resolve().parents[1]


def test_parse_rss_xml_normalizes_ticker_tagged_news_items() -> None:
    xml_text = (ROOT / "tests/fixtures/rss/market_news.xml").read_text()

    items = parse_rss_xml(
        feed_name="local-market-fixture",
        xml_text=xml_text,
        watchlist=["NVDA", "CRWV", "MSFT"],
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    assert len(items) == 1
    item = items[0]
    assert item.id == "rss-local-market-fixture-nvda-crwv-ai-infra"
    assert item.source_type == "news"
    assert item.provider == "rss:local-market-fixture"
    assert item.external_id == "nvda-crwv-ai-infra"
    assert item.url == "https://example.test/news/nvda-crwv-ai-infra"
    assert item.published_at == "2026-06-09T13:45:00+00:00"
    assert item.symbols == ("CRWV", "NVDA")
    assert "resilient AI infrastructure spending" in item.summary


def test_load_rss_xml_path_items_uses_file_stem_as_feed_name() -> None:
    items = load_rss_xml_path_items(
        ROOT / "tests/fixtures/rss/market_news.xml",
        watchlist=["NVDA", "CRWV"],
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    assert [item.provider for item in items] == ["rss:market_news"]
    assert items[0].symbols == ("CRWV", "NVDA")
