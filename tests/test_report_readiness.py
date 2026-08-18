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


def test_evidence_first_report_allows_controlled_synthesis_fallback(tmp_path: Path) -> None:
    payload = _evidence_payload()
    fallback = {
        "provider": {
            "name": "local",
            "model": "no-investment-synthesis",
            "live_api_enabled": False,
            "fallback_reason": "model output did not pass evidence validation",
        }
    }
    payload["evidence_first_required"] = True
    payload["investment_synthesis"] = fallback
    payload["synthesis"] = fallback
    json_path, html_path = _write_report(tmp_path, payload)

    validated = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert validated["synthesis"] == fallback


def test_push_requires_live_synthesis_and_expected_model(tmp_path: Path) -> None:
    payload = _evidence_payload()
    fallback = {
        "provider": {
            "name": "local",
            "model": "no-investment-synthesis",
            "live_api_enabled": False,
            "fallback_reason": "contract failure",
        }
    }
    payload["evidence_first_required"] = True
    payload["investment_synthesis"] = fallback
    payload["synthesis"] = fallback
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="fallback"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
            require_live_synthesis=True,
            expected_synthesis_model="openai/gpt-oss-20b",
        )

    payload = _evidence_payload()
    json_path, html_path = _write_report(tmp_path, payload)
    with pytest.raises(ReportReadinessError, match="does not match"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
            require_live_synthesis=True,
            expected_synthesis_model="openai/gpt-oss-20b",
        )


def test_readiness_rejects_intraday_bar_and_accepts_completed_session(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["report_date"] = "2026-07-10"
    payload["generated_at"] = "2026-07-10T22:10:00+08:00"
    payload["market_overview"]["completed_bar_cutoff"] = "2026-07-09"
    for metrics in payload["market_overview"]["benchmarks"].values():
        metrics["latest_date"] = "2026-07-10"
    for row in payload["tickers"]:
        row["market_metrics"]["latest_date"] = "2026-07-10"
    for values in payload["market_overview"]["macro"].values():
        values["date"] = "2026-07-10"
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="未完成交易日"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )

    payload["generated_at"] = "2026-07-11T04:15:00+08:00"
    payload["market_overview"]["completed_bar_cutoff"] = "2026-07-10"
    json_path, html_path = _write_report(tmp_path, payload)
    assert validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )


def test_readiness_accepts_friday_bar_on_weekend(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["report_date"] = "2026-07-11"
    payload["generated_at"] = "2026-07-11T12:00:00-04:00"
    payload["market_overview"]["completed_bar_cutoff"] = "2026-07-10"
    for metrics in payload["market_overview"]["benchmarks"].values():
        metrics["latest_date"] = "2026-07-10"
    for row in payload["tickers"]:
        row["market_metrics"]["latest_date"] = "2026-07-10"
    for values in payload["market_overview"]["macro"].values():
        values["date"] = "2026-07-10"
    json_path, html_path = _write_report(tmp_path, payload)

    assert validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )


def test_evidence_first_report_rejects_fallback_with_stale_ai_content(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["evidence_first_required"] = True
    payload["synthesis"]["provider"].update(
        {
            "name": "local",
            "model": "no-investment-synthesis",
            "live_api_enabled": False,
            "fallback_reason": "provider unavailable",
        }
    )
    payload["investment_synthesis"] = payload["synthesis"]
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


def test_evidence_first_weekly_requires_80_percent_valid_applicable_fundamentals(
    tmp_path: Path,
) -> None:
    payload = _evidence_payload()
    payload["report_type"] = "weekly"
    payload["window_start"] = "2026-06-19"
    payload["window_end"] = "2026-06-25"
    payload["tickers"][0].update(
        {
            "asset_type": "equity",
            "fundamental_period_end": "2026-03-31",
            "fundamental_period_type": "ttm",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_source_item_id": "fundamental-msft",
            "fundamental_status": "invalid",
            "fundamental_issues": ["missing fundamental provenance"],
        }
    )
    payload["tickers"][1].update(
        {
            "asset_type": "equity",
            "fundamentals": {"revenue_yoy_pct": 10.0},
            "fundamental_period_end": "2026-03-31",
            "fundamental_period_type": "ttm",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_source_item_id": "fundamental-nvda",
            "fundamental_status": "valid",
            "fundamental_provenance": {
                "revenue_yoy_pct": {
                    "taxonomy": "us-gaap",
                    "period_end": "2026-03-31",
                    "source_item_id": "fundamental-nvda",
                }
            },
        }
    )
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="週報基本面覆蓋不足") as excinfo:
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="weekly",
            expected_watchlist=["MSFT", "NVDA"],
        )

    # The alert email is the only place this failure surfaces, so it has to name
    # the tickers and reasons -- otherwise diagnosing it means reading SQLite by hand.
    details = "\n".join(excinfo.value.details)
    assert "50%" in details
    assert "1/2" in details
    assert "MSFT：invalid" in details
    assert "missing fundamental provenance" in details
    assert "NVDA" not in details


