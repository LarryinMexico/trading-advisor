from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

from trading_advisor.llm.guardrails import assert_no_prohibited_content
from trading_advisor.llm.providers import ProviderCallError, request_synthesis_text, select_provider
from trading_advisor.settings import ProviderConfig

STANCE_ENUM = ["buy", "hold", "sell", "watch"]
SOURCE_IDS = {
    "type": "array",
    "items": {"type": "string", "maxLength": 160},
    "minItems": 1,
    "maxItems": 2,
}
NARRATIVE = {"type": "string", "maxLength": 240}
SHORT_TEXT = {"type": "string", "maxLength": 120}
FOCUS_CLAIM_TYPES = ["technical", "fundamental", "news_event", "mixed"]
EVENT_CLAIM_TERMS = {
    "approval",
    "contract",
    "fda",
    "management change",
    "pipeline",
    "product launch",
    "合約",
    "新藥",
    "核准",
    "產品發布",
    "研發管線",
    "管理層異動",
}

INVESTMENT_SYNTHESIS_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "market_view": {
            "type": "object",
            "properties": {
                "regime": {"type": "string", "enum": ["risk-on", "neutral", "risk-off"]},
                "claim_type": {"type": "string", "enum": ["market"]},
                "summary": NARRATIVE,
                "source_ids": SOURCE_IDS,
            },
            "required": ["regime", "claim_type", "summary", "source_ids"],
            "additionalProperties": False,
        },
        "market_drivers": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "claim": NARRATIVE,
                    "claim_type": {
                        "type": "string",
                        "enum": ["market", "macro", "policy", "news_event"],
                    },
                    "causality": {
                        "type": "string",
                        "enum": ["confirmed", "likely", "unknown"],
                    },
                    "source_ids": SOURCE_IDS,
                },
                "required": ["claim", "claim_type", "causality", "source_ids"],
                "additionalProperties": False,
            },
        },
        "watchlist_view": {
            "type": "object",
            "properties": {
                "summary": NARRATIVE,
                "claim_type": {"type": "string", "enum": ["risk"]},
                "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
                "source_ids": SOURCE_IDS,
            },
            "required": ["summary", "claim_type", "risk_level", "source_ids"],
            "additionalProperties": False,
        },
        "focus_tickers": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "maxLength": 12},
                    "claim_type": {"type": "string", "enum": FOCUS_CLAIM_TYPES},
                    "ai_stance": {"type": "string", "enum": STANCE_ENUM},
                    "thesis": NARRATIVE,
                    "risk": SHORT_TEXT,
                    "source_ids": SOURCE_IDS,
                },
                "required": [
                    "symbol",
                    "claim_type",
                    "ai_stance",
                    "thesis",
                    "risk",
                    "source_ids",
                ],
                "additionalProperties": False,
            },
        },
        "quant_ai_disagreements": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "maxLength": 12},
                    "claim_type": {"type": "string", "enum": FOCUS_CLAIM_TYPES},
                    "quant_stance": {"type": "string", "enum": STANCE_ENUM},
                    "ai_stance": {"type": "string", "enum": STANCE_ENUM},
                    "reason": SHORT_TEXT,
                    "source_ids": SOURCE_IDS,
                },
                "required": [
                    "symbol",
                    "claim_type",
                    "quant_stance",
                    "ai_stance",
                    "reason",
                    "source_ids",
                ],
                "additionalProperties": False,
            },
        },
        "catalysts": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "maxLength": 32},
                    "claim_type": {"type": "string", "enum": ["event"]},
                    "title": SHORT_TEXT,
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 12},
                        "maxItems": 10,
                    },
                    "source_ids": SOURCE_IDS,
                },
                "required": ["date", "claim_type", "title", "symbols", "source_ids"],
                "additionalProperties": False,
            },
        },
        "risk_summary": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "risk": NARRATIVE,
                    "claim_type": {"type": "string", "enum": ["risk"]},
                    "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    "source_ids": SOURCE_IDS,
                },
                "required": ["risk", "claim_type", "severity", "source_ids"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "market_view",
        "market_drivers",
        "watchlist_view",
        "focus_tickers",
        "quant_ai_disagreements",
        "catalysts",
        "risk_summary",
    ],
    "additionalProperties": False,
}


