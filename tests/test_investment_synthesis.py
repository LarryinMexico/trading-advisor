import json

import pytest

from trading_advisor.llm.investment_synthesis import (
    INVESTMENT_SYNTHESIS_SCHEMA,
    add_investment_synthesis_to_payload,
    build_evidence_index,
    build_investment_prompt,
    build_investment_schema,
    parse_investment_synthesis,
)
from trading_advisor.llm.providers import ProviderCallError
from trading_advisor.settings import ProviderConfig, ProviderDefinition


def test_investment_synthesis_accepts_chinese_cited_dual_track_judgment() -> None:
    parsed = parse_investment_synthesis(
        json.dumps(_valid_response(), ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["market_view"]["regime"] == "risk-on"
    assert parsed["focus_tickers"][0]["ai_stance"] == "buy"
    assert parsed["focus_tickers"][0]["risk_chair"]["quant_alignment"] == "aligned"


def test_investment_synthesis_derives_source_ids_from_evidence_refs() -> None:
    response = _valid_response()

    def remove_redundant_ids(value: object) -> None:
        if isinstance(value, dict):
            if "evidence_refs" in value:
                value.pop("source_ids", None)
            for child in value.values():
                remove_redundant_ids(child)
        elif isinstance(value, list):
            for child in value:
                remove_redundant_ids(child)

    remove_redundant_ids(response)
    response["focus_tickers"][0]["risk_chair"].pop("ai_stance")
    response["focus_tickers"][0]["risk_chair"].pop("quant_alignment")
    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        quant_stances={"NVDA": "buy"},
    )

    assert parsed["market_view"]["source_ids"] == ["market-spy"]
    assert parsed["focus_tickers"][0]["bull_case"]["source_ids"] == [
        "market-nvda",
        "news-nvda",
    ]
    assert parsed["focus_tickers"][0]["risk_chair"]["ai_stance"] == "buy"
    assert parsed["focus_tickers"][0]["risk_chair"]["quant_alignment"] == "aligned"


def test_investment_synthesis_accepts_empty_insufficient_evidence_view() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"][0] = {
        "role": "technical",
        "status": "insufficient_evidence",
        "view": "",
        "evidence_refs": [],
        "source_ids": [],
    }

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["focus_tickers"][0]["analyst_views"][0]["view"] == ""


def test_risk_chair_accepts_macro_context_without_relaxing_ticker_roles() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["risk_chair"]["evidence_refs"] = ["macro:VIXCLS:level"]
    response["focus_tickers"][0]["risk_chair"]["source_ids"] = ["fred-vix"]
    response["market_view"]["source_ids"] = ["fred-vix", "market-spy"]
    evidence = _evidence_index()
    evidence["macro:VIXCLS:level"] = {
        "symbol": None,
        "roles": ["macro", "risk_chair"],
        "source_ids": ["fred-vix"],
        "observation_only": False,
        "value": 16.0,
        "comparator": "VIX 20 threshold",
    }

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda", "fred-vix"},
        valid_symbols={"NVDA"},
        evidence_index=evidence,
        source_catalog=[
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
            {"id": "fred-vix", "source_type": "macro", "symbols": []},
        ],
    )

    assert parsed["focus_tickers"][0]["risk_chair"]["source_ids"] == ["fred-vix"]


def test_risk_chair_accepts_no_unresolved_unknown() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["risk_chair"]["unresolved_unknown"] = ""

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["focus_tickers"][0]["risk_chair"]["unresolved_unknown"] == ""


