import json
from pathlib import Path

import pytest

from trading_advisor.collectors.sec import (
    SecConfigError,
    collect_sec_live_items,
    load_sec_fixture_items,
    normalize_cik,
)

ROOT = Path(__file__).resolve().parents[1]


def test_normalize_cik_pads_to_ten_digits() -> None:
    assert normalize_cik("789019") == "0000789019"


def test_load_sec_fixture_items_normalizes_filings_and_companyfacts() -> None:
    items = load_sec_fixture_items(
        symbol="MSFT",
        cik="789019",
        submissions_path=ROOT / "tests/fixtures/sec/submissions_msft.json",
        companyfacts_path=ROOT / "tests/fixtures/sec/companyfacts_msft.json",
        forms=("10-Q", "8-K"),
        lookback_days=90,
        as_of_date="2026-06-10",
        fetched_at="2026-06-10T12:00:00+08:00",
    )

    assert [item.id for item in items] == [
        "sec-msft-0000789019-26-000123",
        "sec-msft-0000789019-26-000099",
        "sec-msft-companyfacts-2026-03-31",
    ]
    assert items[0].source_type == "filing"
    assert items[0].provider == "sec"
    assert items[0].symbols == ("MSFT",)
    assert "filed 10-Q" in items[0].summary
    assert items[2].source_type == "fundamentals"
    assert "revenue $70.07B" in items[2].summary
    assert "operating cash flow $31.00B" in items[2].summary
    assert "capex $14.50B" in items[2].summary


def test_collect_sec_live_items_requires_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SEC_USER_AGENT", raising=False)
    monkeypatch.setenv("MAX_PROVIDER_REQUESTS_PER_RUN", "2")

    with pytest.raises(SecConfigError, match="SEC_USER_AGENT"):
        collect_sec_live_items(symbol="MSFT", cik="789019")


def test_collect_sec_live_items_respects_request_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_PROVIDER_REQUESTS_PER_RUN", "0")

    with pytest.raises(SecConfigError, match="MAX_PROVIDER_REQUESTS_PER_RUN"):
        collect_sec_live_items(symbol="MSFT", cik="789019")


def test_collect_sec_live_items_normalizes_mocked_live_payloads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions = ROOT / "tests/fixtures/sec/submissions_msft.json"
    companyfacts = ROOT / "tests/fixtures/sec/companyfacts_msft.json"

    payloads = [submissions, companyfacts]

    def fake_request_json(
        url: str,
        *,
        user_agent: str,
        timeout: float,
    ) -> dict[str, object]:
        assert "trading-advisor" in user_agent
        assert timeout > 0
        assert url.startswith("https://data.sec.gov/")
        return json.loads(payloads.pop(0).read_text())

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_PROVIDER_REQUESTS_PER_RUN", "2")
    monkeypatch.setattr("trading_advisor.collectors.sec._request_json", fake_request_json)

    items = collect_sec_live_items(
        symbol="MSFT",
        cik="789019",
        forms=("10-Q", "8-K"),
        lookback_days=90,
        as_of_date="2026-06-10",
    )

    assert [item.id for item in items] == [
        "sec-msft-0000789019-26-000123",
        "sec-msft-0000789019-26-000099",
        "sec-msft-companyfacts-2026-03-31",
    ]
    assert not payloads
