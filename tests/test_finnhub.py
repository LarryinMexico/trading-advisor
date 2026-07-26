from trading_advisor.collectors.finnhub import (
    parse_company_news,
    parse_earnings_calendar,
    parse_earnings_surprises,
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
        aliases=("NVIDIA",),
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].provider == "finnhub"
    assert items[0].symbols == ("NVDA",)
    assert items[0].url == "https://example.test/nvda-platform"
    assert items[0].raw["source"] == "Reuters"
    assert items[0].raw["subject_symbol"] == "NVDA"
    assert items[0].raw["subject_status"] == "confirmed"
    assert items[0].raw["observation_only"] is False


def test_finnhub_company_news_marks_summary_only_match_as_ambiguous() -> None:
    items = parse_company_news(
        "COST",
        [
            {
                "id": 13,
                "datetime": 1782864000,
                "headline": "Sam's Club changes its holiday opening schedule",
                "summary": "Costco may face a different holiday traffic pattern.",
                "source": "Example",
                "url": "https://example.test/sams-club",
            }
        ],
        aliases=("Costco",),
    )

    assert len(items) == 1
    assert items[0].raw["subject_symbol"] is None
    assert items[0].raw["subject_status"] == "ambiguous"
    assert items[0].raw["observation_only"] is True


def test_finnhub_company_news_rejects_provider_tag_without_entity_match() -> None:
    items = parse_company_news(
        "NVDA",
        [
            {
                "id": 12,
                "datetime": 1782864000,
                "headline": "Space company schedules another rocket launch",
                "summary": "The private company will launch a satellite next week.",
                "source": "Example",
                "url": "https://example.test/space",
            }
        ],
        aliases=("NVIDIA",),
    )

    assert items == []


def test_finnhub_company_news_dedupes_near_titles_and_caps_results() -> None:
    payload = [
        {
            "id": index,
            "datetime": 1782864000 + index,
            "headline": (
                "NVIDIA launches new enterprise AI platform"
                if index == 0
                else "NVIDIA launches a new enterprise AI platform"
                if index == 1
                else f"NVIDIA update number {index}"
            ),
            "summary": "NVIDIA announced an update.",
            "source": "Reuters",
            "url": f"https://example.test/nvidia-{index}",
        }
        for index in range(8)
    ]

    items = parse_company_news("NVDA", payload, aliases=("NVIDIA",), max_items=5)

    assert len(items) == 5
    assert not {
        "NVIDIA launches new enterprise AI platform",
        "NVIDIA launches a new enterprise AI platform",
    }.issubset({item.title for item in items})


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


def test_parse_earnings_surprises_extracts_percent_and_sorts_by_date() -> None:
    surprises = parse_earnings_surprises(
        "nvda",
        [
            {"period": "2026-04-23", "surprisePercent": 11.4458, "symbol": "NVDA"},
            {"period": "2026-01-22", "surprisePercent": -2.1, "symbol": "NVDA"},
        ],
    )

    assert [surprise.report_date for surprise in surprises] == ["2026-01-22", "2026-04-23"]
    assert surprises[0].symbol == "NVDA"
    assert surprises[1].surprise_pct == 11.4458


def test_parse_earnings_surprises_skips_entries_missing_period_or_surprise() -> None:
    surprises = parse_earnings_surprises(
        "NVDA",
        [
            {"period": "2026-04-23"},  # no surprisePercent
            {"surprisePercent": 5.0},  # no period
            {"period": "", "surprisePercent": 5.0},  # blank period
            {"period": "2026-01-22", "surprisePercent": "not-a-number"},
        ],
    )

    assert surprises == []


def test_parse_earnings_surprises_returns_empty_list_for_non_list_payload() -> None:
    assert parse_earnings_surprises("NVDA", {"unexpected": "shape"}) == []
    assert parse_earnings_surprises("NVDA", None) == []
