import json

import pytest

from trading_advisor.llm.investment_synthesis import (
    INVESTMENT_SYNTHESIS_SCHEMA,
    add_investment_synthesis_to_payload,
    build_investment_prompt,
    build_investment_schema,
    parse_investment_synthesis,
)
from trading_advisor.settings import ProviderConfig, ProviderDefinition


def test_investment_synthesis_accepts_chinese_cited_dual_track_judgment() -> None:
    parsed = parse_investment_synthesis(
        json.dumps(_valid_response(), ensure_ascii=False),
        valid_source_ids={"market-spy", "news-nvda"},
        valid_symbols={"NVDA"},
    )

    assert parsed["market_view"]["regime"] == "risk-on"
    assert parsed["focus_tickers"][0]["ai_stance"] == "buy"
    assert parsed["focus_tickers"][0]["source_ids"] == ["news-nvda"]


def test_investment_synthesis_rejects_unknown_source_ids() -> None:
    response = _valid_response()
    response["market_drivers"][0]["source_ids"] = ["invented-source"]

    with pytest.raises(ValueError, match="unknown source id"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda"},
            valid_symbols={"NVDA"},
        )


def test_investment_synthesis_requires_traditional_chinese_analysis() -> None:
    response = _valid_response()
    response["market_view"]["summary"] = "Markets moved higher."

    with pytest.raises(ValueError, match="Traditional Chinese"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda"},
            valid_symbols={"NVDA"},
        )


def test_investment_prompt_is_compact_and_research_only() -> None:
    prompt = build_investment_prompt(
        {
            "report_type": "daily",
            "report_date": "2026-07-01",
            "market_overview": {"regime": "risk-on"},
            "tickers": [
                {
                    "symbol": "NVDA",
                    "stance": "buy",
                    "score": 50,
                    "confidence": 0.8,
                    "source_ids": ["news-nvda"],
                }
            ],
            "source_catalog": [{"id": "news-nvda", "title": "NVIDIA news", "summary": "需求改善"}],
        }
    )

    assert len(prompt) < 5_000
    assert "繁體中文" in prompt
    assert "部位大小" in prompt
    assert "七個頂層欄位都不得省略" in prompt
    assert "沒有內容也必須輸出 []" in prompt
    assert "watchlist_view" in prompt
    assert "portfolio_view" not in prompt
    assert INVESTMENT_SYNTHESIS_SCHEMA["additionalProperties"] is False
    assert INVESTMENT_SYNTHESIS_SCHEMA["properties"]["focus_tickers"]["maxItems"] == 3


def test_investment_prompt_disallows_confirmed_without_explicit_causal_source() -> None:
    prompt = build_investment_prompt(
        {
            "report_type": "daily",
            "report_date": "2026-07-02",
            "market_overview": {"regime": "neutral"},
            "tickers": [],
            "source_catalog": [
                {
                    "id": "market-spy",
                    "title": "SPY market data",
                    "summary": "SPY 上漲",
                    "causal_link_explicit": False,
                }
            ],
        }
    )

    packet = json.loads(prompt.split("\n\n", 1)[1])

    assert "不得使用 confirmed" in prompt
    assert "causal" not in packet["sources"][0]


def test_investment_schema_only_allows_confirmed_when_explicit_source_is_visible() -> None:
    without_confirmed = build_investment_schema(allow_confirmed=False)
    with_confirmed = build_investment_schema(allow_confirmed=True)

    assert _causality_enum(without_confirmed) == ["likely", "unknown"]
    assert _causality_enum(with_confirmed) == ["confirmed", "likely", "unknown"]
    assert _causality_enum(INVESTMENT_SYNTHESIS_SCHEMA) == [
        "confirmed",
        "likely",
        "unknown",
    ]


def test_investment_schema_restricts_focus_to_packet_evidence() -> None:
    schema = build_investment_schema(
        allow_confirmed=False,
        focus_symbols=["GOOGL", "JPM"],
        focus_claim_types=["news_event"],
    )
    properties = schema["properties"]
    focus_properties = properties["focus_tickers"]["items"]["properties"]
    disagreement_properties = properties["quant_ai_disagreements"]["items"]["properties"]

    assert focus_properties["symbol"]["enum"] == ["GOOGL", "JPM"]
    assert focus_properties["claim_type"]["enum"] == ["news_event"]
    assert disagreement_properties["symbol"]["enum"] == ["GOOGL", "JPM"]


