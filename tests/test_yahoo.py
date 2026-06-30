from pathlib import Path

from trading_advisor.collectors.yahoo import build_yahoo_chart_url, parse_yahoo_chart_json

ROOT = Path(__file__).resolve().parents[1]


def test_build_yahoo_chart_url_uses_no_key_chart_endpoint() -> None:
    assert (
        build_yahoo_chart_url("SPY")
        == "https://query1.finance.yahoo.com/v8/finance/chart/SPY?range=5d&interval=1d"
    )


def test_parse_yahoo_chart_json_creates_market_source_item() -> None:
    json_text = (ROOT / "tests/fixtures/yahoo/spy_chart.json").read_text()

    item = parse_yahoo_chart_json("SPY", json_text, fetched_at="2026-06-09T22:00:00+08:00")

    assert item.id == "yahoo-spy-2026-06-09"
    assert item.source_type == "market"
    assert item.provider == "yahoo"
    assert item.symbols == ("SPY",)
    assert item.external_id == "SPY"
    assert "closed at 540.00" in item.summary
    assert "up 1.12%" in item.summary
