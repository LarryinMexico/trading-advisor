from pathlib import Path

import pytest

from trading_advisor.llm.guardrails import GuardrailViolation
from trading_advisor.llm.synthesis import (
    add_synthesis_to_payload,
    build_fallback_synthesis,
    parse_synthesis_response,
)
from trading_advisor.settings import load_provider_config

ROOT = Path(__file__).resolve().parents[1]


def test_parse_synthesis_response_accepts_schema_valid_json() -> None:
    parsed = parse_synthesis_response(
        """
        {
          "executive_summary": "AI infrastructure evidence is constructive but uneven.",
          "key_points": [
            "CoreWeave has direct demand evidence.",
            "Market context remains relevant for mega-cap AI."
          ],
          "risk_notes": [
            "Evidence coverage is still sparse for several watchlist names."
          ]
        }
        """
    )

    assert parsed["executive_summary"].startswith("AI infrastructure")
    assert parsed["key_points"] == [
        "CoreWeave has direct demand evidence.",
        "Market context remains relevant for mega-cap AI.",
    ]
    assert parsed["risk_notes"] == [
        "Evidence coverage is still sparse for several watchlist names."
    ]


def test_parse_synthesis_response_rejects_trading_execution_language() -> None:
    with pytest.raises(GuardrailViolation):
        parse_synthesis_response(
            """
            {
              "executive_summary": "Submit a market order for MSFT.",
              "key_points": ["Allocate 25% of the portfolio to AI names."],
              "risk_notes": ["Broker API setup is required."]
            }
            """
        )


def test_fallback_synthesis_runs_without_live_llm_provider() -> None:
    payload = {
        "report_type": "daily",
        "report_date": "2026-06-09",
        "warnings": [],
        "tickers": [
            {
                "symbol": "CRWV",
                "stance": "buy",
                "confidence": 0.68,
                "evidence_sources": [{"relationship": "direct"}],
            },
            {
                "symbol": "NBIS",
                "stance": "watch",
                "confidence": 0.35,
                "evidence_sources": [{"relationship": "market_context"}],
            },
        ],
    }

    synthesis = build_fallback_synthesis(payload)

    assert synthesis["provider"]["name"] == "local"
    assert synthesis["provider"]["live_api_enabled"] is False
    assert synthesis["coverage"]["ticker_count"] == 2
    assert synthesis["coverage"]["direct_evidence_count"] == 1
    assert "CRWV" in synthesis["executive_summary"]


def test_add_synthesis_uses_fallback_when_provider_live_api_is_disabled() -> None:
    provider_config = load_provider_config(ROOT / "config/providers.yml")
    payload = {
        "report_type": "daily",
        "report_date": "2026-06-09",
        "warnings": [],
        "tickers": [
            {
                "symbol": "CRWV",
                "stance": "buy",
                "confidence": 0.68,
                "evidence_sources": [{"relationship": "direct"}],
            }
        ],
    }

    add_synthesis_to_payload(payload, provider_config=provider_config, use_live_llm=True)

    assert payload["synthesis"]["provider"]["name"] == "local"
    assert payload["synthesis"]["provider"]["fallback_reason"] == "live LLM provider disabled"
