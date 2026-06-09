from pathlib import Path

from trading_advisor.pipelines.daily_report import run_daily_report

ROOT = Path(__file__).resolve().parents[1]


def test_daily_report_pipeline_uses_config_watchlist(tmp_path: Path) -> None:
    result = run_daily_report(
        watchlist_path=ROOT / "config/watchlist.yml",
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-09",
    )

    json_text = result.json_path.read_text()
    markdown = result.markdown_path.read_text()
    html = result.html_path.read_text()

    assert '"report_type": "daily"' in json_text
    assert '"symbol": "NBIS"' in json_text
    assert '"symbol": "CRWV"' in json_text
    assert '"symbol": "UNH"' not in json_text
    assert '"symbol": "DIS"' not in json_text
    assert "No direct evidence found for NBIS; using market context." in markdown
    assert "<td>CRWV</td>" in html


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
    markdown = result.markdown_path.read_text()

    assert "stooq-nbis-2026-06-09" in json_text
    assert "NBIS closed at 46.90" in markdown
    assert "No direct evidence found for NBIS" not in markdown
    assert '"relationship": "direct"' in json_text
    assert '"relationship": "market_context"' in json_text
    assert '"freshness_score"' in json_text
    assert '"quality_score"' in json_text
    assert '"relevance_score"' in json_text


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
    markdown = result.markdown_path.read_text()

    assert "rss-market-news-nvda-crwv-ai-infra" in json_text
    assert "CoreWeave demand signals" in markdown
    assert '"symbol": "CRWV"' in json_text
    assert '"relationship": "direct"' in json_text
