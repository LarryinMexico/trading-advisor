import json
from pathlib import Path

import pytest

from trading_advisor.collectors.sec import (
    SecConfigError,
    collect_sec_live_items,
    collect_sec_live_result,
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
    monkeypatch.delenv("MAX_SEC_REQUESTS_PER_RUN", raising=False)
    monkeypatch.setenv("MAX_PROVIDER_REQUESTS_PER_RUN", "0")

    with pytest.raises(SecConfigError, match="MAX_SEC_REQUESTS_PER_RUN"):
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


def test_sec_etf_skips_companyfacts_request(monkeypatch: pytest.MonkeyPatch) -> None:
    submissions = json.loads((ROOT / "tests/fixtures/sec/submissions_msft.json").read_text())
    requested_urls: list[str] = []

    def fake_request_json(
        url: str,
        *,
        user_agent: str,
        timeout: float,
    ) -> dict[str, object]:
        requested_urls.append(url)
        return submissions

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "1")
    monkeypatch.setattr("trading_advisor.collectors.sec._request_json", fake_request_json)

    result = collect_sec_live_result(
        symbol="SPY",
        cik="0000884394",
        forms=("10-K", "10-Q", "8-K"),
        lookback_days=90,
        as_of_date="2026-06-10",
        include_companyfacts=False,
    )

    assert len(requested_urls) == 1
    assert "/submissions/" in requested_urls[0]
    assert result.warnings == []


def test_sec_companyfacts_failure_keeps_submission_items(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions = json.loads((ROOT / "tests/fixtures/sec/submissions_msft.json").read_text())

    def fake_request_json(
        url: str,
        *,
        user_agent: str,
        timeout: float,
    ) -> dict[str, object]:
        if "/companyfacts/" in url:
            raise SecConfigError("SEC request failed: HTTP Error 404: Not Found")
        return submissions

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "2")
    monkeypatch.setattr("trading_advisor.collectors.sec._request_json", fake_request_json)

    result = collect_sec_live_result(
        symbol="MSFT",
        cik="0000789019",
        forms=("10-Q", "8-K"),
        lookback_days=90,
        as_of_date="2026-06-10",
        include_companyfacts=True,
    )

    assert [item.source_type for item in result.items] == ["filing", "filing"]
    assert result.warnings == ["SEC companyfacts unavailable for MSFT."]


def test_sec_snapshot_anchors_to_latest_financial_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions = json.loads((ROOT / "tests/fixtures/sec/submissions_msft.json").read_text())
    companyfacts = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            _quarter("2025-04-01", "2025-06-30", 100, "CY2025Q2"),
                            _quarter("2025-07-01", "2025-09-30", 110, "CY2025Q3"),
                            _quarter("2025-10-01", "2025-12-31", 120, "CY2025Q4"),
                            _quarter("2026-01-01", "2026-03-31", 130, "CY2026Q1"),
                            _quarter("2026-04-01", "2026-06-30", 999, "CY2026Q2"),
                        ]
                    }
                }
            }
        }
    }
    payloads = [submissions, companyfacts]

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "2")
    monkeypatch.setattr(
        "trading_advisor.collectors.sec._request_json",
        lambda *_args, **_kwargs: payloads.pop(0),
    )

    result = collect_sec_live_result(
        symbol="MSFT",
        cik="0000789019",
        forms=("10-Q", "8-K"),
        lookback_days=90,
        as_of_date="2026-07-03",
    )

    assert result.fundamentals[0].period_end == "2026-03-31"
    assert result.fundamentals[0].metrics["revenue_ttm"] == 460.0
    assert result.fundamentals[0].id.endswith("-asof-2026-07-03")
    assert result.items[-1].id.endswith("-asof-2026-07-03")


def _quarter(start: str, end: str, value: float, frame: str) -> dict[str, object]:
    return {
        "start": start,
        "end": end,
        "val": value,
        "form": "10-Q",
        "filed": end,
        "frame": frame,
    }


def test_sec_8k_item_codes_are_classified_without_directional_stance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    submissions = json.loads((ROOT / "tests/fixtures/sec/submissions_msft.json").read_text())
    submissions["filings"]["recent"]["items"] = ["", "2.02"]

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor test@example.com")
    monkeypatch.setenv("MAX_SEC_REQUESTS_PER_RUN", "1")
    monkeypatch.setattr(
        "trading_advisor.collectors.sec._request_json",
        lambda *_args, **_kwargs: submissions,
    )

    result = collect_sec_live_result(
        symbol="MSFT",
        cik="0000789019",
        forms=("8-K",),
        as_of_date="2026-06-10",
        lookback_days=90,
        include_companyfacts=False,
    )

    assert len(result.items) == 1
    assert result.items[0].raw["item_codes"] == ["2.02"]
    assert result.items[0].raw["event_type"] == "earnings-update"
    assert result.items[0].raw["event_direction"] == 0
    assert "earnings update" in result.items[0].summary