def build_investment_schema(
    *,
    allow_confirmed: bool,
    focus_symbols: list[str] | None = None,
    focus_claim_types: list[str] | None = None,
) -> dict[str, object]:
    schema = deepcopy(INVESTMENT_SYNTHESIS_SCHEMA)
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        raise RuntimeError("investment synthesis schema properties are invalid")
    market_drivers = properties.get("market_drivers")
    if not isinstance(market_drivers, dict):
        raise RuntimeError("investment synthesis market_drivers schema is invalid")
    items = market_drivers.get("items")
    if not isinstance(items, dict):
        raise RuntimeError("investment synthesis market_drivers items schema is invalid")
    item_properties = items.get("properties")
    if not isinstance(item_properties, dict):
        raise RuntimeError("investment synthesis market_drivers properties are invalid")
    causality = item_properties.get("causality")
    if not isinstance(causality, dict):
        raise RuntimeError("investment synthesis causality schema is invalid")
    causality["enum"] = (
        ["confirmed", "likely", "unknown"] if allow_confirmed else ["likely", "unknown"]
    )
    if focus_symbols:
        _restrict_focus_schema(properties, symbols=focus_symbols, claim_types=focus_claim_types)
    return schema


def _restrict_focus_schema(
    properties: dict[str, object],
    *,
    symbols: list[str],
    claim_types: list[str] | None,
) -> None:
    for section in ("focus_tickers", "quant_ai_disagreements"):
        array_schema = properties.get(section)
        items = array_schema.get("items") if isinstance(array_schema, dict) else None
        item_properties = items.get("properties") if isinstance(items, dict) else None
        if not isinstance(item_properties, dict):
            raise RuntimeError(f"investment synthesis {section} schema is invalid")
        symbol_schema = item_properties.get("symbol")
        claim_schema = item_properties.get("claim_type")
        if not isinstance(symbol_schema, dict) or not isinstance(claim_schema, dict):
            raise RuntimeError(f"investment synthesis {section} properties are invalid")
        symbol_schema["enum"] = symbols
        if claim_types:
            claim_schema["enum"] = claim_types