def test_live_synthesis_request_uses_restricted_causality_schema(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_request(provider, *, prompt, model, json_schema):
        captured["schema"] = json_schema
        return json.dumps(_valid_response(), ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload: dict[str, object] = {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {"regime": "risk-on"},
        "tickers": [
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "source_ids": ["news-nvda"],
            }
        ],
        "source_catalog": [
            {
                "id": "market-spy",
                "source_type": "market",
                "symbols": ["SPY"],
                "causal_link_explicit": False,
            },
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "causal_link_explicit": False,
            },
        ],
    }
    provider_config = ProviderConfig(
        live_api_enabled=True,
        default_llm_provider="groq",
        providers={
            "groq": ProviderDefinition(
                name="groq",
                api_key_env="GROQ_API_KEY",
                max_requests_per_run=1,
            )
        },
    )

    add_investment_synthesis_to_payload(
        payload,
        provider_config=provider_config,
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-120b",
    )

    assert _causality_enum(captured["schema"]) == ["likely", "unknown"]
    assert payload["investment_synthesis"]["provider"]["fallback_reason"] is None


def test_investment_prompt_stays_within_budget_for_full_watchlist() -> None:
    prompt = build_investment_prompt(
        {
            "report_type": "daily",
            "report_date": "2026-07-01",
            "market_overview": {
                "regime": "neutral",
                "score": 0,
                "agreement": 0.5,
                "signals": {"trend": 0, "breadth": 0, "credit": 0},
                "benchmarks": {
                    symbol: _large_market_metrics()
                    for symbol in ["SPY", "QQQ", "IWM", "RSP", "TLT", "HYG", "LQD"]
                },
                "sectors": {
                    symbol: _large_market_metrics()
                    for symbol in ["XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU"]
                },
                "macro": {
                    series: {
                        "value": 4.2,
                        "change": 0.1,
                        "date": "2026-07-01",
                        "source_id": f"fred-{series.lower()}",
                    }
                    for series in ["DGS2", "DGS10", "T10Y2Y", "VIXCLS"]
                },
            },
            "tickers": [
                {
                    "symbol": f"S{index}",
                    "stance": "watch",
                    "score": 0,
                    "confidence": 0.5,
                    "market_metrics": _large_market_metrics(),
                    "fundamentals": {
                        "revenue_yoy_pct": 5.0,
                        "eps_yoy_pct": 7.0,
                        "free_cash_flow_ttm": 1_000_000,
                        "price_to_earnings": 30.0,
                        "unused": "x" * 2000,
                    },
                    "source_ids": [f"source-{index}-{suffix}" for suffix in range(6)],
                }
                for index in range(20)
            ],
            "source_catalog": [
                {
                    "id": f"source-{index}-0",
                    "title": f"Source {index}",
                    "summary": "資料" * 1000,
                }
                for index in range(2000)
            ],
        }
    )

    packet = json.loads(prompt.split("\n\n", 1)[1])

    assert len(prompt) < 7_000
    assert len(packet["sources"]) <= 8
    assert sum("f" in row for row in packet["tickers"]) <= 3
    assert sum("trigger" in row for row in packet["tickers"]) <= 3


def test_investment_synthesis_rejects_overlong_narrative() -> None:
    response = _valid_response()
    response["market_view"]["summary"] = "市場" * 301

    with pytest.raises(ValueError, match="length limit"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda"},
            valid_symbols={"NVDA"},
        )


def test_confirmed_market_cause_requires_explicit_causal_source() -> None:
    response = _valid_response()
    response["market_drivers"][0]["causality"] = "confirmed"

    with pytest.raises(ValueError, match="explicit causal source"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda"},
            valid_symbols={"NVDA"},
            confirmed_source_ids=set(),
        )