def test_investment_synthesis_rejects_unknown_source_ids() -> None:
    response = _valid_response()
    response["market_drivers"][0]["source_ids"] = ["invented-source"]

    with pytest.raises(ValueError, match="source_ids do not match evidence_refs"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_investment_synthesis_requires_traditional_chinese_analysis() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "Markets moved higher."

    with pytest.raises(ValueError, match="Traditional Chinese"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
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
    assert "六個頂層欄位都不得省略" in prompt
    assert "沒有內容也必須輸出 []" in prompt
    assert "watchlist_view" in prompt
    assert "只選 1 檔" in prompt
    assert "same symbol" in prompt
    assert "bull_case.role=bull" in prompt
    assert "requires macro:VIXCLS:change" in prompt
    assert "Any 2Y/10Y/curve up/down wording requires that series change ref" in prompt
    assert "Relative strength means 20-day return spread" in prompt
    assert "portfolio_view" not in prompt
    assert INVESTMENT_SYNTHESIS_SCHEMA["additionalProperties"] is False
    assert INVESTMENT_SYNTHESIS_SCHEMA["properties"]["focus_tickers"]["maxItems"] == 3
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["source_ids"]["maxItems"] == 3
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["evidence_refs"]["maxItems"] == 5
    risk_chair = INVESTMENT_SYNTHESIS_SCHEMA["properties"]["focus_tickers"]["items"]["properties"][
        "risk_chair"
    ]
    assert "ai_stance" not in risk_chair["properties"]
    assert "quant_alignment" not in risk_chair["properties"]
    assert (
        INVESTMENT_SYNTHESIS_SCHEMA["properties"]["market_view"]["properties"]["macro_view"][
            "maxLength"
        ]
        == 120
    )
    assert (
        INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["role_view"]["properties"]["view"]["maxLength"] == 80
    )


def test_prompt_packet_reserves_focus_ticker_evidence_when_macro_crowded() -> None:
    prompt = build_investment_prompt(_role_supported_payload())
    packet = json.loads(prompt.split("\n\n", 1)[1])
    evidence_ids = {item["id"] for item in packet["evidence"]}
    source_ids = {source["id"] for source in packet["sources"]}

    assert len(packet["sources"]) <= 6
    assert "market-googl" in source_ids
    assert "fundamental-googl" in source_ids
    assert "news-googl" in source_ids
    assert "technical:GOOGL:return_20d" in evidence_ids
    assert "fundamental:GOOGL:revenue_yoy_pct" in evidence_ids
    assert "source:news-googl" in evidence_ids
    assert all(set(item["src"]).issubset(source_ids) for item in packet["evidence"])
    assert all(values.get("source") in source_ids for values in packet["market"]["macro"].values())


def test_evidence_items_expose_compact_role_hints() -> None:
    prompt = build_investment_prompt(_role_supported_payload())
    packet = json.loads(prompt.split("\n\n", 1)[1])
    by_id = {item["id"]: item for item in packet["evidence"]}

    technical = by_id["technical:GOOGL:return_20d"]
    news = by_id["source:news-googl"]

    assert technical["s"] == "GOOGL"
    assert "technical" in technical["r"]
    assert "bull" in technical["r"]
    assert news["s"] == "GOOGL"
    assert "news_event" in news["r"]
    assert news.get("obs") is not True


def test_focus_selection_prefers_role_supported_ticker_over_score_only() -> None:
    prompt = build_investment_prompt(_role_supported_payload())

    assert "focus_tickers 只能使用 ['GOOGL']" in prompt


def test_multisymbol_news_requires_matching_confirmed_subject() -> None:
    payload = _role_supported_payload()
    news = next(source for source in payload["source_catalog"] if source["id"] == "news-googl")
    news["symbols"] = ["GOOGL", "MSFT"]
    news["subject_symbol"] = "MSFT"

    prompt = build_investment_prompt(payload)
    packet = json.loads(prompt.split("\n\n", 1)[1])

    assert "focus_tickers 只能使用 ['GOOGL']" in prompt
    assert "news-googl" not in {source["id"] for source in packet["sources"]}
    assert "source:news-googl" not in {item["id"] for item in packet["evidence"]}


def test_evidence_index_does_not_duplicate_structured_sources() -> None:
    evidence = build_evidence_index(
        {
            "market_overview": {
                "macro": {"VIXCLS": {"value": 16.0, "change": 0.2, "source_id": "fred-vix"}}
            },
            "tickers": [],
            "source_catalog": [
                {
                    "id": "fred-vix",
                    "source_type": "macro",
                    "title": "VIX",
                    "summary": "latest observation",
                },
                {
                    "id": "news-nvda",
                    "source_type": "news",
                    "symbols": ["NVDA"],
                    "title": "NVIDIA update",
                    "summary": "confirmed company event",
                    "subject_status": "confirmed",
                },
            ],
        },
        sources=[
            {"id": "fred-vix", "type": "macro", "text": "VIX latest observation"},
            {
                "id": "news-nvda",
                "type": "news",
                "text": "NVIDIA update",
                "symbols": ["NVDA"],
            },
        ],
    )

    assert "macro:VIXCLS:level" in evidence
    assert "source:fred-vix" not in evidence
    assert "source:news-nvda" in evidence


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
        evidence_refs=["technical:GOOGL:return_20d"],
        source_ids=["market-googl", "fundamental-googl"],
    )
    properties = schema["properties"]
    focus_properties = properties["focus_tickers"]["items"]["properties"]

    assert focus_properties["symbol"]["enum"] == ["GOOGL", "JPM"]
    assert focus_properties["analyst_views"]["items"] == {"$ref": "#/$defs/role_view"}
    assert "role_evidence_refs" not in schema["$defs"]
    assert schema["$defs"]["evidence_refs"]["items"]["enum"] == ["technical:GOOGL:return_20d"]
    assert schema["$defs"]["source_id"]["enum"] == [
        "market-googl",
        "fundamental-googl",
    ]
    assert schema["$defs"]["source_ids"]["items"] == {"$ref": "#/$defs/source_id"}
    assert "role_source_id" not in schema["$defs"]
    assert "source_ids" not in schema["$defs"]["role_view"]["properties"]
    assert "risk_note" in schema["$defs"]["role_view"]["properties"]
    assert "risk_note" in schema["$defs"]["role_view"]["required"]
    assert "deterministic_facts" not in schema["$defs"]["role_view"]["properties"]


def test_live_provider_schema_requires_every_declared_object_property() -> None:
    schema = build_investment_schema(
        allow_confirmed=True,
        relax_model_constraints=True,
    )
    pending: list[object] = [schema]

    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            properties = value.get("properties")
            if value.get("type") == "object" and isinstance(properties, dict):
                assert set(properties) == set(value.get("required", []))
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)