def build_investment_prompt(payload: dict[str, object]) -> str:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    focus_symbols = _prompt_focus_symbols(payload)
    detailed_symbols = set(focus_symbols)
    source_catalog = _select_prompt_sources(payload, tickers=tickers)
    focus_claim_types = _prompt_focus_claim_types(source_catalog, focus_symbols=focus_symbols)
    allow_confirmed = any(source.get("causal") is True for source in source_catalog)
    visible_source_ids = {str(source["id"]) for source in source_catalog}
    packet = {
        "report_type": payload.get("report_type"),
        "report_date": payload.get("report_date"),
        "market": _compact_market_overview(payload.get("market_overview")),
        "tickers": [
            _compact_ticker(
                row,
                visible_source_ids,
                detailed=str(row.get("symbol")) in detailed_symbols,
            )
            for row in tickers
        ],
        "sources": source_catalog,
    }
    causality_rule = (
        "confirmed 只能引用至少一筆 causal=true 的來源；否則使用 likely 或 unknown。"
        if allow_confirmed
        else "目前 packet 沒有 causal=true 來源，market_drivers 不得使用 confirmed，"
        "只能使用 likely 或 unknown。"
    )
    return (
        "你是美國股票與跨資產策略師、基本面研究員及投資組合風險官。"
        "使用成長平衡型風險偏好，以繁體中文輸出。"
        "只能使用提供的數據與 source_ids，不得創造數字、新聞或因果。"
        "市場原因必須標示因果可信度；同日事件不等於因果。"
        f"{causality_rule}"
        "每項敘述必須設定 claim_type；先分別檢查 technical、fundamental、news、"
        "bull case、bear case 與 risk，再輸出精簡結論。"
        "量化 stance 是不可改寫的基準，你的 ai_stance 是獨立第二觀點。"
        "不得提供下單、部位大小、資產配置、券商或自動交易指令。"
        "ticker 欄位 s/q/v/c/m/f/src 分別是 symbol、quant stance、score、"
        "signal quality、market metrics、fundamentals、source IDs。"
        "packet 內 r1/r5/r20/rs20/rv20 與所有 margin/yield 數值單位為百分比。"
        "market_view、market_drivers、watchlist_view、focus_tickers、"
        "quant_ai_disagreements、catalysts、risk_summary 七個頂層欄位都不得省略；"
        "陣列欄位沒有內容也必須輸出 []。"
        "market summary 與 watchlist summary 各限 120 個中文字；"
        "完整輸出七個頂層欄位優先；證據不足或篇幅不足時，陣列輸出 []，不得省略欄位。"
        "market_drivers、disagreement、event、risk 各最多 2 項，focus 最多 3 項；"
        f"focus_tickers 與 quant_ai_disagreements 只能使用 {focus_symbols}，"
        f"claim_type 只能使用 {focus_claim_types}，並引用該 symbol 的 src。"
        "每個 driver、thesis、event、risk 與 disagreement 各限 40 個中文字。"
        "所有判斷都必須附有效 source_ids。\n\n"
        + json.dumps(packet, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )


def add_investment_synthesis_to_payload(
    payload: dict[str, object],
    *,
    provider_config: ProviderConfig,
    use_live_llm: bool,
    provider_name: str | None,
    model: str | None,
) -> None:
    selected = select_provider(provider_config, provider_name)
    if not use_live_llm or not selected.can_call_live_api:
        reason = "live LLM not requested" if not use_live_llm else "live LLM provider disabled"
        fallback = _provider_only_synthesis(reason)
        payload["investment_synthesis"] = fallback
        payload["synthesis"] = fallback
        return
    source_catalog = [
        source for source in payload.get("source_catalog", []) if isinstance(source, dict)
    ]
    valid_source_ids = {
        str(source["id"]) for source in source_catalog if isinstance(source.get("id"), str)
    }
    valid_symbols = {
        str(row["symbol"]).upper()
        for row in payload.get("tickers", [])
        if isinstance(row, dict) and isinstance(row.get("symbol"), str)
    }
    prompt_sources = _select_prompt_sources(
        payload,
        tickers=[row for row in payload.get("tickers", []) if isinstance(row, dict)],
    )
    confirmed_source_ids = {
        str(source["id"])
        for source in prompt_sources
        if source.get("causal") is True and isinstance(source.get("id"), str)
    }
    focus_symbols = _prompt_focus_symbols(payload)
    focus_claim_types = _prompt_focus_claim_types(prompt_sources, focus_symbols=focus_symbols)
    try:
        response = request_synthesis_text(
            selected,
            prompt=build_investment_prompt(payload),
            model=model,
            json_schema=build_investment_schema(
                allow_confirmed=bool(confirmed_source_ids),
                focus_symbols=focus_symbols,
                focus_claim_types=focus_claim_types,
            ),
        )
        synthesis = parse_investment_synthesis(
            response,
            valid_source_ids=valid_source_ids,
            valid_symbols=valid_symbols,
            confirmed_source_ids=confirmed_source_ids,
            source_catalog=source_catalog,
        )
    except (ProviderCallError, ValueError) as exc:
        fallback = _provider_only_synthesis(str(exc))
        payload["investment_synthesis"] = fallback
        payload["synthesis"] = fallback
        return
    synthesis["provider"] = {
        "name": selected.name,
        "model": model or "configured-provider-default",
        "live_api_enabled": True,
        "fallback_reason": None,
    }
    payload["investment_synthesis"] = synthesis
    payload["synthesis"] = synthesis


def parse_investment_synthesis(
    text: str,
    *,
    valid_source_ids: set[str],
    valid_symbols: set[str],
    confirmed_source_ids: set[str] | None = None,
    source_catalog: list[dict[str, object]] | None = None,
) -> dict[str, Any]:
    payload = json.loads(_strip_fence(text))
    if not isinstance(payload, dict):
        raise ValueError("investment synthesis must be a JSON object")
    required = set(INVESTMENT_SYNTHESIS_SCHEMA["required"])
    if set(payload) != required:
        raise ValueError("investment synthesis fields do not match the required schema")
    assert_no_prohibited_content(json.dumps(payload, ensure_ascii=False))
    _validate_narrative(payload["market_view"], fields=("summary",))
    _validate_items(payload["market_drivers"], narrative_fields=("claim",), max_items=2)
    _validate_narrative(payload["watchlist_view"], fields=("summary",))
    _validate_items(
        payload["focus_tickers"],
        narrative_fields=("thesis", "risk"),
        valid_symbols=valid_symbols,
        max_items=3,
    )
    _validate_items(
        payload["quant_ai_disagreements"],
        narrative_fields=("reason",),
        valid_symbols=valid_symbols,
        max_items=2,
    )
    _validate_items(payload["catalysts"], narrative_fields=("title",), max_items=2)
    _validate_items(payload["risk_summary"], narrative_fields=("risk",), max_items=2)
    _validate_source_ids(payload, valid_source_ids=valid_source_ids)
    _validate_confirmed_causality(
        payload["market_drivers"],
        confirmed_source_ids=confirmed_source_ids or set(),
    )
    validate_investment_claims(payload, source_catalog=source_catalog)
    return deepcopy(payload)


def validate_investment_claims(
    payload: dict[str, Any],
    *,
    source_catalog: list[dict[str, object]] | None,
) -> None:
    if source_catalog is None:
        return
    sources = {
        str(source.get("id")): source
        for source in source_catalog
        if isinstance(source.get("id"), str)
    }
    _validate_claim_entry(payload["market_view"], sources=sources, allowed={"market"})
    for item in payload["market_drivers"]:
        _validate_claim_entry(
            item,
            sources=sources,
            allowed={"market", "macro", "policy", "news_event"},
        )
    _validate_claim_entry(payload["watchlist_view"], sources=sources, allowed={"risk"})
    for item in payload["focus_tickers"]:
        _validate_claim_entry(
            item,
            sources=sources,
            allowed=set(FOCUS_CLAIM_TYPES),
            symbols={str(item.get("symbol", "")).upper()},
        )
    for item in payload["quant_ai_disagreements"]:
        _validate_claim_entry(
            item,
            sources=sources,
            allowed=set(FOCUS_CLAIM_TYPES),
            symbols={str(item.get("symbol", "")).upper()},
        )
    for item in payload["catalysts"]:
        raw_symbols = item.get("symbols")
        symbols = (
            {str(symbol).upper() for symbol in raw_symbols}
            if isinstance(raw_symbols, list)
            else None
        )
        _validate_claim_entry(item, sources=sources, allowed={"event"}, symbols=symbols)
    for item in payload["risk_summary"]:
        _validate_claim_entry(item, sources=sources, allowed={"risk"})


def _validate_claim_entry(
    item: dict[str, object],
    *,
    sources: dict[str, dict[str, object]],
    allowed: set[str],
    symbols: set[str] | None = None,
) -> None:
    claim_type = str(item.get("claim_type", ""))
    if claim_type not in allowed:
        raise ValueError("investment synthesis claim_type is invalid")
    source_ids = item.get("source_ids")
    assert isinstance(source_ids, list)
    cited = [sources[str(source_id)] for source_id in source_ids if str(source_id) in sources]
    eligible_types = {
        "market": {"market", "macro", "news", "research"},
        "macro": {"macro"},
        "policy": {"macro", "news", "event"},
        "technical": {"market"},
        "fundamental": {"fundamentals"},
        "news_event": {"news", "event", "filing"},
        "event": {"news", "event", "filing"},
        "mixed": {"market", "fundamentals", "news", "event", "filing", "research"},
        "risk": {"market", "macro", "news", "event", "research"},
    }[claim_type]
    if not cited or any(str(source.get("source_type")) not in eligible_types for source in cited):
        raise ValueError("claim source is not eligible for claim_type")
    if any(
        source.get("source_type") == "fundamentals" and source.get("period_valid") is not True
        for source in cited
    ):
        raise ValueError("claim source has an invalid fundamental period")
    if claim_type == "fundamental" and _contains_event_claim(item):
        raise ValueError("event claim requires event evidence")
    if symbols and claim_type in {"technical", "fundamental", "news_event", "event", "mixed"}:
        source_symbols = [
            {str(value).upper() for value in source.get("symbols", [])} for source in cited
        ]
        matching_symbol = any(symbols.intersection(values) for values in source_symbols)
        if not matching_symbol:
            raise ValueError("claim source does not match ticker symbol")
        company_specific = {"fundamentals", "filing", "news", "event"}
        if any(
            str(source.get("source_type")) in company_specific
            and values
            and not symbols.intersection(values)
            for source, values in zip(cited, source_symbols, strict=True)
        ):
            raise ValueError("claim source crosses ticker boundary")


def _contains_event_claim(item: dict[str, object]) -> bool:
    narrative = " ".join(
        str(item.get(field, ""))
        for field in ("claim", "summary", "thesis", "catalyst", "reason", "title")
    ).lower()
    return any(term in narrative for term in EVENT_CLAIM_TERMS)


def _validate_items(
    value: object,
    *,
    narrative_fields: tuple[str, ...],
    valid_symbols: set[str] | None = None,
    max_items: int,
) -> None:
    if not isinstance(value, list):
        raise ValueError("investment synthesis list field is invalid")
    if len(value) > max_items:
        raise ValueError("investment synthesis list exceeds length limit")
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("investment synthesis list item must be an object")
        _validate_narrative(item, fields=narrative_fields)
        if valid_symbols is not None:
            symbol = str(item.get("symbol", "")).upper()
            if symbol not in valid_symbols:
                raise ValueError(f"unknown ticker symbol: {symbol}")


def _validate_narrative(value: object, *, fields: tuple[str, ...]) -> None:
    if not isinstance(value, dict):
        raise ValueError("investment synthesis object field is invalid")
    for field in fields:
        text = value.get(field)
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"investment synthesis field {field} must be text")
        if len(text) > 600:
            raise ValueError(f"investment synthesis field {field} exceeds length limit")
        if not re.search(r"[\u3400-\u9fff]", text):
            raise ValueError(f"investment synthesis field {field} must use Traditional Chinese")


