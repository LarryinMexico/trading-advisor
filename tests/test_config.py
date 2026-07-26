from pathlib import Path

from trading_advisor.settings import (
    load_calibration_universe_config,
    load_env_file,
    load_market_universe_config,
    load_provider_config,
    load_report_config,
    load_rss_feed_config,
    load_symbol_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[1]


def test_env_example_does_not_require_openai_keys() -> None:
    env_text = (ROOT / ".env.example").read_text()

    assert "OPENAI_API_KEY" not in env_text
    assert "OPENAI_PROJECT_ID" not in env_text
    assert "GROQ_API_KEY" in env_text
    assert "GEMINI_API_KEY" in env_text
    assert "SMTP_USERNAME" in env_text
    assert "SMTP_APP_PASSWORD" in env_text
    assert "REPORT_EMAIL_TO" in env_text


def test_agent_local_harness_paths_are_gitignored() -> None:
    gitignore = (ROOT / ".gitignore").read_text()

    assert ".agents/" in gitignore
    assert ".codex/" in gitignore
    assert "AGENTS.md" in gitignore
    assert "plan.md" in gitignore
    assert ".DS_Store" in gitignore


def test_config_loaders_keep_live_api_disabled_by_default() -> None:
    providers = load_provider_config(ROOT / "config/providers.yml")
    report = load_report_config(ROOT / "config/report.yml")
    watchlist = load_watchlist(ROOT / "config/watchlist.yml")

    assert providers.live_api_enabled is False
    assert providers.default_llm_provider == "gemini"
    assert providers.providers["groq"].max_requests_per_run == 0
    assert report.output_dir == "output"
    assert watchlist.tickers


def test_watchlist_uses_current_v0_ai_infrastructure_tickers() -> None:
    watchlist = load_watchlist(ROOT / "config/watchlist.yml")

    assert "NBIS" in watchlist.tickers
    assert "CRWV" in watchlist.tickers
    assert "UNH" not in watchlist.tickers
    assert "DIS" not in watchlist.tickers
    assert {"TLT", "LLY", "COST", "MCD"}.isdisjoint(watchlist.tickers)


def test_symbol_config_loads_aliases_for_rss_tagging() -> None:
    symbols = load_symbol_config(ROOT / "config/symbols.yml")

    assert symbols.aliases_by_symbol["CRWV"] == ("CoreWeave",)
    assert "Nebius Group" in symbols.aliases_by_symbol["NBIS"]
    assert "NVIDIA" in symbols.aliases_by_symbol["NVDA"]
    assert symbols.cik_by_symbol["MSFT"] == "0000789019"
    assert symbols.asset_type_by_symbol["SPY"] == "etf"
    assert symbols.sec_companyfacts_by_symbol["SPY"] is False
    assert symbols.sec_forms_by_symbol["NBIS"] == ("20-F", "6-K")
    assert symbols.sector_by_symbol["NVDA"] == "technology"


def test_rss_feed_config_contains_vetted_opt_in_sources() -> None:
    feeds = load_rss_feed_config(ROOT / "config/rss_feeds.yml")

    assert [feed.name for feed in feeds.feeds] == [
        "federal-reserve-monetary-policy",
        "cnbc-markets",
    ]
    assert all(feed.enabled for feed in feeds.feeds)


def test_calibration_universe_config_is_a_large_deduplicated_symbol_set() -> None:
    watchlist = load_watchlist(ROOT / "config/watchlist.yml")
    universe = load_calibration_universe_config(ROOT / "config/calibration_universe.yml")

    assert len(universe.tickers) >= 80
    assert len(universe.tickers) == len(set(universe.tickers))
    assert all(ticker == ticker.upper() for ticker in universe.tickers)
    # Calibration-only breadth is meant to dwarf the small, hand-picked
    # report watchlist -- that's the entire point of this separate universe.
    assert len(universe.tickers) > len(watchlist.tickers) * 5
    # No dotted/dashed share classes (e.g. BRK.B) that would break Stooq/
    # Twelve Data symbol lookups.
    assert not any("." in ticker or "-" in ticker for ticker in universe.tickers)


def test_market_universe_config_separates_core_and_sector_proxies() -> None:
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")

    assert universe.core_symbols == (
        "SPY",
        "QQQ",
        "IWM",
        "RSP",
        "TLT",
        "HYG",
        "LQD",
        "GLD",
        "USO",
        "UUP",
    )
    assert "XLK" in universe.sector_symbols
    assert universe.fred_series["DGS10"] == "10-Year Treasury Yield"


def test_rss_feed_config_supports_structured_feeds(tmp_path: Path) -> None:
    path = tmp_path / "rss_feeds.yml"
    path.write_text(
        """
feeds:
  - name: sec-msft
    url: https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=MSFT&output=atom
    enabled: true
    category: sec
  - name: disabled-feed
    url: https://example.test/feed.xml
    enabled: false
    category: news
"""
    )

    feeds = load_rss_feed_config(path)

    assert [feed.name for feed in feeds.feeds] == ["sec-msft", "disabled-feed"]
    assert feeds.enabled_urls() == [
        "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=MSFT&output=atom"
    ]


def test_env_file_can_enable_live_llm_provider_guards(
    tmp_path: Path,
    monkeypatch,
) -> None:
    providers_path = tmp_path / "providers.yml"
    providers_path.write_text(
        """
live_api_enabled: false
default_llm_provider: groq
providers:
  groq:
    api_key_env: GROQ_API_KEY
    base_url: https://api.groq.com/openai/v1
    max_requests_per_run: 0
"""
    )
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "GROQ_API_KEY=test-key",
                "ALLOW_LIVE_API=true",
                "MAX_LLM_REQUESTS_PER_RUN=1",
            ]
        )
    )
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("ALLOW_LIVE_API", raising=False)
    monkeypatch.delenv("MAX_LLM_REQUESTS_PER_RUN", raising=False)

    load_env_file(env_path)
    providers = load_provider_config(providers_path, allow_env_overrides=True)

    assert providers.live_api_enabled is True
    assert providers.providers["groq"].max_requests_per_run == 1