def test_live_synthesis_request_uses_repairable_provider_schema(monkeypatch) -> None:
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
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {
                "id": "market-spy",
                "source_type": "market",
                "symbols": ["SPY"],
                "causal_link_explicit": False,
            },
            {
                "id": "market-nvda",
                "source_type": "market",
                "symbols": ["NVDA"],
                "causal_link_explicit": False,
            },
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "causal_link_explicit": False,
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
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

    schema = captured["schema"]
    assert "enum" not in _causality_schema(schema)
    market_view = schema["properties"]["market_view"]
    assert "regime" not in market_view["properties"]
    assert "regime" not in market_view["required"]
    catalyst_claim = schema["properties"]["catalysts"]["items"]["properties"]["claim_type"]
    focus_symbol = schema["properties"]["focus_tickers"]["items"]["properties"]["symbol"]
    assert "enum" not in catalyst_claim
    assert "enum" not in focus_symbol
    assert "enum" not in schema["$defs"]["evidence_refs"]["items"]
    assert "enum" not in schema["$defs"]["source_id"]
    assert schema["$defs"]["source_ids"]["minItems"] == 0
    assert schema["$defs"]["source_ids"]["maxItems"] == 6
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["source_ids"]["maxItems"] == 3
    assert schema["$defs"]["evidence_refs"]["maxItems"] == 8
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["evidence_refs"]["maxItems"] == 5
    for field in ("market_drivers", "focus_tickers", "catalysts", "risk_summary"):
        assert schema["properties"][field]["maxItems"] == 6
    assert (
        schema["properties"]["focus_tickers"]["items"]["properties"]["analyst_views"]["maxItems"]
        == 6
    )
    assert (
        INVESTMENT_SYNTHESIS_SCHEMA["properties"]["focus_tickers"]["items"]["properties"][
            "analyst_views"
        ]["maxItems"]
        == 3
    )
    assert payload["investment_synthesis"]["provider"]["fallback_reason"] is None


def test_live_synthesis_derives_missing_market_regime(monkeypatch) -> None:
    response = _valid_response()
    response["market_view"].pop("regime")

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-20b",
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["market_view"]["regime"] == "neutral"


def test_live_synthesis_ignores_model_source_ids_and_derives_them_from_refs(monkeypatch) -> None:
    response = _valid_response()
    response["market_view"]["evidence_refs"] = [
        "macro:VIXCLS:level",
        "technical:SPY:return_20d",
        "macro:VIXCLS:level",
        "technical:SPY:return_20d",
        "macro:VIXCLS:level",
        "technical:SPY:return_20d",
    ]
    response["watchlist_view"]["source_ids"] = [
        "news-nvda",
        "market-spy",
        "market-nvda",
        "news-nvda",
    ]

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-20b",
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["watchlist_view"]["source_ids"] == ["news-nvda"]
    assert synthesis["market_view"]["evidence_refs"] == [
        "macro:VIXCLS:level",
        "technical:SPY:return_20d",
    ]