def test_evidence_first_daily_requires_complete_fresh_market_data(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["tickers"][0]["market_metrics"] = {}
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="行情"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_live_daily_cannot_fall_back_to_legacy_report_contract(tmp_path: Path) -> None:
    payload = _payload(report_type="daily", evidence_provider="sec")
    payload["live_data_required"] = True
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="evidence-first"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_rejects_unknown_llm_source_id(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["investment_synthesis"]["market_view"]["source_ids"] = ["invented"]
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="source ID"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_rejects_ineligible_fundamental_claim(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["investment_synthesis"]["per_ticker"] = [
        {
            "symbol": "NVDA",
            "status": "supported",
            "qualitative_view": "neutral",
            "thesis": "測試用途，證據來自不同標的。",
            "bull_points": [],
            "bear_points": [],
            "catalysts": [],
            "risk_flags": [],
            "evidence_refs": ["source:market-msft"],
            "source_ids": ["market-msft"],
        }
    ]
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="claim source"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_accepts_same_symbol_technical_citation_for_non_spy_ticker(
    tmp_path: Path,
) -> None:
    # Regression: build_evidence_index(payload) is called with no ticker_symbols at
    # send-time revalidation. It must still recognize a non-SPY ticker's own technical
    # evidence, not just SPY's, or every legitimately-cited per_ticker technical claim is
    # rejected as an unknown evidence ref right before delivery.
    payload = _evidence_payload()
    payload["source_catalog"].append(
        {
            "id": "market-nvda",
            "provider": "twelve-data",
            "source_type": "market",
            "symbols": ["NVDA"],
            "title": "NVDA market data",
            "url": "https://example.com/nvda",
        }
    )
    nvda_row = next(row for row in payload["tickers"] if row["symbol"] == "NVDA")
    nvda_row["market_metrics"]["return_20d"] = 5.0
    nvda_row["evidence_sources"] = [{"source_id": "market-nvda", "provider": "twelve-data"}]
    payload["investment_synthesis"]["per_ticker"] = [
        {
            "symbol": "NVDA",
            "status": "supported",
            "qualitative_view": "neutral",
            "thesis": "技術面動能延續。",
            "bull_points": [],
            "bear_points": [],
            "catalysts": [],
            "risk_flags": [],
            "evidence_refs": ["technical:NVDA:return_20d"],
            "source_ids": ["market-nvda"],
        }
    ]
    json_path, html_path = _write_report(tmp_path, payload)

    validated = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert validated["report_type"] == "daily"


def test_evidence_first_daily_rejects_directional_ambiguous_news(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["source_catalog"].append(
        {
            "id": "news-msft-related",
            "provider": "finnhub",
            "source_type": "news",
            "symbols": ["MSFT"],
            "subject_status": "ambiguous",
            "observation_only": True,
            "title": "Competitor changes pricing",
            "url": "https://example.com/competitor",
        }
    )
    payload["investment_synthesis"]["per_ticker"] = [
        {
            "symbol": "MSFT",
            "status": "supported",
            "qualitative_view": "constructive",
            "thesis": "競爭對手事件可能帶來正面影響。",
            "bull_points": [],
            "bear_points": [],
            "catalysts": [],
            "risk_flags": [],
            "evidence_refs": ["source:news-msft-related"],
            "source_ids": ["news-msft-related"],
        }
    ]
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="claim source"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_rejects_stale_fundamentals(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["tickers"][0]["fundamental_is_stale"] = True
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="財務資料已過期"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_recomputes_stale_fundamental_age(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["tickers"][0].update(
        {
            "fundamental_period_end": "2014-09-30",
            "fundamental_period_type": "ttm",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_is_stale": False,
            "fundamental_provenance": {
                "revenue_yoy_pct": {
                    "taxonomy": "us-gaap",
                    "period_end": "2014-09-30",
                    "source_item_id": "fundamental-msft",
                }
            },
        }
    )
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="財務資料已過期"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_allows_quarantined_invalid_fundamentals(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["tickers"][0].update(
        {
            "fundamental_period_end": "2026-04-26",
            "fundamental_period_type": "ttm",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_source_item_id": "sec-nvda-old",
            "fundamental_status": "invalid",
            "fundamental_issues": ["missing fundamental provenance"],
        }
    )
    json_path, html_path = _write_report(tmp_path, payload)

    validated = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert validated["tickers"][0]["fundamentals"] == {}
    assert validated["tickers"][0]["fundamental_status"] == "invalid"


def test_evidence_first_daily_allows_quarantined_stale_fundamentals(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["tickers"][0].update(
        {
            "fundamental_period_end": "2018-12-31",
            "fundamental_period_type": "annual",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_source_item_id": "sec-msft-old",
            "fundamental_is_stale": True,
            "fundamental_status": "stale",
            "fundamental_issues": ["fundamental period is stale"],
            "fundamental_provenance": {
                "revenue_yoy_pct": {
                    "taxonomy": "us-gaap",
                    "period_end": "2018-12-31",
                    "source_item_id": "sec-msft-old",
                }
            },
        }
    )
    json_path, html_path = _write_report(tmp_path, payload)

    validated = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type="daily",
        expected_watchlist=["MSFT", "NVDA"],
    )

    assert validated["tickers"][0]["fundamentals"] == {}
    assert validated["tickers"][0]["fundamental_status"] == "stale"


def test_evidence_first_daily_rejects_unquarantined_invalid_fundamentals(
    tmp_path: Path,
) -> None:
    payload = _evidence_payload()
    payload["tickers"][0].update(
        {
            "fundamentals": {"revenue_yoy_pct": 10.0},
            "fundamental_period_end": "2026-04-26",
            "fundamental_period_type": "ttm",
            "fundamental_taxonomy": "us-gaap",
            "fundamental_source_item_id": "sec-nvda-old",
            "fundamental_status": "invalid",
            "fundamental_issues": ["missing fundamental provenance"],
        }
    )
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="未隔離"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


def test_evidence_first_daily_rejects_fixture_and_portfolio_persistence(tmp_path: Path) -> None:
    payload = _evidence_payload()
    payload["source_catalog"][0]["provider"] = "local-fixture"
    payload["portfolio"] = {"quantity": 10, "average_cost": 100}
    json_path, html_path = _write_report(tmp_path, payload)

    with pytest.raises(ReportReadinessError, match="fixture|持股"):
        validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type="daily",
            expected_watchlist=["MSFT", "NVDA"],
        )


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


def _evidence_payload() -> dict[str, object]:
    source = {
        "id": "market-msft",
        "provider": "twelve-data",
        "source_type": "market",
        "symbols": ["MSFT"],
        "title": "Market data",
        "url": "https://example.com/market",
    }
    synthesis = {
        "market_view": {
            "regime": "risk-on",
            "macro_view": "利率環境維持中性。",
            "technical_view": "市場趨勢改善。",
            "risk_chair_view": "整體風險仍可控。",
            "evidence_refs": ["source:market-msft"],
            "source_ids": ["market-msft"],
        },
        "market_drivers": [],
        "watchlist_view": {
            "claim_type": "risk",
            "summary": "觀察清單動能改善。",
            "risk_level": "medium",
            "source_ids": ["market-msft"],
        },
        "per_ticker": [],
        "catalysts": [],
        "risk_summary": [],
        "provider": {
            "name": "groq",
            "model": "openai/gpt-oss-120b",
            "live_api_enabled": True,
            "fallback_reason": None,
        },
    }
    core = ["SPY", "QQQ", "IWM", "RSP", "TLT", "HYG", "LQD", "GLD", "USO", "UUP"]
    return {
        "report_type": "daily",
        "report_date": "2026-06-25",
        "generated_at": "2026-06-26T05:00:00+08:00",
        "provider": {"name": "evidence-first"},
        "market_overview": {
            "completed_bar_cutoff": "2026-06-25",
            "session_basis": "completed_us_session",
            "regime": "risk-on",
            "benchmarks": {
                symbol: {"latest_date": "2026-06-24", "return_1d_pct": 1.0} for symbol in core
            },
            "macro": {
                series: {"value": 4.0, "change": 0.1, "date": "2026-06-24"}
                for series in ["DGS2", "DGS10", "T10Y2Y", "VIXCLS"]
            },
        },
        "source_catalog": [source],
        "investment_synthesis": synthesis,
        "synthesis": synthesis,
        "tickers": [
            {
                "symbol": symbol,
                "stance": "watch",
                "market_metrics": {
                    "latest_date": "2026-06-24",
                    "return_1d_pct": 1.0,
                },
                "evidence_sources": [{"source_id": "market-msft", "provider": "twelve-data"}],
                "fundamentals": {},
                "fundamental_period_end": None,
                "fundamental_period_type": "unavailable",
                "fundamental_taxonomy": None,
                "fundamental_source_item_id": None,
                "fundamental_is_stale": False,
                "fundamental_status": "missing",
                "fundamental_issues": [],
                "fundamental_provenance": {},
            }
            for symbol in ["MSFT", "NVDA"]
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
