import json

import pytest

from trading_advisor.llm.investment_synthesis import (
    GEMINI_BATCH_SIZE_TARGET,
    GROQ_FOCUS_TICKER_LIMIT,
    INCOMPLETE_BATCH_KEY,
    INVESTMENT_SYNTHESIS_SCHEMA,
    PER_TICKER_MAX_ITEMS,
    _validate_per_ticker_catalysts,
    add_investment_synthesis_to_payload,
    build_evidence_index,
    build_investment_prompt,
    build_investment_schema,
    parse_investment_synthesis,
)
from trading_advisor.llm.providers import ProviderCallError
from trading_advisor.settings import ProviderConfig, ProviderDefinition


def test_investment_synthesis_accepts_chinese_cited_per_ticker_judgment() -> None:
    parsed = parse_investment_synthesis(
        json.dumps(_valid_response(), ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["market_view"]["regime"] == "risk-on"
    assert parsed["per_ticker"][0]["symbol"] == "NVDA"
    assert parsed["per_ticker"][0]["status"] == "supported"
    assert parsed["per_ticker"][0]["qualitative_view"] == "constructive"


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
    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["market_view"]["source_ids"] == ["market-spy"]
    assert parsed["per_ticker"][0]["source_ids"] == ["market-nvda", "news-nvda"]


def test_investment_synthesis_accepts_insufficient_evidence_item() -> None:
    response = _valid_response()
    response["per_ticker"][0] = _insufficient_item("NVDA")

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert parsed["per_ticker"][0]["status"] == "insufficient_evidence"
    assert parsed["per_ticker"][0]["evidence_refs"] == []


def test_repair_backfills_symbols_the_model_never_returned() -> None:
    response = _valid_response()
    # The model only wrote up NVDA even though MSFT is also in scope.

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA", "MSFT"},
        evidence_index=_evidence_index(),
        repair_invalid_analyst_views=True,
    )

    by_symbol = {item["symbol"]: item for item in parsed["per_ticker"]}
    assert set(by_symbol) == {"NVDA", "MSFT"}
    assert by_symbol["MSFT"]["status"] == "insufficient_evidence"
    assert by_symbol["MSFT"]["qualitative_view"] == "neutral"
    assert by_symbol["MSFT"]["evidence_refs"] == []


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

    with pytest.raises(ValueError, match="Chinese"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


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


# --- prompt / schema shape -------------------------------------------------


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
    assert "per_ticker" in prompt
    assert "qualitative_view" in prompt
    assert "insufficient_evidence" in prompt
    assert "['NVDA']" in prompt
    assert "requires macro:VIXCLS:change" in prompt
    assert "Any 2Y/10Y/curve up/down wording requires that series change ref" in prompt
    assert "Relative strength means 20-day return spread" in prompt
    assert "portfolio_view" not in prompt
    assert INVESTMENT_SYNTHESIS_SCHEMA["additionalProperties"] is False
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["source_ids"]["maxItems"] == 3
    assert INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["evidence_refs"]["maxItems"] == 5
    per_ticker_item = INVESTMENT_SYNTHESIS_SCHEMA["$defs"]["per_ticker_item"]
    assert per_ticker_item["properties"]["qualitative_view"]["enum"] == [
        "constructive",
        "neutral",
        "cautious",
    ]
    assert per_ticker_item["properties"]["bull_points"]["maxItems"] == 2
    assert "source_ids" not in per_ticker_item["properties"]
    assert (
        INVESTMENT_SYNTHESIS_SCHEMA["properties"]["market_view"]["properties"]["macro_view"][
            "maxLength"
        ]
        == 120
    )
    assert per_ticker_item["properties"]["thesis"]["maxLength"] == 120


def test_investment_prompt_encourages_two_distinct_angle_bull_and_bear_points() -> None:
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

    assert "give 2 bull_points and 2 bear_points, not 1" in prompt
    assert "distinct angle" in prompt
    assert "never two rewordings of the same fact" in prompt
    assert "Apply the same distinct-angle rule to risk_flags" in prompt


def test_investment_prompt_spells_out_the_traditional_chinese_catalyst_title_rule() -> None:
    """A non-Chinese catalyst title costs the whole per_ticker item, not just the catalyst.

    `_validate_per_ticker_catalysts` raises rather than dropping the entry the
    way `_drop_invalid_catalysts` does for top-level catalysts, so the prompt has
    to name the field and the consequence -- the general 以繁體中文輸出 line did
    not stop gpt-oss-120b copying an English source headline verbatim.
    """
    prompt = build_investment_prompt(_role_supported_payload())

    assert "catalysts[].title" in prompt
    assert "整筆 per_ticker 會被判定為證據不足" in prompt
    # The date format must survive the Chinese-only rule.
    assert "YYYY-MM-DD" in prompt


def test_per_ticker_item_with_an_english_catalyst_title_is_still_discarded() -> None:
    """Pins the behaviour the prompt rule exists to avoid, so it cannot regress silently.

    If this ever starts passing, the validation semantics changed and the prompt
    text plus docs/prompt-contracts.md should be revisited together.
    """
    item = {
        "symbol": "CRWV",
        "status": "supported",
        "qualitative_view": "neutral",
        "thesis": "近期技術面表現強勁，短期前景仍具不確定性。",
        "bull_points": ["技術面二十日回報相對大盤強勢。"],
        "bear_points": ["即將公布財報，可能引發波動。"],
        "risk_flags": [],
        "catalysts": [{"date": "2026-08-11", "title": "CRWV earnings scheduled"}],
        "evidence_refs": ["technical:CRWV:return_20d"],
    }

    with pytest.raises(ValueError, match="Traditional Chinese"):
        _validate_per_ticker_catalysts(item["catalysts"])


def test_prompt_reserves_ticker_evidence_when_macro_crowded() -> None:
    prompt = build_investment_prompt(_role_supported_payload())
    packet = json.loads(prompt.split("\n\n", 1)[1])
    evidence_ids = {item["id"] for item in packet["evidence"]}
    source_ids = {source["id"] for source in packet["sources"]}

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
    assert "mixed" in technical["r"]
    assert news["s"] == "GOOGL"
    assert "news_event" in news["r"]
    assert news.get("obs") is not True


def test_all_ticker_symbols_are_named_in_the_prompt() -> None:
    prompt = build_investment_prompt(_role_supported_payload())

    assert "['GOOGL', 'LLY']" in prompt or "['LLY', 'GOOGL']" in prompt


def test_multisymbol_news_requires_matching_confirmed_subject() -> None:
    payload = _role_supported_payload()
    news = next(source for source in payload["source_catalog"] if source["id"] == "news-googl")
    news["symbols"] = ["GOOGL", "MSFT"]
    news["subject_symbol"] = "MSFT"

    prompt = build_investment_prompt(payload)
    packet = json.loads(prompt.split("\n\n", 1)[1])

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


def test_evidence_index_includes_every_payload_ticker_when_ticker_symbols_is_omitted() -> None:
    # readiness.py revalidates a finished report by calling build_evidence_index(payload)
    # with no ticker_symbols -- it must fall back to every ticker in the payload, not just
    # SPY, or every non-SPY per_ticker technical citation looks unknown at send time even
    # though the same evidence was valid when the model was prompted.
    payload = {
        "market_overview": {},
        "tickers": [
            {
                "symbol": "NBIS",
                "market_metrics": {"return_20d": 4.0},
            }
        ],
        "source_catalog": [
            {
                "id": "market-nbis",
                "source_type": "market",
                "symbols": ["NBIS"],
                "title": "NBIS market data",
            }
        ],
    }

    evidence = build_evidence_index(payload)

    assert "technical:NBIS:return_20d" in evidence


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


def test_investment_schema_restricts_per_ticker_symbol_to_batch_scope() -> None:
    schema = build_investment_schema(
        allow_confirmed=False,
        ticker_symbols=["GOOGL", "JPM"],
        evidence_refs=["technical:GOOGL:return_20d"],
        source_ids=["market-googl", "fundamental-googl"],
    )
    per_ticker_item = schema["$defs"]["per_ticker_item"]

    assert per_ticker_item["properties"]["symbol"]["enum"] == ["GOOGL", "JPM"]
    assert schema["$defs"]["evidence_refs"]["items"]["enum"] == ["technical:GOOGL:return_20d"]
    assert schema["$defs"]["source_id"]["enum"] == [
        "market-googl",
        "fundamental-googl",
    ]
    assert schema["$defs"]["source_ids"]["items"] == {"$ref": "#/$defs/source_id"}


def test_investment_schema_scopes_per_ticker_max_items_to_batch_size() -> None:
    # Gemini's structured-output schema validator rejects a per_ticker array
    # sized for the full watchlist (maxItems=20) with a bare 400
    # INVALID_ARGUMENT even for a small batch; the schema sent for a given
    # batch must only ever claim room for that batch's own tickers, both for
    # correctness and to stay under whatever complexity limit that is.
    schema = build_investment_schema(allow_confirmed=False, ticker_symbols=["GOOGL", "JPM"])

    assert schema["properties"]["per_ticker"]["maxItems"] == 2


def test_investment_schema_scopes_per_ticker_max_items_even_when_relaxed() -> None:
    schema = build_investment_schema(
        allow_confirmed=False,
        ticker_symbols=["GOOGL"],
        relax_model_constraints=True,
    )

    assert schema["properties"]["per_ticker"]["maxItems"] == 1


def test_investment_schema_without_ticker_symbols_keeps_the_full_ceiling() -> None:
    schema = build_investment_schema(allow_confirmed=False)

    assert schema["properties"]["per_ticker"]["maxItems"] == PER_TICKER_MAX_ITEMS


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


def test_relaxed_schema_widens_per_ticker_list_and_source_budgets() -> None:
    schema = build_investment_schema(allow_confirmed=True, relax_model_constraints=True)
    per_ticker_item = schema["$defs"]["per_ticker_item"]

    assert "enum" not in per_ticker_item["properties"]["symbol"]
    assert "enum" not in per_ticker_item["properties"]["status"]
    assert per_ticker_item["properties"]["bull_points"]["maxItems"] == 4
    assert schema["$defs"]["source_ids"]["minItems"] == 0
    assert schema["$defs"]["source_ids"]["maxItems"] == 6
    assert schema["$defs"]["evidence_refs"]["maxItems"] == 8
    for field in ("market_drivers", "catalysts", "risk_summary"):
        assert schema["properties"][field]["maxItems"] == 6


def test_investment_prompt_stays_compact_for_a_single_batch_scope() -> None:
    payload = {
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
    prompt = build_investment_prompt(payload, context=_investment_context(payload, ["S0"]))
    packet = json.loads(prompt.split("\n\n", 1)[1])

    assert len(prompt) < 7_000
    assert len(packet["sources"]) <= 6
    assert all(len(str(source.get("text", ""))) <= 50 for source in packet["sources"])
    assert all(isinstance(item.get("r"), list) for item in packet["evidence"])
    assert all(set(row) <= {"s", "q", "v", "c"} for row in packet["tickers"])
    assert packet["tickers"] == [{"s": "S0", "q": "watch", "v": 0, "c": 0.5}]


def _investment_context(payload: dict[str, object], symbols: list[str]) -> dict[str, object]:
    from trading_advisor.llm.investment_synthesis import _investment_context as investment_context

    return investment_context(payload, ticker_symbols=symbols)


# --- claim eligibility / evidence semantics --------------------------------


def test_fundamental_claim_rejects_market_only_source() -> None:
    response = _valid_response()
    response["per_ticker"][0]["evidence_refs"] = ["technical:NVDA:return_20d"]
    response["per_ticker"][0]["source_ids"] = ["market-nvda"]
    response["per_ticker"][0]["thesis"] = "營收成長維持正向。"

    with pytest.raises(ValueError, match="claim source is not eligible"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
            source_catalog=[
                {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
                {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            ],
        )


def test_per_ticker_claim_accepts_period_valid_same_symbol_fundamental_source() -> None:
    response = _valid_response()
    response["per_ticker"][0]["thesis"] = "營收年增百分之三十，成長動能正向。"
    response["per_ticker"][0]["evidence_refs"] = ["fundamental:NVDA:revenue_yoy_pct"]
    response["per_ticker"][0]["source_ids"] = ["fundamental-nvda"]
    evidence_index = _evidence_index()
    evidence_index["fundamental:NVDA:revenue_yoy_pct"] = {
        "symbol": "NVDA",
        "roles": ["fundamental", "mixed", "risk_chair"],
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
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            {"id": "news-nvda", "source_type": "news", "symbols": ["NVDA"]},
            {"id": "market-nvda", "source_type": "market", "symbols": ["NVDA"]},
            {
                "id": "fundamental-nvda",
                "source_type": "fundamentals",
                "symbols": ["NVDA"],
                "period_valid": True,
            },
        ],
    )

    assert parsed["per_ticker"][0]["source_ids"] == ["fundamental-nvda"]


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


def test_observation_only_evidence_cannot_be_the_sole_support() -> None:
    response = _valid_response()
    response["per_ticker"][0]["evidence_refs"] = ["source:news-nvda"]
    response["per_ticker"][0]["source_ids"] = ["news-nvda"]
    response["per_ticker"][0]["thesis"] = "競爭對手事件可能影響公司。"
    evidence = _evidence_index()
    evidence["source:news-nvda"]["observation_only"] = True

    with pytest.raises(ValueError, match="observation-only evidence cannot support"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=evidence,
        )


def test_relative_strength_language_rejects_ratio_wording() -> None:
    response = _valid_response()
    response["per_ticker"][0]["thesis"] = "相對強弱低於1，短線偏弱。"

    with pytest.raises(ValueError, match="relative strength is a return spread"):
        parse_investment_synthesis(
            json.dumps(response, ensure_ascii=False),
            valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
            valid_symbols={"NVDA"},
            evidence_index=_evidence_index(),
        )


def test_parser_attaches_python_deterministic_facts_for_relative_strength() -> None:
    response = _valid_response()
    response["per_ticker"][0]["symbol"] = "JPM"
    response["per_ticker"][0]["thesis"] = "JPM 20日相對強弱表現值得留意。"
    response["per_ticker"][0]["evidence_refs"] = ["technical:JPM:relative_strength_20d"]
    response["per_ticker"][0]["source_ids"] = ["market-jpm"]
    evidence = _evidence_index()
    evidence["technical:JPM:relative_strength_20d"] = {
        "symbol": "JPM",
        "roles": ["technical", "mixed", "risk_chair"],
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
    )

    assert parsed["per_ticker"][0]["deterministic_facts"] == ["20日相對報酬差 +5.18 個百分點。"]


def test_valuation_language_requires_fundamental_comparator() -> None:
    response = _valid_response()
    response["per_ticker"][0]["thesis"] = "目前估值便宜，具備上行空間。"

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
        "roles": ["news_event", "mixed", "risk_chair"],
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


# --- market-level semantics (unchanged by the per-ticker rewrite) ---------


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


def test_macro_and_risk_chair_reject_risk_on_from_rising_vix() -> None:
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


# --- live synthesis: Groq single-ticker fallback path ----------------------


def test_live_synthesis_request_uses_repairable_provider_schema(monkeypatch) -> None:
    captured: dict[str, object] = {}

    def fake_request(provider, *, prompt, model, json_schema):
        captured["schema"] = json_schema
        return json.dumps(_valid_response(), ensure_ascii=False)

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

    schema = captured["schema"]
    assert "enum" not in _causality_schema(schema)
    market_view = schema["properties"]["market_view"]
    assert "regime" not in market_view["properties"]
    assert "regime" not in market_view["required"]
    per_ticker_item = schema["$defs"]["per_ticker_item"]
    assert "enum" not in per_ticker_item["properties"]["symbol"]
    assert per_ticker_item["properties"]["bull_points"]["maxItems"] == 4
    assert schema["$defs"]["source_ids"]["minItems"] == 0
    assert schema["$defs"]["source_ids"]["maxItems"] == 6
    assert payload["investment_synthesis"]["provider"]["fallback_reason"] is None
    assert payload["investment_synthesis"]["provider"]["name"] == "groq"


def test_live_synthesis_only_requests_evidence_for_the_top_ranked_ticker(monkeypatch) -> None:
    captured_symbols: list[str] = []

    def fake_request(provider, *, prompt, model, json_schema):
        packet = json.loads(prompt.split("\n\n", 1)[1])
        captured_symbols.extend(row["s"] for row in packet["tickers"])
        return json.dumps(_valid_response(), ensure_ascii=False)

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

    assert GROQ_FOCUS_TICKER_LIMIT == 1
    assert captured_symbols == ["NVDA"]
    symbols = {item["symbol"] for item in payload["investment_synthesis"]["per_ticker"]}
    assert symbols == {"SPY", "NVDA"}
    by_symbol = {item["symbol"]: item for item in payload["investment_synthesis"]["per_ticker"]}
    assert by_symbol["SPY"]["status"] == "insufficient_evidence"
    assert by_symbol["NVDA"]["status"] == "supported"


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


def test_live_synthesis_downgrades_growth_language_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["per_ticker"][0]["thesis"] = "成長動能強勁，趨勢延續可期。"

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
    nvda = next(item for item in synthesis["per_ticker"] if item["symbol"] == "NVDA")
    assert nvda["status"] == "insufficient_evidence"
    assert nvda["evidence_refs"] == []
    assert synthesis["repair_count"] == 1


def test_parse_investment_synthesis_repair_count_is_zero_for_a_clean_response() -> None:
    parsed = parse_investment_synthesis(
        json.dumps(_valid_response(), ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
        repair_invalid_analyst_views=True,
    )

    assert parsed["repair_count"] == 0


def test_parse_investment_synthesis_repair_count_omitted_without_repair_flag() -> None:
    parsed = parse_investment_synthesis(
        json.dumps(_valid_response(), ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=_evidence_index(),
    )

    assert "repair_count" not in parsed


def test_parse_investment_synthesis_counts_multiple_independent_repairs() -> None:
    response = _valid_response()
    # An unsupported growth claim downgrades the one per_ticker item.
    response["per_ticker"][0]["thesis"] = "成長動能強勁，趨勢延續可期。"
    # An unconfirmed market driver causality gets silently corrected, not dropped,
    # so it must not count as a repair on its own -- but an invalid catalyst is
    # dropped outright and should count.
    response["catalysts"] = [
        {
            "date": "2026-07-01",
            "claim_type": "event",
            "title": "缺乏未來事件證據的催化劑。",
            "symbols": ["NVDA"],
            "evidence_refs": ["source:news-nvda"],
            "source_ids": ["news-nvda"],
        }
    ]
    evidence = _evidence_index()
    evidence["source:news-nvda"]["future_event"] = False

    parsed = parse_investment_synthesis(
        json.dumps(response, ensure_ascii=False),
        valid_source_ids={"market-spy", "market-nvda", "news-nvda"},
        valid_symbols={"NVDA"},
        evidence_index=evidence,
        repair_invalid_analyst_views=True,
    )

    assert parsed["catalysts"] == []
    assert parsed["per_ticker"][0]["status"] == "insufficient_evidence"
    assert parsed["repair_count"] == 2


def test_live_synthesis_downgrades_cross_symbol_evidence_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    # Cites only SPY/macro evidence for a claim attributed to NVDA.
    response["per_ticker"][0]["evidence_refs"] = ["technical:SPY:return_20d"]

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
    nvda = next(item for item in synthesis["per_ticker"] if item["symbol"] == "NVDA")
    assert nvda["status"] == "insufficient_evidence"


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
    assert synthesis["market_drivers"][0]["causality"] == "likely"


def test_live_synthesis_drops_bad_catalyst_claim_type_without_fallback(monkeypatch) -> None:
    response = _valid_response()
    response["catalysts"] = [
        {
            "date": "2026-07-01",
            "claim_type": "news_event",
            "title": "分類錯誤的事件。",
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
    assert payload["synthesis"]["requests_used"] == 2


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


def test_live_synthesis_drops_invalid_per_ticker_symbol_and_backfills(monkeypatch) -> None:
    response = _valid_response()
    response["per_ticker"][0]["symbol"] = "TSLA"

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
    symbols = {item["symbol"]: item["status"] for item in synthesis["per_ticker"]}
    assert symbols == {"SPY": "insufficient_evidence", "NVDA": "insufficient_evidence"}


def test_disabled_live_llm_produces_provider_only_fallback() -> None:
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_provider_config(),
        use_live_llm=False,
        provider_name="groq",
        model="openai/gpt-oss-120b",
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["live_api_enabled"] is False
    assert synthesis["provider"]["fallback_reason"] == "live LLM not requested"


# --- live synthesis: Gemini multi-batch full-watchlist path -----------------


def test_gemini_batches_full_watchlist_and_merges_per_ticker_results(monkeypatch) -> None:
    calls: list[str] = []

    def fake_request(provider, *, prompt, model, json_schema):
        packet = json.loads(prompt.split("\n\n", 1)[1])
        symbol = packet["tickers"][0]["s"]
        calls.append(symbol)
        return json.dumps(_gemini_batch_response(symbol), ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    sleeps: list[float] = []
    payload = _multi_ticker_payload(["AAPL", "MSFT", "NVDA"])

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_gemini_provider_config(tokens_per_minute_budget=1),
        use_live_llm=True,
        provider_name="gemini",
        model="gemini-2.5-flash",
        sleep=sleeps.append,
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert synthesis["provider"]["name"] == "gemini"
    assert [item["symbol"] for item in synthesis["per_ticker"]] == ["AAPL", "MSFT", "NVDA"]
    assert calls == ["AAPL", "MSFT", "NVDA"]
    assert len(sleeps) == 2


def test_gemini_batches_cap_at_the_empirical_schema_limit_not_the_token_budget(
    monkeypatch,
) -> None:
    # A generous token budget alone would let plan_batches group all 5 symbols
    # into one request (its own default batch_size_target is 8); this must
    # still split into batches no larger than GEMINI_BATCH_SIZE_TARGET, since
    # that cap exists for a schema-complexity reason token accounting can't see.
    symbols = ["AAPL", "MSFT", "NVDA", "GOOGL", "AMZN"]
    batch_sizes: list[int] = []

    def fake_request(provider, *, prompt, model, json_schema):
        batch_sizes.append(json_schema["properties"]["per_ticker"]["maxItems"])
        packet = json.loads(prompt.split("\n\n", 1)[1])
        symbol = packet["tickers"][0]["s"]
        return json.dumps(_gemini_batch_response(symbol), ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _multi_ticker_payload(symbols)

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_gemini_provider_config(tokens_per_minute_budget=10_000_000),
        use_live_llm=True,
        provider_name="gemini",
        model="gemini-3.5-flash",
        sleep=lambda _seconds: None,
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["fallback_reason"] is None
    assert len(synthesis["per_ticker"]) == len(symbols)
    assert batch_sizes, "expected at least one batched request"
    # Compare against the constant rather than a literal: the ceiling has moved
    # once already (2 -> 1 on 2026-08-10) and a hardcoded bound would keep
    # passing after someone raised the target back above what Gemini accepts.
    assert all(size <= GEMINI_BATCH_SIZE_TARGET for size in batch_sizes)
    assert len(batch_sizes) > 1, "5 symbols must span more than one batch at any supported target"


def test_gemini_batch_failure_falls_back_without_partial_synthesis(monkeypatch) -> None:
    def fake_request(provider, *, prompt, model, json_schema):
        raise ProviderCallError("rate limited")

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _multi_ticker_payload(["AAPL", "MSFT"])

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_gemini_provider_config(tokens_per_minute_budget=1),
        use_live_llm=True,
        provider_name="gemini",
        model="gemini-2.5-flash",
        sleep=lambda _seconds: None,
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["live_api_enabled"] is False
    assert "rate limited" in synthesis["provider"]["fallback_reason"]


def test_batch_failure_after_the_first_batch_warns_about_the_lost_coverage(monkeypatch) -> None:
    """A mid-run batch failure degrades coverage; it must not do so silently.

    Once batch 0 has produced market sections the run returns "success" with
    fallback_reason None, so nothing in the provider block records that the rest
    of the watchlist never reached the model -- observed live on 2026-08-10,
    where Gemini's 20-requests-per-day cap cut a 16-symbol run off after three
    batches and 13 symbols quietly became placeholder rows.
    """
    symbols = ["AAPL", "MSFT", "NVDA"]
    seen: list[str] = []

    def fake_request(provider, *, prompt, model, json_schema):
        packet = json.loads(prompt.split("\n\n", 1)[1])
        symbol = packet["tickers"][0]["s"]
        seen.append(symbol)
        if len(seen) > 1:
            raise ProviderCallError("429 quota exceeded")
        return json.dumps(_gemini_batch_response(symbol), ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _multi_ticker_payload(symbols)

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_gemini_provider_config(tokens_per_minute_budget=10_000_000),
        use_live_llm=True,
        provider_name="gemini",
        model="gemini-3.5-flash",
        sleep=lambda _seconds: None,
    )

    synthesis = payload["investment_synthesis"]
    assert len(synthesis["per_ticker"]) == len(symbols)
    warning = next(w for w in payload["warnings"] if "質化分析批次中途失敗" in w)
    assert "429 quota exceeded" in warning
    for symbol in symbols[1:]:
        assert symbol in warning
    # The handoff key is internal plumbing and must never reach the payload.
    assert INCOMPLETE_BATCH_KEY not in synthesis


def test_gemini_failure_automatically_falls_back_to_groq_when_configured(monkeypatch) -> None:
    calls: list[str] = []

    def fake_request(provider, *, prompt, model, json_schema):
        if provider.name == "gemini":
            calls.append("gemini")
            raise ProviderCallError("model retired: 404")
        calls.append("groq")
        return json.dumps(_valid_response(), ensure_ascii=False)

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    provider_config = ProviderConfig(
        live_api_enabled=True,
        default_llm_provider="gemini",
        providers={
            "gemini": ProviderDefinition(
                name="gemini",
                api_key_env="GEMINI_API_KEY",
                max_requests_per_run=1,
                requests_per_minute=10,
                tokens_per_minute_budget=100000,
            ),
            "groq": ProviderDefinition(
                name="groq",
                api_key_env="GROQ_API_KEY",
                max_requests_per_run=1,
            ),
        },
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=provider_config,
        use_live_llm=True,
        provider_name=None,
        model="gemini-3.5-flash",
        sleep=lambda _seconds: None,
    )

    synthesis = payload["investment_synthesis"]
    assert calls == ["gemini", "groq"]
    assert synthesis["provider"]["name"] == "groq"
    assert synthesis["provider"]["model"] == "openai/gpt-oss-120b"
    assert synthesis["provider"]["live_api_enabled"] is True
    assert synthesis["provider"]["fallback_reason"] is None
    # A silent Groq recovery must still leave a trace: the final provider
    # block looks clean (fallback_reason=None), so without this the fact
    # that Gemini failed first would never surface anywhere.
    assert any("Gemini request failed" in warning for warning in payload["warnings"])
    assert any("model retired: 404" in warning for warning in payload["warnings"])


def test_no_groq_configured_still_falls_back_to_local_after_gemini_fails(monkeypatch) -> None:
    def fake_request(provider, *, prompt, model, json_schema):
        raise ProviderCallError("model retired: 404")

    monkeypatch.setattr(
        "trading_advisor.llm.investment_synthesis.request_synthesis_text",
        fake_request,
    )
    payload = _live_payload()

    add_investment_synthesis_to_payload(
        payload,
        provider_config=_gemini_provider_config(tokens_per_minute_budget=100000),
        use_live_llm=True,
        provider_name="gemini",
        model="gemini-3.5-flash",
        sleep=lambda _seconds: None,
    )

    synthesis = payload["investment_synthesis"]
    assert synthesis["provider"]["live_api_enabled"] is False
    assert "model retired" in synthesis["provider"]["fallback_reason"]


# --- fixtures ---------------------------------------------------------------


def _insufficient_item(symbol: str) -> dict[str, object]:
    return {
        "symbol": symbol,
        "status": "insufficient_evidence",
        "qualitative_view": "neutral",
        "thesis": "同標的證據不足，暫不形成質化判斷。",
        "bull_points": [],
        "bear_points": [],
        "catalysts": [],
        "risk_flags": [],
        "evidence_refs": [],
        "source_ids": [],
    }


def _per_ticker_item(symbol: str) -> dict[str, object]:
    return {
        "symbol": symbol,
        "status": "supported",
        "qualitative_view": "constructive",
        "thesis": f"{symbol} 二十日趨勢偏強，動能仍具支撐。",
        "bull_points": [],
        "bear_points": [],
        "catalysts": [],
        "risk_flags": [],
        "evidence_refs": [f"technical:{symbol}:return_20d"],
        "source_ids": [f"market-{symbol.lower()}"],
    }


def _gemini_batch_response(symbol: str) -> dict[str, object]:
    # market-spy is always selected regardless of ticker_symbols scope (it
    # backs the fixed "SPY technical source" and VIX macro lookups), so
    # every batch's market_view can safely cite it without needing SPY in
    # this batch's own ticker_symbols.
    return {
        "market_view": {
            "regime": "risk-on",
            "macro_view": "整體總經環境持平，暫無明顯變化。",
            "technical_view": "技術證據不足，暫不形成方向判斷。",
            "risk_chair_view": "風險官方維持中性立場，暫無需特別留意的訊號。",
            "evidence_refs": ["macro:VIXCLS:level"],
            "source_ids": ["market-spy"],
        },
        "market_drivers": [],
        "watchlist_view": {
            "claim_type": "risk",
            "summary": "觀察清單風險集中於科技與成長因子。",
            "risk_level": "medium",
            "evidence_refs": ["macro:VIXCLS:level"],
            "source_ids": ["market-spy"],
        },
        "per_ticker": [_per_ticker_item(symbol)],
        "catalysts": [],
        "risk_summary": [],
    }


def _multi_ticker_payload(symbols: list[str]) -> dict[str, object]:
    return {
        "report_type": "daily",
        "report_date": "2026-07-02",
        "market_overview": {
            "regime": "risk-on",
            "macro": {"VIXCLS": {"value": 16.0, "change": -0.2, "source_id": "market-spy"}},
        },
        "tickers": [
            {
                "symbol": symbol,
                "stance": "watch",
                "score": 10,
                "confidence": 0.6,
                "market_metrics": {"return_20d": 5.0, "relative_strength_20d": 1.0},
                "source_ids": [f"market-{symbol.lower()}"],
            }
            for symbol in symbols
        ],
        "source_catalog": [
            {"id": "market-spy", "source_type": "market", "symbols": ["SPY"]},
            *[
                {"id": f"market-{symbol.lower()}", "source_type": "market", "symbols": [symbol]}
                for symbol in symbols
            ],
        ],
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
        "per_ticker": [
            {
                "symbol": "NVDA",
                "status": "supported",
                "qualitative_view": "constructive",
                "thesis": "二十日相對強弱維持正向，公司事件主體已確認。",
                "bull_points": ["趨勢與公司事件同時提供正向支持。"],
                "bear_points": ["短期波動仍可能削弱趨勢延續性。"],
                "catalysts": [],
                "risk_flags": [],
                "evidence_refs": ["technical:NVDA:return_20d", "source:news-nvda"],
                "source_ids": ["market-nvda", "news-nvda"],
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
            "roles": ["technical", "mixed", "risk_chair"],
            "source_ids": ["market-nvda"],
            "observation_only": False,
            "value": 5.0,
            "comparator": "zero return",
        },
        "source:news-nvda": {
            "symbol": "NVDA",
            "roles": ["news_event", "mixed", "risk_chair"],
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


def _gemini_provider_config(*, tokens_per_minute_budget: int) -> ProviderConfig:
    return ProviderConfig(
        live_api_enabled=True,
        default_llm_provider="gemini",
        providers={
            "gemini": ProviderDefinition(
                name="gemini",
                api_key_env="GEMINI_API_KEY",
                max_requests_per_run=1,
                requests_per_minute=10,
                tokens_per_minute_budget=tokens_per_minute_budget,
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
