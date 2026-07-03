from trading_advisor.collectors.finnhub import (
    parse_company_news,
    parse_earnings_calendar,
    parse_market_news,
)


def test_finnhub_company_news_preserves_source_metadata() -> None:
    items = parse_company_news(
        "NVDA",
        [
            {
                "id": 10,
                "datetime": 1782864000,
                "headline": "NVIDIA launches new AI platform",
                "summary": "The company announced a new platform for enterprise customers.",
                "source": "Reuters",
                "url": "https://example.test/nvda-platform",
            }
        ],
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].provider == "finnhub"
    assert items[0].symbols == ("NVDA",)
    assert items[0].url == "https://example.test/nvda-platform"
    assert items[0].raw["source"] == "Reuters"


def test_finnhub_market_news_is_market_context() -> None:
    items = parse_market_news(
        [
            {
                "id": 11,
                "datetime": 1782864000,
                "headline": "Stocks rise as yields ease",
                "summary": "US equities advanced while Treasury yields declined.",
                "source": "Market News",
                "url": "https://example.test/market",
            }
        ],
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    assert items[0].symbols == ("SPY", "QQQ", "TLT")
    assert items[0].raw["market_context"] is True


def test_finnhub_earnings_calendar_filters_watchlist() -> None:
    items = parse_earnings_calendar(
        {
            "earningsCalendar": [
                {"symbol": "NVDA", "date": "2026-07-08", "hour": "amc"},
                {"symbol": "IBM", "date": "2026-07-09", "hour": "bmo"},
            ]
        },
        watchlist=["NVDA", "MSFT"],
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    assert [item.symbols for item in items] == [("NVDA",)]
    assert items[0].source_type == "event"
