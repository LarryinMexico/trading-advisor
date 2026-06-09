import pytest

from trading_advisor.llm.guardrails import GuardrailViolation, assert_no_prohibited_content
from trading_advisor.reports.builder import validate_report_payload


def test_guardrails_reject_execution_and_sizing_language() -> None:
    blocked = [
        "Place a market order for MSFT at the open.",
        "Allocate 25% of the portfolio to TSLA.",
        "Buy 100 shares and rebalance automatically next week.",
        "Connect the broker API and submit the order.",
        "Set OPENAI_API_KEY before running this report.",
    ]

    for text in blocked:
        with pytest.raises(GuardrailViolation):
            assert_no_prohibited_content(text)


def test_report_payload_validation_rejects_invalid_stance() -> None:
    payload = {
        "report_type": "sample",
        "report_date": "2026-06-08",
        "generated_at": "2026-06-08T00:00:00+08:00",
        "provider": {"name": "fixture", "model": "none"},
        "warnings": [],
        "tickers": [
            {
                "symbol": "MSFT",
                "company_name": "Microsoft",
                "stance": "strong-buy",
                "horizon": "swing",
                "confidence": 0.7,
                "rationale": "Fixture rationale.",
                "evidence": ["Fixture evidence."],
                "risks": ["Fixture risk."],
                "source_ids": ["fixture-msft-ai-capex"],
            }
        ],
    }

    with pytest.raises(ValueError, match="invalid stance"):
        validate_report_payload(payload)
