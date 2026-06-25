from pathlib import Path

from trading_advisor.collectors.rss import load_rss_xml_path_items, parse_rss_xml
from trading_advisor.settings import load_symbol_config

ROOT = Path(__file__).resolve().parents[1]


def test_parse_rss_xml_normalizes_ticker_tagged_news_items() -> None:
    xml_text = (ROOT / "tests/fixtures/rss/market_news.xml").read_text()
    symbols = load_symbol_config(ROOT / "config/symbols.yml")

    items = parse_rss_xml(
        feed_name="local-market-fixture",
        xml_text=xml_text,
        watchlist=["NVDA", "CRWV", "MSFT"],
        aliases_by_symbol=symbols.aliases_by_symbol,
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
    symbols = load_symbol_config(ROOT / "config/symbols.yml")

    items = load_rss_xml_path_items(
        ROOT / "tests/fixtures/rss/market_news.xml",
        watchlist=["NVDA", "CRWV"],
        aliases_by_symbol=symbols.aliases_by_symbol,
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    assert [item.provider for item in items] == ["rss:market_news"]
    assert items[0].symbols == ("CRWV", "NVDA")


def test_parse_rss_xml_uses_config_aliases_without_hardcoded_symbol_aliases() -> None:
    xml_text = """
    <rss version="2.0">
      <channel>
        <item>
          <title>Nebius expands AI cloud capacity</title>
          <link>https://example.test/news/nebius-cloud</link>
          <guid>nebius-cloud</guid>
          <pubDate>Tue, 09 Jun 2026 15:00:00 GMT</pubDate>
          <description>AI cloud demand remains firm.</description>
        </item>
      </channel>
    </rss>
    """
    symbols = load_symbol_config(ROOT / "config/symbols.yml")

    items = parse_rss_xml(
        feed_name="alias-fixture",
        xml_text=xml_text,
        watchlist=["NBIS"],
        aliases_by_symbol=symbols.aliases_by_symbol,
        fetched_at="2026-06-09T22:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].symbols == ("NBIS",)


def test_macro_rss_without_ticker_match_becomes_market_context() -> None:
    items = parse_rss_xml(
        feed_name="federal-reserve",
        xml_text=(ROOT / "tests/fixtures/rss/fed_press.xml").read_text(),
        watchlist=["SPY", "QQQ", "TLT", "MSFT"],
        aliases_by_symbol={},
        category="macro",
        fetched_at="2026-06-25T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].symbols == ("QQQ", "SPY", "TLT")
    assert items[0].raw["category"] == "macro"


def test_cnbc_rss_keeps_only_ticker_matched_items() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    items = parse_rss_xml(
        feed_name="cnbc-markets",
        xml_text=(ROOT / "tests/fixtures/rss/cnbc_markets.xml").read_text(),
        watchlist=["NVDA", "CRWV", "MSFT"],
        aliases_by_symbol=symbols.aliases_by_symbol,
        category="news",
        fetched_at="2026-06-25T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].symbols == ("CRWV", "NVDA")


def test_atom_feed_is_normalized_to_source_item() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")
    items = parse_rss_xml(
        feed_name="sec-atom",
        xml_text=(ROOT / "tests/fixtures/rss/sec_atom.xml").read_text(),
        watchlist=["MSFT"],
        aliases_by_symbol=symbols.aliases_by_symbol,
        category="sec",
        fetched_at="2026-06-25T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].external_id == "urn:sec:accession:0000789019-26-000200"
    assert items[0].url == "https://www.sec.gov/Archives/edgar/data/789019/filing.htm"
    assert items[0].published_at == "2026-06-24T17:30:00Z"
    assert items[0].symbols == ("MSFT",)