def _validate_source_ids(value: object, *, valid_source_ids: set[str]) -> None:
    if isinstance(value, dict):
        if "source_ids" in value:
            source_ids = value["source_ids"]
            if not isinstance(source_ids, list) or not source_ids:
                raise ValueError("every investment judgment requires source_ids")
            for source_id in source_ids:
                if source_id not in valid_source_ids:
                    raise ValueError(f"unknown source id: {source_id}")
        for child in value.values():
            _validate_source_ids(child, valid_source_ids=valid_source_ids)
    elif isinstance(value, list):
        for child in value:
            _validate_source_ids(child, valid_source_ids=valid_source_ids)


def _validate_confirmed_causality(
    drivers: object,
    *,
    confirmed_source_ids: set[str],
) -> None:
    if not isinstance(drivers, list):
        return
    for driver in drivers:
        if not isinstance(driver, dict) or driver.get("causality") != "confirmed":
            continue
        source_ids = driver.get("source_ids")
        if not isinstance(source_ids, list) or not set(source_ids).intersection(
            confirmed_source_ids
        ):
            raise ValueError("confirmed causality requires an explicit causal source")


def _strip_fence(text: str) -> str:
    stripped = text.strip()
    if not stripped.startswith("```"):
        return stripped
    lines = stripped.splitlines()[1:]
    if lines and lines[-1].startswith("```"):
        lines.pop()
    return "\n".join(lines).strip()