def test_fundamental_claim_rejects_market_only_source() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["claim_type"] = "fundamental"
    response["focus_tickers"][0]["source_ids"] = ["market-spy"]

    with pytest.raises(ValueError, match="claim source is not eligible"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda"},
            valid_symbols={"NVDA"},
            source_catalog=[
                {
                    "id": "market-spy",
                    "source_type": "market",
                    "symbols": ["SPY"],
                },
                {
                    "id": "news-nvda",
                    "source_type": "news",
                    "symbols": ["NVDA"],
                },
            ],
        )


def test_fundamental_claim_accepts_period_valid_same_symbol_source() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["claim_type"] = "fundamental"
    response["focus_tickers"][0]["source_ids"] = ["fundamental-nvda"]

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "news-nvda", "fundamental-nvda"},
        valid_symbols={"NVDA"},
        source_catalog=[
            {
                "id": "market-spy",
                "source_type": "market",
                "symbols": ["SPY"],
            },
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
            },
            {
                "id": "fundamental-nvda",
                "source_type": "fundamentals",
                "symbols": ["NVDA"],
                "period_valid": True,
            },
        ],
    )

    assert parsed["focus_tickers"][0]["claim_type"] == "fundamental"


def test_watchlist_risk_rejects_cross_ticker_sec_filing() -> None:
    response = _valid_response()
    response["watchlist_view"]["source_ids"] = ["filing-tlt"]

    with pytest.raises(ValueError, match="claim source is not eligible"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda", "filing-tlt"},
            valid_symbols={"NVDA"},
            source_catalog=[
                {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
                {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
                {"id": "filing-tlt", "source_type": "filing", "symbols": ["TLT"]},
            ],
        )


def test_pipeline_claim_cannot_use_companyfacts_alone() -> None:
    response = _valid_response()
    response["focus_tickers"][0].update(
        {
            "symbol": "LLY",
            "claim_type": "fundamental",
            "thesis": "新藥研發管線強勁，FDA approval 可能推動成長。",
            "source_ids": ["fundamental-lly"],
        }
    )

    with pytest.raises(ValueError, match="event claim requires event evidence"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda", "fundamental-lly"},
            valid_symbols={"LLY"},
            source_catalog=[
                {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
                {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
                {
                    "id": "fundamental-lly",
                    "source_type": "fundamentals",
                    "symbols": ["LLY"],
                    "period_valid": True,
                },
            ],
        )


def _valid_response() -> dict[str, object]:
    return {
        "market_view": {
            "regime": "risk-on",
            "claim_type": "market",
            "summary": "大盤趨勢偏多，但仍需留意利率變化。",
            "source_ids": ["market-spy"],
        },
        "market_drivers": [
            {
                "claim": "主要指數上漲與殖利率回落同時發生。",
                "claim_type": "market",
                "causality": "likely",
                "source_ids": ["market-spy"],
            }
        ],
        "watchlist_view": {
            "claim_type": "risk",
            "summary": "觀察清單風險集中於科技與成長因子。",
            "risk_level": "medium",
            "source_ids": ["news-nvda"],
        },
        "focus_tickers": [
            {
                "symbol": "NVDA",
                "claim_type": "news_event",
                "ai_stance": "buy",
                "thesis": "需求與相對強弱均維持正向。",
                "risk": "估值與波動仍偏高。",
                "source_ids": ["news-nvda"],
            }
        ],
        "quant_ai_disagreements": [],
        "catalysts": [],
        "risk_summary": [
            {
                "risk": "利率上升可能壓縮成長股估值。",
                "claim_type": "risk",
                "severity": "high",
                "source_ids": ["market-spy"],
            }
        ],
    }


def _large_market_metrics() -> dict[str, object]:
    return {
        "close": 100.0,
        "return_1d": 1.0,
        "return_5d": 2.0,
        "return_20d": 3.0,
        "sma20": 98.0,
        "sma50": 95.0,
        "atr14": 2.0,
        "realized_volatility_20d": 25.0,
        "volume_ratio_20d": 1.2,
        "relative_strength_20d": 2.0,
        "latest_date": "2026-07-01",
        "unused": "x" * 2000,
    }


def _causality_enum(schema: dict[str, object]) -> list[str]:
    return schema["properties"]["market_drivers"]["items"]["properties"]["causality"]["enum"]
