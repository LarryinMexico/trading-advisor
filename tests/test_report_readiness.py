from __future__ import annotations

import json
from pathlib import Path

import pytest

from trading_advisor.delivery.readiness import (
    ReportReadinessError,
    validate_report_for_email,
)


def test_daily_live_groq_report_is_ready(tmp_path: Path) -> None:
    json_path, html_path = _write_report(
        tmp_path,
        _payload(
            report_type="daily",
            evidence_provider="sec",
        ),
    )

    payload = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert payload["report_type"] == "daily"


def test_fallback_report_is_not_ready(tmp_path: Path) -> None:
    payload = _payload(report_type="daily", evidence_provider="sec")
    payload["synthesis"]["provider"]["fallback_reason"] = "provider unavailable"
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="fallback"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_missing_report_file_is_not_ready(tmp_path: Path) -> None:
    with pytest.raises(ReportReadinessError, match="JSON report"):
        validate_report_for_email(
            json_path=tmp_path / "missing.json",
            html_path=tmp_path / "missing.html",
            expected_report_type="daily",
            expected_watchlist=["MSFT"],
        )


def test_incomplete_watchlist_is_not_ready(tmp_path: Path) -> None:
    payload = _payload(report_type="daily", evidence_provider="sec")
    payload["tickers"] = payload["tickers"][:1]
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="watchlist"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_daily_fixture_only_report_is_not_ready(tmp_path: Path) -> None:
    json_path, html_path = _write_report(
        tmp_path,
        _payload(report_type="daily", evidence_provider="local-fixture"),
    )

    with pytest.raises(ReportReadinessError, match="non-fixture"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_weekly_requires_exact_seven_day_window(tmp_path: Path) -> None:
    payload = _payload(report_type="weekly", evidence_provider="rss:cnbc-markets")
    payload["window_start"] = "2026-06-20"
    payload["window_end"] = "2026-06-25"
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="seven calendar days"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="weekly",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_weekly_with_warnings_and_data_is_ready(tmp_path: Path) -> None:
    payload = _payload(report_type="weekly", evidence_provider="rss:cnbc-markets")
    payload["window_start"] = "2026-06-19"
    payload["window_end"] = "2026-06-25"
    payload["warnings"] = ["One source failed."]
    json_path, html_path = _write_report(tmp_path, payload)

    validated = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="weekly",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert validated["warnings"] == ["One source failed."]


def _payload(*, report_type: str, evidence_provider: str) -> dict[str, object]:
    return {
        "report_type": report_type,
        "report_date": "2026-06-25",
        "warnings": [],
        "synthesis": {
            "provider": {
                "name": "groq",
                "model": "openai/gpt-oss-120b",
                "live_api_enabled": True,
                "fallback_reason": None,
            }
        },
        "tickers": [
            _ticker("MSFT", evidence_provider),
            _ticker("NVDA", evidence_provider),
        ],
    }


def _ticker(symbol: str, provider: str) -> dict[str, object]:
    return {
        "symbol": symbol,
        "stance": "watch",
        "evidence_sources": [
            {
                "source_id": f"{symbol.lower()}-source",
                "provider": provider,
                "source_type": "news",
            }
        ],
    }


def _write_report(
    tmp_path: Path,
    payload: dict[str, object],
) -> tuple[Path, Path]:
    json_path = tmp_path / "report.json"
    html_path = tmp_path / "report.html"
    json_path.write_text(json.dumps(payload))
    html_path.write_text("<html><body>Report</body></html>")
    return json_path, html_path
