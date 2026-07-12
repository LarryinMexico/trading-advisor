from pathlib import Path

import pytest

import trading_advisor.pipelines.daily_report as daily_report
from trading_advisor.collectors.sec import SecSourceResult
from trading_advisor.delivery.readiness import ReportReadinessError
from trading_advisor.models import SourceItem
from trading_advisor.pipelines.daily_report import run_daily_report
from trading_advisor.settings import load_symbol_config

ROOT = Path(__file__).resolve().parents[1]


def test_failed_weekly_readiness_omits_strategic_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload: dict[str, object] = {"tickers": [{"symbol": "NVDA"}], "warnings": []}
    weekly = {
        "report_type": "weekly",
        "report_date": "2026-07-11",
        "tickers": [{"symbol": "NVDA", "quant_stance": "buy"}],
    }

    def reject(*args: object, **kwargs: object) -> None:
        raise ReportReadinessError("週報基本面覆蓋不足")

    monkeypatch.setattr(daily_report, "validate_report_payload_for_email", reject)
    daily_report._add_latest_weekly_stances(payload, weekly)

    row = payload["tickers"][0]
    assert row["latest_weekly_stance"] is None
    assert row["latest_weekly_report_date"] is None
    assert payload["warnings"] == [
        "Latest weekly report did not pass readiness; strategic context omitted."
    ]


def test_daily_report_pipeline_uses_config_watchlist(tmp_path: Path) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()
    html = result.html_path.read_text()

    assert '"report_type": "daily"' in json_text
    assert '"symbol": "NBIS"' in json_text
    assert '"symbol": "CRWV"' in json_text
    assert '"symbol": "UNH"' not in json_text
    assert '"symbol": "DIS"' not in json_text
    assert not (tmp_path / "2026-06-09-daily-report.md").exists()
    assert "No direct evidence found for NBIS; using market context." in html
    assert '<td class="symbol">CRWV</td>' in html
    assert 'class="watchlist-table"' in html
    assert result.synthesis_status is not None
    assert result.synthesis_status.startswith("Synthesis provider=")


def test_daily_report_does_not_load_package_fixtures_without_explicit_path(
    tmp_path: Path,
) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()

    assert '"provider": "local-fixture"' not in json_text
    assert "fixture-spy-macro" not in json_text


def test_sec_pipeline_uses_symbol_specific_forms_and_companyfacts_capability(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[dict[str, object]] = []

    def fake_collect(**kwargs: object) -> SecSourceResult:
        seen.append(kwargs)
        return SecSourceResult(items=[], warnings=[])

    monkeypatch.setattr(daily_report, "collect_sec_live_result", fake_collect)
    symbol_config = load_symbol_config(ROOT / "config/symbols.yml")

    items, warnings = daily_report._collect_sec_live_items(
        watchlist=["SPY", "NBIS"],
        symbol_config=symbol_config,
        lookback_days=30,
        report_date="2026-06-09",
    )

    assert items == []
    assert warnings == []
    assert seen[0]["include_companyfacts"] is False
    assert seen[0]["forms"] == ("10-K", "10-Q", "8-K")
    assert seen[1]["include_companyfacts"] is True
    assert seen[1]["forms"] == ("20-F", "6-K")


def test_daily_report_pipeline_can_include_stooq_csv_evidence(tmp_path: Path) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        stooq_csv_dir=ROOT / "tests/fixtures/stooq",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()
    html = result.html_path.read_text()

    assert "stooq-nbis-2026-06-09" in json_text
    assert '"synthesis"' in json_text
    assert '"model": "deterministic-fallback"' in json_text
    assert "NBIS closed at 46.90" in html
    assert "<h2>Synthesis</h2>" in html
    assert "No direct evidence found for NBIS" not in html
    assert '"relationship": "direct"' in json_text
    assert '"relationship": "market_context"' in json_text
    assert '"freshness_score"' in json_text
    assert '"quality_score"' in json_text
    assert '"relevance_score"' in json_text


def test_daily_report_uses_yahoo_market_fallback_when_stooq_live_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    yahoo_json = (ROOT / "tests/fixtures/yahoo/spy_chart.json").read_text()

    def fail_stooq(symbol: str) -> SourceItem:
        raise ValueError(f"Stooq CSV for {symbol} does not contain price rows")

    def fake_yahoo(symbol: str) -> SourceItem:
        from trading_advisor.collectors.yahoo import parse_yahoo_chart_json

        return parse_yahoo_chart_json(symbol, yahoo_json, fetched_at="2026-06-09T22:00:00+08:00")

    monkeypatch.setattr(daily_report, "collect_stooq_daily_item", fail_stooq)
    monkeypatch.setattr(daily_report, "collect_yahoo_daily_item", fake_yahoo)

    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        use_stooq_live=True,
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()

    assert "yahoo-spy-2026-06-09" in json_text
    assert '"provider": "yahoo"' in json_text


def test_daily_report_pipeline_can_include_rss_text_evidence(tmp_path: Path) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=ROOT / "config/symbols.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        rss_xml_paths=[ROOT / "tests/fixtures/rss/market_news.xml"],
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()
    html = result.html_path.read_text()

    assert "rss-market-news-nvda-crwv-ai-infra" in json_text
    assert "CoreWeave demand signals" in html
    assert '"symbol": "CRWV"' in json_text
    assert '"relationship": "direct"' in json_text


def test_daily_report_pipeline_can_include_sec_fixture_evidence(tmp_path: Path) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=ROOT / "config/symbols.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        sec_submissions_dir=ROOT / "tests/fixtures/sec",
        sec_companyfacts_dir=ROOT / "tests/fixtures/sec",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-10",
    )

    json_text = result.json_path.read_text()
    html = result.html_path.read_text()

    assert "sec-msft-0000789019-26-000123" in json_text
    assert "sec-msft-companyfacts-2026-03-31" in json_text
    assert '"provider": "sec"' in json_text
    assert "revenue $70.07B" in html
    assert "Sources: fixture" in html
    assert "sec" in html