def _compact_metrics(value: object) -> dict[str, object]:
    metrics = value if isinstance(value, dict) else {}
    aliases = {
        "p": "close",
        "r1": "return_1d",
        "r5": "return_5d",
        "r20": "return_20d",
        "s20": "sma20",
        "s50": "sma50",
        "rs20": "relative_strength_20d",
        "date": "latest_date",
    }
    return {short: metrics[long] for short, long in aliases.items() if long in metrics}


def _compact_fundamentals(value: object) -> dict[str, object]:
    metrics = value if isinstance(value, dict) else {}
    aliases = {
        "rev_yoy": "revenue_yoy_pct",
        "eps_yoy": "eps_yoy_pct",
        "net_cash": "net_cash",
        "pe": "price_to_earnings",
        "fcf_yield": "free_cash_flow_yield_pct",
    }
    return {short: metrics[long] for short, long in aliases.items() if long in metrics}


def _compact_ticker(
    row: dict[str, object],
    visible_source_ids: set[str],
    *,
    detailed: bool,
) -> dict[str, object]:
    raw_source_ids = row.get("source_ids")
    source_ids = raw_source_ids if isinstance(raw_source_ids, list) else []
    visible = [
        source_id
        for source_id in source_ids
        if isinstance(source_id, str) and source_id in visible_source_ids
    ][:1]
    metrics = _compact_metrics(row.get("market_metrics"))
    result: dict[str, object] = {
        "s": row.get("symbol"),
        "q": row.get("quant_stance", row.get("stance")),
        "v": row.get("score"),
        "c": row.get("confidence"),
        "m": {
            key: metrics[key]
            for key in (("p", "r1", "r20", "rs20") if detailed else ("r1", "r20"))
            if key in metrics
        },
    }
    if detailed:
        fundamentals = _compact_fundamentals(row.get("fundamentals"))
        if fundamentals:
            result["f"] = fundamentals
        result["src"] = visible
    return result