def test_live_synthesis_repairs_invalid_analyst_role_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"].append(
        {
            "role": "fundamental",
            "status": "supported",
            "view": "新聞顯示基本面趨勢改善。",
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    )

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload: dict[str, object] = {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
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

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    repaired = synthesis["focus_tickers"][0]["analyst_views"][-1]
    assert repaired == {
        "role": "fundamental",
        "status": "insufficient_evidence",
        "view": "證據不足，暫不形成此角色判斷。",
        "evidence_refs": [],
        "source_ids": [],
    }


def test_live_synthesis_repairs_unsupported_growth_language_without_fallback(
    monkeypatch,
) -> None:
    response = _valid_response()
    response["focus_tickers"][0]["bull_case"]["view"] = "成長動能強勁，趨勢延續可期。"

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload: dict[str, object] = {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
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

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["focus_tickers"][0]["bull_case"] == {
        "role": "bull",
        "status": "insufficient_evidence",
        "view": "證據不足，暫不形成此角色判斷。",
        "evidence_refs": [],
        "source_ids": [],
    }


def test_live_synthesis_drops_invalid_catalyst_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["catalysts"] = [
        {
            "date": "2026-07-01",
            "claim_type": "event",
            "title": "已發生事件不應作為催化劑。",
            "symbols": ["NVDA"],
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    ]

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload: dict[str, object] = {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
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

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["catalysts"] == []


def test_live_synthesis_downgrades_unconfirmed_market_driver_without_fallback(
    monkeypatch,
) -> None:
    response = _valid_response()
    response["market_drivers"][0]["causality"] = "confirmed"

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload: dict[str, object] = {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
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

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["market_drivers"][0]["causality"] == "likely"


def test_live_synthesis_drops_bad_catalyst_claim_type_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["catalysts"] = [
        {
            "date": "2026-07-01",
            "claim_type": "news_event",
            "title": "已發生事件不應作為催化劑。",
            "symbols": ["NVDA"],
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    ]

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-120b",
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["catalysts"] == []


def test_live_synthesis_retries_contract_error_then_succeeds(monkeypatch) -> None:
    responses = iter(["{}", json.dumps(_valid_response(), ensure_ascii=False)])
    calls = 0

    def fake_request(provider, *, prompt, model, json_schema):
        nonlocal calls
        calls += 1
        return next(responses)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    config = _provider_config()
    config.providers["groq"] = ProviderDefinition(
        name="groq", api_key_env="GROQ_API_KEY", max_requests_per_run=2
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=config,
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-20b",
    )

    assert calls == 2
    assert payload["synthesis"]["provider"]["fallback_reason"] is None


def test_live_synthesis_falls_back_after_two_contract_errors(monkeypatch) -> None:
    calls = 0

    def fake_request(provider, *, prompt, model, json_schema):
        nonlocal calls
        calls += 1
        return "{}"

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    config = _provider_config()
    config.providers["groq"] = ProviderDefinition(
        name="groq", api_key_env="GROQ_API_KEY", max_requests_per_run=2
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=config,
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-20b",
    )

    assert calls == 2
    assert payload["synthesis"]["provider"]["fallback_reason"]


def test_live_synthesis_does_not_retry_provider_error(monkeypatch) -> None:
    calls = 0

    def fake_request(provider, *, prompt, model, json_schema):
        nonlocal calls
        calls += 1
        raise ProviderCallError("quota exceeded")

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    config = _provider_config()
    config.providers["groq"] = ProviderDefinition(
        name="groq", api_key_env="GROQ_API_KEY", max_requests_per_run=2
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=config,
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-20b",
    )

    assert calls == 1
    assert "quota exceeded" in payload["synthesis"]["provider"]["fallback_reason"]


def test_live_synthesis_removes_invalid_role_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"].append(
        {
            "role": "news",
            "status": "supported",
            "view": "公司消息仍需確認。",
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    )

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-120b",
    )

    synthesis = payload["investment_synthesis"]
    roles = [view["role"] for view in synthesis["focus_tickers"][0]["analyst_views"]]
    assert synthesis["provider"]["fallback_reason"] is None
    assert roles == ["technical", "news_event"]


def test_live_synthesis_drops_invalid_focus_symbol_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["focus_tickers"][0]["symbol"] = "TSLA"

    def fake_request(provider, *, prompt, model, json_schema):
        return json.dumps(response, ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=True,
        provider_name="groq",
        model="openai/gpt-oss-120b",
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["focus_tickers"] == []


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
    assert len(packet["sources"]) <= 6
    assert all(len(str(source.get("text", ""))) <= 50 for source in packet["sources"])
    assert all(isinstance(item.get("r"), list) for item in packet["evidence"])
    assert all(item.get("v") is not None for item in packet["evidence"] if "v" in item)
    assert "role_source_ids" not in packet
    assert all(set(row) <= {"s", "q", "v", "c"} for row in packet["tickers"])


def test_investment_synthesis_rejects_overlong_narrative() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "市場" * 301

    with pytest.raises(ValueError, match="length limit"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_confirmed_market_cause_requires_explicit_causal_source() -> None:
    response = _valid_response()
    response["market_drivers"][0]["causality"] = "confirmed"

    with pytest.raises(ValueError, match="explicit causal source"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            confirmed_source_ids=set(),
            evidence_index=_evidence_index(),
        )


def test_fundamental_claim_rejects_market_only_source() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"] = [
        {
            "role": "fundamental",
            "status": "supported",
            "view": "營收成長維持正向。",
            "evidence_refs": ["technical:NVDA:return_20d"],
            "source_ids": ["market-nvda"],
        }
    ]

    with pytest.raises(ValueError, match="claim source is not eligible"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
            source_catalog=[
                {
                    "id": "market-spy",
                    "source_type": "market",
                    "symbols": ["SPY"],
                },
                {
                    "id": "market-nvda",
                    "source_type": "market",
                    "symbols": ["NVDA"],
                },
            ],
        )


def test_fundamental_claim_accepts_period_valid_same_symbol_source() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"] = [
        {
            "role": "fundamental",
            "status": "supported",
            "view": "營收年增百分之三十，成長動能正向。",
            "evidence_refs": ["fundamental:NVDA:revenue_yoy_pct"],
            "source_ids": ["fundamental-nvda"],
        }
    ]
    evidence_index = _evidence_index()
    evidence_index["fundamental:NVDA:revenue_yoy_pct"] = {
        "symbol": "NVDA",
        "roles": ["fundamental", "bull", "bear", "risk_chair"],
        "source_ids": ["fundamental-nvda"],
        "observation_only": False,
        "value": 30.0,
        "comparator": "prior-year period",
    }

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda", "fundamental-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=evidence_index,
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
                "id": "market-nvda",
                "source_type": "market",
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

    assert parsed["focus_tickers"][0]["analyst_views"][0]["role"] == "fundamental"


def test_watchlist_risk_rejects_cross_ticker_sec_filing() -> None:
    response = _valid_response()
    response["watchlist_view"]["evidence_refs"] = ["source:filing-tlt"]
    evidence = _evidence_index()
    evidence["source:filing-tlt"] = {
        "symbol": "TLT",
        "roles": ["risk_chair"],
        "source_ids": ["filing-tlt"],
        "observation_only": False,
        "value": "TLT filing",
        "comparator": None,
    }

    with pytest.raises(ValueError, match="claim source is not eligible"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda", "filing-tlt"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
            source_catalog=[
                {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
                {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
                {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
                {"id": "filing-tlt", "source_type": "filing", "symbols": ["TLT"]},
            ],
        )


def test_pipeline_claim_cannot_use_companyfacts_alone() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["symbol"] = "LLY"
    response["focus_tickers"][0]["analyst_views"] = [
        {
            "role": "fundamental",
            "status": "supported",
            "view": "新藥研發管線強勁，FDA approval 可能推動成長。",
            "evidence_refs": ["fundamental:LLY:revenue_yoy_pct"],
            "source_ids": ["fundamental-lly"],
        }
    ]
    response["focus_tickers"][0]["bull_case"]["source_ids"] = ["fundamental-lly"]
    response["focus_tickers"][0]["bull_case"]["evidence_refs"] = ["fundamental:LLY:revenue_yoy_pct"]
    response["focus_tickers"][0]["bear_case"]["source_ids"] = ["fundamental-lly"]
    response["focus_tickers"][0]["bear_case"]["evidence_refs"] = ["fundamental:LLY:revenue_yoy_pct"]
    response["focus_tickers"][0]["risk_chair"]["source_ids"] = ["fundamental-lly"]
    response["focus_tickers"][0]["risk_chair"]["evidence_refs"] = [
        "fundamental:LLY:revenue_yoy_pct"
    ]
    evidence_index = _evidence_index()
    evidence_index["fundamental:LLY:revenue_yoy_pct"] = {
        "symbol": "LLY",
        "roles": ["fundamental", "bull", "bear", "risk_chair"],
        "source_ids": ["fundamental-lly"],
        "observation_only": False,
        "value": 30.0,
        "comparator": "prior-year period",
    }

    with pytest.raises(ValueError, match="event claim requires event evidence"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "news-nvda", "fundamental-lly"},
            valid_symbols={"LLY"},
            evidence_index=evidence_index,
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


def test_observation_only_evidence_cannot_support_buy_stance() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"] = [
        {
            "role": "news_event",
            "status": "supported",
            "view": "競爭對手事件可能影響公司。",
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    ]
    evidence = _evidence_index()
    evidence["source:news-nvda"]["observation_only"] = True

    with pytest.raises(ValueError, match="observation-only"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
        )


def test_non_watch_ai_requires_minimum_role_support() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["ai_stance"] = "buy"
    response["focus_tickers"][0]["analyst_views"] = [
        {
            "role": "technical",
            "status": "supported",
            "view": "二十日趨勢仍提供支撐。",
            "evidence_refs": ["technical:NVDA:return_20d"],
            "source_ids": ["market-nvda"],
        },
        {
            "role": "fundamental",
            "status": "insufficient_evidence",
            "view": "證據不足，暫不形成此角色判斷。",
            "evidence_refs": [],
            "source_ids": [],
        },
        {
            "role": "news_event",
            "status": "insufficient_evidence",
            "view": "證據不足，暫不形成此角色判斷。",
            "evidence_refs": [],
            "source_ids": [],
        },
    ]
    response["focus_tickers"][0]["bull_case"] = _insufficient_case("bull")
    response["focus_tickers"][0]["bear_case"] = _insufficient_case("bear")
    response["focus_tickers"][0]["risk_chair"]["evidence_refs"] = ["macro:VIXCLS:level"]
    response["focus_tickers"][0]["risk_chair"]["source_ids"] = ["market-spy"]
    response["focus_tickers"][0]["risk_chair"].pop("ai_stance")
    response["focus_tickers"][0]["risk_chair"].pop("quant_alignment")

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        quant_stances={"NVDA": "buy"},
    )

    assert parsed["focus_tickers"][0]["ai_stance"] == "watch"
    assert parsed["focus_tickers"][0]["risk_chair"]["ai_stance"] == "watch"
    assert parsed["focus_tickers"][0]["risk_chair"]["conclusion"] == (
        "同標的角色支撐有限，AI 暫以觀察處理。"
    )


def test_focus_ticker_without_same_symbol_support_is_dropped() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["ai_stance"] = "buy"
    response["focus_tickers"][0]["analyst_views"] = [
        _insufficient_case("technical"),
        _insufficient_case("fundamental"),
        _insufficient_case("news_event"),
    ]
    response["focus_tickers"][0]["bull_case"] = _insufficient_case("bull")
    response["focus_tickers"][0]["bear_case"] = _insufficient_case("bear")
    response["focus_tickers"][0]["risk_chair"]["evidence_refs"] = ["macro:VIXCLS:level"]
    response["focus_tickers"][0]["risk_chair"]["source_ids"] = ["market-spy"]
    response["focus_tickers"][0]["risk_chair"].pop("ai_stance")
    response["focus_tickers"][0]["risk_chair"].pop("quant_alignment")

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        quant_stances={"NVDA": "buy"},
    )

    assert parsed["focus_tickers"] == []


def test_macro_view_rejects_risk_on_claim_from_rising_yield_alone() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "十年期殖利率上升，支撐風險資產並提升風險偏好。"
    response["market_view"]["evidence_refs"] = ["macro:DGS10:change"]
    evidence = _evidence_index()
    evidence["macro:DGS10:change"] = {
        "symbol": None,
        "roles": ["macro"],
        "source_ids": ["market-spy"],
        "observation_only": True,
        "value": 0.04,
        "comparator": "previous observation",
    }

    with pytest.raises(ValueError, match="yield change cannot imply risk-on"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
        )


def test_positive_rate_change_cannot_imply_improving_risk_appetite() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "十年期殖利率上升，風險偏好改善。"
    response["market_view"]["evidence_refs"] = ["macro:DGS10:change"]
    evidence = _evidence_index()
    evidence["macro:DGS10:change"] = {
        "symbol": None,
        "roles": ["macro", "risk_chair"],
        "source_ids": ["market-spy"],
        "observation_only": False,
        "value": 0.04,
        "comparator": "previous observation",
    }

    with pytest.raises(ValueError, match="rising rates cannot imply improving risk appetite"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
        )


def test_vix_direction_requires_direction_evidence() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "VIX 低於二十且持續下降。"
    response["market_view"]["evidence_refs"] = ["macro:VIXCLS:level"]

    with pytest.raises(ValueError, match="VIX direction requires change evidence"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_risk_chair_vix_direction_requires_direction_evidence() -> None:
    response = _valid_response()
    response["market_view"]["risk_chair_view"] = "VIX 雖低於二十但正在上升。"
    response["market_view"]["evidence_refs"] = ["macro:VIXCLS:level"]

    with pytest.raises(ValueError, match="VIX direction requires change evidence"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_live_parser_neutralizes_vix_direction_without_change_evidence() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "VIX 低於二十且持續下降。"
    response["market_view"]["risk_chair_view"] = "VIX 雖低於二十但正在上升。"
    response["market_view"]["evidence_refs"] = ["macro:VIXCLS:level"]

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        quant_stances={"NVDA": "buy"},
        repair_invalid_analyst_views=True,
    )

    assert parsed["market_view"]["macro_view"] == "宏觀方向證據不足，暫不形成方向判斷。"
    assert parsed["market_view"]["risk_chair_view"] == "宏觀風險證據有限，維持中性觀察。"


def test_market_technical_view_rejects_cross_ticker_evidence() -> None:
    response = _valid_response()
    response["market_view"]["technical_view"] = "NVDA 20日報酬偏強。"
    response["market_view"]["evidence_refs"] = ["technical:SPY:return_20d"]

    with pytest.raises(ValueError, match="does not match named ticker"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_live_parser_neutralizes_cross_ticker_market_technical_view() -> None:
    response = _valid_response()
    response["market_view"]["technical_view"] = "NVDA 20日報酬偏強。"
    response["market_view"]["evidence_refs"] = ["technical:SPY:return_20d"]

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        quant_stances={"NVDA": "buy"},
        repair_invalid_analyst_views=True,
    )

    assert parsed["market_view"]["technical_view"] == "技術證據不足，暫不形成方向判斷。"


def test_yield_direction_requires_change_evidence() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "十年期殖利率上升，市場仍需觀察。"
    response["market_view"]["evidence_refs"] = ["macro:VIXCLS:level"]

    with pytest.raises(ValueError, match="yield direction requires change evidence"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_macro_and_risk_chair_reject_risk_on_from_rising_vix_and_yields() -> None:
    response = _valid_response()
    response["market_view"]["macro_view"] = "VIX小幅上揚但市場偏向風險偏好。"
    response["market_view"]["risk_chair_view"] = "風險環境偏多，但仍需留意波動。"
    response["market_view"]["evidence_refs"] = ["macro:VIXCLS:change"]
    evidence = _evidence_index()
    evidence["macro:VIXCLS:change"] = {
        "symbol": None,
        "roles": ["macro", "risk_chair"],
        "source_ids": ["market-spy"],
        "observation_only": False,
        "value": 0.14,
        "comparator": "previous observation",
    }
    with pytest.raises(ValueError, match="rising VIX cannot imply improving risk appetite"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
        )


def test_relative_strength_language_rejects_ratio_wording() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["analyst_views"][0]["view"] = "相對強弱低於1，短線偏弱。"

    with pytest.raises(ValueError, match="relative strength is a return spread"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_parser_attaches_python_deterministic_facts_for_relative_strength() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["symbol"] = "JPM"
    response["focus_tickers"][0]["analyst_views"][0]["view"] = "JPM 20日相對強弱低於SPY。"
    response["focus_tickers"][0]["analyst_views"][0]["evidence_refs"] = [
        "technical:JPM:relative_strength_20d"
    ]
    response["focus_tickers"][0]["analyst_views"][0]["source_ids"] = ["market-jpm"]
    response["focus_tickers"][0]["risk_chair"]["evidence_refs"] = [
        "technical:JPM:relative_strength_20d"
    ]
    response["focus_tickers"][0]["risk_chair"]["source_ids"] = ["market-jpm"]
    response["focus_tickers"][0]["analyst_views"][1] = _insufficient_case("news_event")
    response["focus_tickers"][0]["bull_case"] = {
        "role": "bull",
        "status": "supported",
        "view": "同標的技術證據提供支持。",
        "evidence_refs": ["technical:JPM:relative_strength_20d"],
        "source_ids": ["market-jpm"],
    }
    response["focus_tickers"][0]["bear_case"] = {
        "role": "bear",
        "status": "supported",
        "view": "同標的技術證據仍需追蹤。",
        "evidence_refs": ["technical:JPM:relative_strength_20d"],
        "source_ids": ["market-jpm"],
    }
    evidence = _evidence_index()
    evidence["technical:JPM:relative_strength_20d"] = {
        "symbol": "JPM",
        "roles": ["technical", "bull", "bear", "risk_chair"],
        "source_ids": ["market-jpm"],
        "observation_only": False,
        "value": 5.176,
        "comparator": "SPY 20-day return spread",
    }

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda", "market-jpm"},
        valid_symbols={"JPM"},
        evidence_index=evidence,
        quant_stances={"JPM": "buy"},
    )

    technical = parsed["focus_tickers"][0]["analyst_views"][0]
    assert technical["deterministic_facts"] == ["20日相對報酬差 +5.18 個百分點。"]


def test_valuation_language_requires_fundamental_comparator() -> None:
    response = _valid_response()
    response["focus_tickers"][0]["bull_case"]["view"] = "目前估值便宜，具備上行空間。"

    with pytest.raises(ValueError, match="valuation language requires fundamental comparator"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_past_event_cannot_be_rendered_as_catalyst() -> None:
    response = _valid_response()
    response["catalysts"] = [
        {
            "date": "2026-06-01",
            "claim_type": "event",
            "title": "已公布的歷史事件。",
            "symbols": ["NVDA"],
            "evidence_refs": ["source:past-event"],
            "source_ids": ["past-event"],
        }
    ]
    evidence = _evidence_index()
    evidence["source:past-event"] = {
        "symbol": "NVDA",
        "roles": ["news_event", "bull", "bear", "risk_chair"],
        "source_ids": ["past-event"],
        "observation_only": False,
        "future_event": False,
        "value": "歷史事件",
        "comparator": None,
    }

    with pytest.raises(ValueError, match="future event"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda", "past-event"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
            source_catalog=[
                {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
                {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
                {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
                {"id": "past-event", "source_type": "event", "symbols": ["NVDA"]},
            ],
        )


def _insufficient_case(role: str) -> dict[str, object]:
    return {
        "role": role,
        "status": "insufficient_evidence",
        "view": "證據不足，暫不形成此角色判斷。",
        "evidence_refs": [],
        "source_ids": [],
    }


def _role_supported_payload() -> dict[str, object]:
    return {
        "report_type": "daily",
        "report_date": "2026-07-01",
        "market_overview": {
            "regime": "risk-on",
            "score": 4,
            "agreement": 0.67,
            "signals": {"trend": 1, "breadth": 1, "rates": 0},
            "benchmarks": {"SPY": _large_market_metrics()},
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": 0.2,
                    "date": "2026-07-01",
                    "source_id": "fred-vix",
                },
                "DGS10": {
                    "value": 4.4,
                    "change": 0.1,
                    "date": "2026-07-01",
                    "source_id": "fred-dgs10",
                },
                "T10Y2Y": {
                    "value": 0.3,
                    "change": 0.1,
                    "date": "2026-07-01",
                    "source_id": "fred-t10y2y",
                },
            },
        },
        "tickers": [
            {
                "symbol": "LLY",
                "stance": "buy",
                "quant_stance": "buy",
                "score": 90,
                "confidence": 0.95,
                "market_metrics": _large_market_metrics(),
                "source_ids": [],
            },
            {
                "symbol": "GOOGL",
                "stance": "buy",
                "quant_stance": "buy",
                "score": 45,
                "confidence": 0.85,
                "market_metrics": _large_market_metrics(),
                "fundamentals": {"revenue_yoy_pct": 12.0, "eps_yoy_pct": 8.0},
                "source_ids": ["market-googl", "fundamental-googl", "news-googl"],
            },
        ],
        "source_catalog": [
            {"id": "fred-vix", "source_type": "macro", "symbols": []},
            {"id": "fred-dgs10", "source_type": "macro", "symbols": []},
            {"id": "fred-t10y2y", "source_type": "macro", "symbols": []},
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-googl", "source_type": "market", "symbols": ["GOOGL"]},
            {
                "id": "fundamental-googl",
                "source_type": "fundamentals",
                "symbols": ["GOOGL"],
                "period_valid": True,
            },
            {
                "id": "news-googl",
                "source_type": "news",
                "symbols": ["GOOGL"],
                "title": "Alphabet company update",
                "summary": "GOOGL confirmed company news.",
                "subject_status": "confirmed",
                "subject_symbol": "GOOGL",
                "observation_only": False,
            },
        ],
    }


def _valid_response() -> dict[str, object]:
    return {
        "market_view": {
            "regime": "risk-on",
            "macro_view": "波動水準偏低，但利率方向仍需持續觀察。",
            "technical_view": "大盤二十日趨勢仍偏多。",
            "risk_chair_view": "風險環境偏多，但不把利率變動直接視為利多。",
            "evidence_refs": ["macro:VIXCLS:level", "technical:SPY:return_20d"],
            "source_ids": ["market-spy"],
        },
        "market_drivers": [
            {
                "claim": "主要指數上漲與殖利率回落同時發生。",
                "claim_type": "market",
                "causality": "likely",
                "evidence_refs": ["technical:SPY:return_20d"],
                "source_ids": ["market-spy"],
            }
        ],
        "watchlist_view": {
            "claim_type": "risk",
            "summary": "觀察清單風險集中於科技與成長因子。",
            "risk_level": "medium",
            "evidence_refs": ["source:news-nvda"],
        },
        "focus_tickers": [
            {
                "symbol": "NVDA",
                "ai_stance": "buy",
                "analyst_views": [
                    {
                        "role": "technical",
                        "status": "supported",
                        "view": "二十日相對強弱維持正向。",
                        "evidence_refs": ["technical:NVDA:return_20d"],
                        "source_ids": ["market-nvda"],
                    },
                    {
                        "role": "news_event",
                        "status": "supported",
                        "view": "公司事件主體已確認。",
                        "evidence_refs": ["source:news-nvda"],
                        "source_ids": ["news-nvda"],
                    },
                ],
                "bull_case": {
                    "role": "bull",
                    "status": "supported",
                    "view": "趨勢與公司事件同時提供正向支持。",
                    "evidence_refs": ["technical:NVDA:return_20d", "source:news-nvda"],
                    "source_ids": ["market-nvda", "news-nvda"],
                },
                "bear_case": {
                    "role": "bear",
                    "status": "supported",
                    "view": "短期波動仍可能削弱趨勢延續性。",
                    "evidence_refs": ["technical:NVDA:return_20d"],
                    "source_ids": ["market-nvda"],
                },
                "risk_chair": {
                    "ai_stance": "buy",
                    "quant_alignment": "aligned",
                    "conclusion": "證據支持偏多，但需持續確認趨勢。",
                    "unresolved_unknown": "事件影響幅度仍待後續數據確認。",
                    "evidence_refs": ["technical:NVDA:return_20d", "source:news-nvda"],
                    "source_ids": ["market-nvda", "news-nvda"],
                },
            }
        ],
        "catalysts": [],
        "risk_summary": [
            {
                "risk": "利率上升可能壓縮成長股估值。",
                "claim_type": "risk",
                "severity": "high",
                "evidence_refs": ["technical:SPY:return_20d"],
            }
        ],
    }


def _evidence_index() -> dict[str, dict[str, object]]:
    return {
        "macro:VIXCLS:level": {
            "symbol": None,
            "roles": ["macro", "risk_chair"],
            "source_ids": ["market-spy"],
            "observation_only": False,
            "value": 16.0,
            "comparator": "20 threshold",
        },
        "technical:SPY:return_20d": {
            "symbol": "SPY",
            "roles": ["technical", "macro", "risk_chair"],
            "source_ids": ["market-spy"],
            "observation_only": False,
            "value": 2.0,
            "comparator": "zero return",
        },
        "technical:NVDA:return_20d": {
            "symbol": "NVDA",
            "roles": ["technical", "bull", "bear", "risk_chair"],
            "source_ids": ["market-nvda"],
            "observation_only": False,
            "value": 5.0,
            "comparator": "zero return",
        },
        "source:news-nvda": {
            "symbol": "NVDA",
            "roles": ["news_event", "bull", "bear", "risk_chair"],
            "source_ids": ["news-nvda"],
            "observation_only": False,
            "value": "公司事件",
            "comparator": None,
        },
    }


def _live_payload() -> dict[str, object]:
    return {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": -0.2,
                    "source_id": "market-spy",
                }
            },
        },
        "tickers": [
            {
                "symbol": "SPY",
                "stance": "watch",
                "score": 0,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 2.0, "relative_strength_20d": 0.0},
                "source_ids": ["market-spy"],
            },
            {
                "symbol": "NVDA",
                "stance": "buy",
                "score": 50,
                "confidence": 0.8,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 3.0},
                "source_ids": ["market-nvda", "news-nvda"],
            },
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "news-nvda",
                "source_type": "news",
                "symbols": ["NVDA"],
                "subject_status": "confirmed",
                "subject_symbol": "NVDA",
                "observation_only": False,
            },
        ],
    }


def _provider_config() -> ProviderConfig:
    return ProviderConfig(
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
    return _causality_schema(schema)["enum"]


def _causality_schema(schema: dict[str, object]) -> dict[str, object]:
    return schema["properties"]["market_drivers"]["items"]["properties"]["causality"]