def test_daily_report_warns_when_sec_fixture_cik_is_missing(tmp_path: Path) -> None:
    symbols_path = tmp_path / "symbols.yml"
    symbols_path.write_text(
        """
symbols:
  MSFT:
    company_name: Microsoft
    aliases:
      - Microsoft
"""
    )

    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=symbols_path,
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        sec_submissions_dir=ROOT / "tests/fixtures/sec",
        sec_companyfacts_dir=ROOT / "tests/fixtures/sec",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-10",
    )

    json_text = result.json_path.read_text()

    assert "SEC CIK missing for MSFT" in json_text


def test_daily_report_ignores_configured_rss_feeds_until_opted_in(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rss_feeds_path = tmp_path / "rss_feeds.yml"
    rss_feeds_path.write_text("feeds:\n  - https://example.test/market.xml\n")

    def fail_if_live_rss_is_used(*_args: object, **_kwargs: object) -> list[SourceItem]:
        raise AssertionError("configured RSS feeds must remain disabled by default")

    monkeypatch.setattr(daily_report, "_collect_rss_url_items", fail_if_live_rss_is_used)

    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=ROOT / "config/symbols.yml",
        rss_feeds_path=rss_feeds_path,
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    assert result.json_path.exists()


def test_daily_report_can_opt_into_configured_rss_feeds(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rss_feeds_path = tmp_path / "rss_feeds.yml"
    rss_feeds_path.write_text("feeds:\n  - https://example.test/market.xml\n")

    def fake_rss_items(*_args: object, **_kwargs: object) -> list[SourceItem]:
        return [
            SourceItem(
                id="rss-config-coreweave-demand",
                source_type="news",
                provider="rss:configured-feed",
                external_id="coreweave-demand",
                url="https://example.test/coreweave-demand",
                title="CoreWeave demand signals improve",
                published_at="2026-06-09T12:00:00Z",
                fetched_at="2026-06-09T12:05:00Z",
                summary=(
                    "CoreWeave reported stronger AI infrastructure demand from "
                    "enterprise customers."
                ),
                symbols=("CRWV",),
                raw={"fixture": True},
            )
        ]

    monkeypatch.setattr(daily_report, "_collect_rss_url_items", fake_rss_items)

    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=ROOT / "config/symbols.yml",
        rss_feeds_path=rss_feeds_path,
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        use_config_rss_feeds=True,
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()

    assert "rss-config-coreweave-demand" in json_text