def _compact_market_overview(value: object) -> dict[str, object]:
    market = value if isinstance(value, dict) else {}
    benchmarks = market.get("benchmarks") if isinstance(market.get("benchmarks"), dict) else {}
    sectors = market.get("sectors") if isinstance(market.get("sectors"), dict) else {}
    macro = market.get("macro") if isinstance(market.get("macro"), dict) else {}
    return {
        "regime": market.get("regime"),
        "score": market.get("score"),
        "agreement": market.get("agreement"),
        "signals": market.get("signals", {}),
        "benchmarks": {
            symbol: {key: compact[key] for key in ("p", "r1", "r20") if key in compact}
            for symbol, metrics in benchmarks.items()
            if symbol in {"SPY", "QQQ", "IWM", "TLT"}
            for compact in (_compact_metrics(metrics),)
        },
        "sectors": {
            symbol: {
                short: metrics[long]
                for short, long in (("r20", "return_20d"),)
                if isinstance(metrics, dict) and long in metrics
            }
            for symbol, metrics in sectors.items()
        },
        "macro": {
            series: {
                short: values[long]
                for short, long in (
                    ("v", "value"),
                    ("d", "change"),
                    ("source", "source_id"),
                )
                if isinstance(values, dict) and long in values
            }
            for series, values in macro.items()
            if series in {"DGS2", "DGS10", "T10Y2Y", "VIXCLS"}
        },
    }


