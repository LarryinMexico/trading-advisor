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
    "maxItems": 6,
}
NARRATIVE = {"type": "string", "maxLength": 600}
SHORT_TEXT = {"type": "string", "maxLength": 240}

INVESTMENT_SYNTHESIS_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "market_view": {
            "type": "object",
            "properties": {
                "regime": {"type": "string", "enum": ["risk-on", "neutral", "risk-off"]},
                "summary": NARRATIVE,
                "source_ids": SOURCE_IDS,
            },
            "required": ["regime", "summary", "source_ids"],
            "additionalProperties": False,
        },
        "market_drivers": {
            "type": "array",
            "maxItems": 3,
            "items": {
                "type": "object",
                "properties": {
                    "claim": NARRATIVE,
                    "causality": {
                        "type": "string",
                        "enum": ["confirmed", "likely", "unknown"],
                    },
                    "source_ids": SOURCE_IDS,
                },
                "required": ["claim", "causality", "source_ids"],
                "additionalProperties": False,
            },
        },
        "watchlist_view": {
            "type": "object",
            "properties": {
                "summary": NARRATIVE,
                "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
                "source_ids": SOURCE_IDS,
            },
            "required": ["summary", "risk_level", "source_ids"],
            "additionalProperties": False,
        },
        "focus_tickers": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "maxLength": 12},
                    "ai_stance": {"type": "string", "enum": STANCE_ENUM},
                    "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                    "thesis": NARRATIVE,
                    "catalyst": SHORT_TEXT,
                    "risk": SHORT_TEXT,
                    "trigger_condition": SHORT_TEXT,
                    "invalidation_condition": SHORT_TEXT,
                    "source_ids": SOURCE_IDS,
                },
                "required": [
                    "symbol",
                    "ai_stance",
                    "confidence",
                    "thesis",
                    "catalyst",
                    "risk",
                    "trigger_condition",
                    "invalidation_condition",
                    "source_ids",
                ],
                "additionalProperties": False,
            },
        },
        "quant_ai_disagreements": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "maxLength": 12},
                    "quant_stance": {"type": "string", "enum": STANCE_ENUM},
                    "ai_stance": {"type": "string", "enum": STANCE_ENUM},
                    "reason": SHORT_TEXT,
                    "source_ids": SOURCE_IDS,
                },
                "required": ["symbol", "quant_stance", "ai_stance", "reason", "source_ids"],
                "additionalProperties": False,
            },
        },
        "catalysts": {
            "type": "array",
            "maxItems": 10,
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "maxLength": 32},
                    "title": SHORT_TEXT,
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string", "maxLength": 12},
                        "maxItems": 10,
                    },
                    "source_ids": SOURCE_IDS,
                },
                "required": ["date", "title", "symbols", "source_ids"],
                "additionalProperties": False,
            },
        },
        "risk_summary": {
            "type": "array",
            "maxItems": 5,
            "items": {
                "type": "object",
                "properties": {
                    "risk": NARRATIVE,
                    "severity": {"type": "string", "enum": ["low", "medium", "high"]},
                    "source_ids": SOURCE_IDS,
                },
                "required": ["risk", "severity", "source_ids"],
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


def build_investment_schema(*, allow_confirmed: bool) -> dict[str, object]:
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
    return schema


def build_investment_prompt(payload: dict[str, object]) -> str:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    detailed_symbols = {str(row.get("symbol")) for row in _ranked_tickers(tickers)[:3]}
    source_catalog = _select_prompt_sources(payload, tickers=tickers)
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
        "量化 stance 是不可改寫的基準，你的 ai_stance 是獨立第二觀點。"
        "不得提供下單、部位大小、資產配置、券商或自動交易指令。"
        "packet 內 r1/r5/r20/rs20/rv20 與所有 margin/yield 數值單位為百分比。"
        "market_view、market_drivers、watchlist_view、focus_tickers、"
        "quant_ai_disagreements、catalysts、risk_summary 七個頂層欄位都不得省略；"
        "陣列欄位沒有內容也必須輸出 []。"
        "market summary 與 watchlist summary 各限 120 個中文字；"
        "每個 driver、thesis、catalyst、risk、trigger、invalidation 各限 80 個中文字。"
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
    try:
        response = request_synthesis_text(
            selected,
            prompt=build_investment_prompt(payload),
            model=model,
            json_schema=build_investment_schema(
                allow_confirmed=bool(confirmed_source_ids),
            ),
        )
        synthesis = parse_investment_synthesis(
            response,
            valid_source_ids=valid_source_ids,
            valid_symbols=valid_symbols,
            confirmed_source_ids=confirmed_source_ids,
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
) -> dict[str, Any]:
    payload = json.loads(_strip_fence(text))
    if not isinstance(payload, dict):
        raise ValueError("investment synthesis must be a JSON object")
    required = set(INVESTMENT_SYNTHESIS_SCHEMA["required"])
    if set(payload) != required:
        raise ValueError("investment synthesis fields do not match the required schema")
    assert_no_prohibited_content(json.dumps(payload, ensure_ascii=False))
    _validate_narrative(payload["market_view"], fields=("summary",))
    _validate_items(payload["market_drivers"], narrative_fields=("claim",), max_items=3)
    _validate_narrative(payload["watchlist_view"], fields=("summary",))
    _validate_items(
        payload["focus_tickers"],
        narrative_fields=(
            "thesis",
            "catalyst",
            "risk",
            "trigger_condition",
            "invalidation_condition",
        ),
        valid_symbols=valid_symbols,
        max_items=5,
    )
    _validate_items(
        payload["quant_ai_disagreements"],
        narrative_fields=("reason",),
        valid_symbols=valid_symbols,
        max_items=10,
    )
    _validate_items(payload["catalysts"], narrative_fields=("title",), max_items=10)
    _validate_items(payload["risk_summary"], narrative_fields=("risk",), max_items=5)
    _validate_source_ids(payload, valid_source_ids=valid_source_ids)
    _validate_confirmed_causality(
        payload["market_drivers"],
        confirmed_source_ids=confirmed_source_ids or set(),
    )
    return deepcopy(payload)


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
        "symbol": row.get("symbol"),
        "quant": row.get("quant_stance", row.get("stance")),
        "score": row.get("score"),
        "confidence": row.get("confidence"),
        "t": {
            key: metrics[key]
            for key in (("p", "r1", "r20", "rs20", "date") if detailed else ("r1", "r20", "date"))
            if key in metrics
        },
    }
    if detailed:
        fundamentals = _compact_fundamentals(row.get("fundamentals"))
        if fundamentals:
            result["f"] = fundamentals
        result["sources"] = visible
    if detailed and visible:
        result["trigger"] = _short_text(row.get("trigger_condition"), 60)
        result["invalidation"] = _short_text(row.get("invalidation_condition"), 60)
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
            symbol: {key: compact[key] for key in ("p", "r1", "r20", "date") if key in compact}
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
                    ("date", "date"),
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
        for series in ("DGS2", "DGS10", "T10Y2Y", "VIXCLS"):
            values = macro.get(series)
            if isinstance(values, dict):
                add(values.get("source_id"))
    for source in catalog:
        symbols = source.get("symbols")
        if source.get("source_type") == "market" and isinstance(symbols, list):
            if {str(symbol) for symbol in symbols}.intersection({"SPY", "QQQ"}):
                add(source.get("id"))
    for row in _ranked_tickers(tickers)[:5]:
        source_ids = row.get("source_ids")
        if isinstance(source_ids, list) and source_ids:
            add(source_ids[0])
    for source in catalog:
        if source.get("source_type") in {"event", "news", "filing", "macro"}:
            add(source.get("id"))
    for source in catalog:
        add(source.get("id"))
    return [_compact_source(by_id[source_id]) for source_id in selected_ids]


def _compact_source(source: dict[str, object]) -> dict[str, object]:
    return {
        "id": source.get("id"),
        "provider": source.get("provider"),
        "type": source.get("source_type"),
        "title": _short_text(source.get("title"), 40),
        "summary": _short_text(source.get("summary"), 40),
        "date": source.get("published_at"),
        "symbols": source.get("symbols", [])[:3] if isinstance(source.get("symbols"), list) else [],
        "causal": source.get("causal_link_explicit") is True,
    }


def _short_text(value: object, limit: int) -> str:
    return " ".join(str(value or "").split())[:limit]


def _ranked_tickers(tickers: list[dict[str, object]]) -> list[dict[str, object]]:
    return sorted(
        tickers,
        key=lambda row: abs(_number(row.get("score"))) * _number(row.get("confidence")),
        reverse=True,
    )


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