def _select_prompt_sources(
    payload: dict[str, object],
    *,
    tickers: list[dict[str, object]],
    limit: int = 8,
) -> list[dict[str, object]]:
    catalog = [source for source in payload.get("source_catalog", []) if isinstance(source, dict)]
    by_id = {str(source["id"]): source for source in catalog if isinstance(source.get("id"), str)}
    selected_ids: list[str] = []

    def add(source_id: object) -> None:
        normalized = str(source_id)
        if normalized in by_id and normalized not in selected_ids and len(selected_ids) < limit:
            selected_ids.append(normalized)

    market = payload.get("market_overview")
    macro = market.get("macro") if isinstance(market, dict) else None
    if isinstance(macro, dict):
        for series in ("DGS10", "T10Y2Y", "VIXCLS"):
            values = macro.get(series)
            if isinstance(values, dict):
                add(values.get("source_id"))
    for source in catalog:
        symbols = source.get("symbols")
        if source.get("source_type") == "market" and isinstance(symbols, list):
            if "SPY" in {str(symbol) for symbol in symbols}:
                add(source.get("id"))
                break
    for row in _ranked_tickers(tickers)[:5]:
        source_ids = row.get("source_ids")
        if not isinstance(source_ids, list):
            continue
        eligible_ids = sorted(
            source_ids,
            key=lambda source_id: _prompt_source_priority(by_id.get(str(source_id))),
        )
        for source_id in eligible_ids:
            source = by_id.get(str(source_id))
            if source is None or not _prompt_source_is_claim_eligible(source):
                continue
            add(source_id)
            break
    for source in catalog:
        if source.get("source_type") in {"event", "news", "filing", "macro"}:
            add(source.get("id"))
    for source in catalog:
        add(source.get("id"))
    return [_compact_source(by_id[source_id]) for source_id in selected_ids]


def _prompt_source_is_claim_eligible(source: dict[str, object]) -> bool:
    source_type = str(source.get("source_type", ""))
    if source_type == "fundamentals":
        return source.get("period_valid") is True
    return source_type in {"market", "macro", "news", "event", "filing", "research"}


def _prompt_source_priority(source: dict[str, object] | None) -> int:
    if source is None or not _prompt_source_is_claim_eligible(source):
        return 99
    return {
        "event": 0,
        "news": 1,
        "filing": 2,
        "fundamentals": 3,
        "market": 4,
        "research": 5,
        "macro": 6,
    }.get(str(source.get("source_type")), 99)


def _compact_source(source: dict[str, object]) -> dict[str, object]:
    compact = {
        "id": source.get("id"),
        "type": source.get("source_type"),
        "text": _short_text(
            f"{source.get('title', '')}: {source.get('summary', '')}",
            70,
        ),
    }
    if source.get("published_at"):
        compact["date"] = source["published_at"]
    if isinstance(source.get("symbols"), list) and source["symbols"]:
        compact["symbols"] = source["symbols"][:3]
    if source.get("causal_link_explicit") is True:
        compact["causal"] = True
    if source.get("source_type") == "fundamentals":
        compact["period_valid"] = source.get("period_valid") is True
    return compact


def _short_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _ranked_tickers(tickers: list[dict[str, object]]) -> list[dict[str, object]]:
    return sorted(
        tickers,
        key=lambda row: abs(_number(row.get("score"))) * _number(row.get("confidence")),
        reverse=True,
    )


def _prompt_focus_symbols(payload: dict[str, object]) -> list[str]:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    return [str(row.get("symbol", "")).upper() for row in _ranked_tickers(tickers)[:3]]


def _prompt_focus_claim_types(
    sources: list[dict[str, object]],
    *,
    focus_symbols: list[str],
) -> list[str]:
    focus = set(focus_symbols)
    supported: set[str] = set()
    for source in sources:
        symbols = {str(value).upper() for value in source.get("symbols", [])}
        if not focus.intersection(symbols):
            continue
        source_type = str(source.get("type", source.get("source_type", "")))
        if source_type == "market":
            supported.add("technical")
        elif source_type == "fundamentals" and source.get("period_valid") is True:
            supported.add("fundamental")
        elif source_type in {"news", "event", "filing"}:
            supported.add("news_event")
    return [value for value in FOCUS_CLAIM_TYPES if value in supported] or ["technical"]


def _number(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def _provider_only_synthesis(reason: str) -> dict[str, object]:
    return {
        "provider": {
            "name": "local",
            "model": "no-investment-synthesis",
            "live_api_enabled": False,
            "fallback_reason": reason,
        }
    }
