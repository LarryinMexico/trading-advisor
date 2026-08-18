from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from copy import deepcopy
from typing import Any

from trading_advisor.llm.budget import plan_batches, sleep_between_batches
from trading_advisor.llm.guardrails import assert_no_prohibited_content
from trading_advisor.llm.providers import (
    ProviderCallError,
    SelectedProvider,
    request_synthesis_text,
    select_provider,
)
from trading_advisor.settings import ProviderConfig

QUALITATIVE_VIEW_ENUM = ["constructive", "neutral", "cautious"]
STATUS_ENUM = ["supported", "insufficient_evidence"]
SOURCE_ID = {"type": "string", "maxLength": 160}
SOURCE_ID_REF = {"$ref": "#/$defs/source_id"}
SOURCE_IDS = {
    "type": "array",
    "items": SOURCE_ID_REF,
    "minItems": 1,
    "maxItems": 3,
}
EVIDENCE_REFS = {
    "type": "array",
    "items": {"type": "string", "maxLength": 160},
    "maxItems": 5,
}
SOURCE_IDS_REF = {"$ref": "#/$defs/source_ids"}
EVIDENCE_REFS_REF = {"$ref": "#/$defs/evidence_refs"}
PER_TICKER_ITEM_REF = {"$ref": "#/$defs/per_ticker_item"}
NARRATIVE_MAX_LENGTH = 120
SHORT_TEXT_MAX_LENGTH = 80
NARRATIVE = {"type": "string", "maxLength": NARRATIVE_MAX_LENGTH}
SHORT_TEXT = {"type": "string", "maxLength": SHORT_TEXT_MAX_LENGTH}
PER_TICKER_MAX_ITEMS = 20
# Internal handoff from _attempt_synthesis to add_investment_synthesis_to_payload,
# stripped before the synthesis reaches the payload. It cannot be a plain return
# value because a Gemini attempt that is later discarded in favour of Groq must
# not leave its warning behind.
INCOMPLETE_BATCH_KEY = "_incomplete_batch"
# Groq's free tier is too tight for full-watchlist evidence; the fallback
# path keeps the original single-ticker squeeze rather than spreading a
# small context budget across every symbol.
GROQ_FOCUS_TICKER_LIMIT = 1
# See the comment at the plan_batches() call site: Gemini's structured-output
# schema validator rejects a per_ticker array sized for a large batch with a
# bare 400 INVALID_ARGUMENT, independent of token budget.
#
# This ceiling is not stable across time -- Google has tightened it at least
# once. 2026-07-26: maxItems=2 -> 200, maxItems=3/8/20 -> 400. 2026-08-10:
# maxItems=1 -> 200, maxItems=2/3/4 -> 400, so every live run was 400ing and
# silently falling back to Groq. That second round was isolated by holding the
# request constant and changing only per_ticker.maxItems: with the prompt cut
# to a single character maxItems=1 still passed and maxItems=2 still failed,
# and with responseSchema removed a two-ticker batch passed at full prompt
# length -- so it is the schema bound, not prompt size or token budget.
# Trimming the per_ticker item from 9 properties to 6 did not buy back
# maxItems=2 either.
#
# 1 is the only value confirmed to work today. Do not raise it on the strength
# of a passing test suite: mocked tests cannot see this failure. Re-verify
# against a real generateContent call (the bisection above takes ~6 requests of
# free-tier quota) before changing it.
GEMINI_BATCH_SIZE_TARGET = 1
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

PER_TICKER_ITEM_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "symbol": {"type": "string", "maxLength": 12},
        "status": {"type": "string", "enum": STATUS_ENUM},
        "qualitative_view": {"type": "string", "enum": QUALITATIVE_VIEW_ENUM},
        "thesis": NARRATIVE,
        "bull_points": {"type": "array", "maxItems": 2, "items": SHORT_TEXT},
        "bear_points": {"type": "array", "maxItems": 2, "items": SHORT_TEXT},
        "catalysts": {
            "type": "array",
            "maxItems": 2,
            "items": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "maxLength": 32},
                    "title": SHORT_TEXT,
                },
                "required": ["date", "title"],
                "additionalProperties": False,
            },
        },
        "risk_flags": {"type": "array", "maxItems": 2, "items": SHORT_TEXT},
        "evidence_refs": EVIDENCE_REFS_REF,
    },
    "required": [
        "symbol",
        "status",
        "qualitative_view",
        "thesis",
        "bull_points",
        "bear_points",
        "catalysts",
        "risk_flags",
        "evidence_refs",
    ],
    "additionalProperties": False,
}

INVESTMENT_SYNTHESIS_SCHEMA: dict[str, object] = {
    "type": "object",
    "$defs": {
        "source_id": SOURCE_ID,
        "source_ids": SOURCE_IDS,
        "evidence_refs": EVIDENCE_REFS,
        "per_ticker_item": PER_TICKER_ITEM_SCHEMA,
    },
    "properties": {
        "market_view": {
            "type": "object",
            "properties": {
                "regime": {"type": "string", "enum": ["risk-on", "neutral", "risk-off"]},
                "macro_view": NARRATIVE,
                "technical_view": NARRATIVE,
                "risk_chair_view": NARRATIVE,
                "evidence_refs": EVIDENCE_REFS_REF,
            },
            "required": [
                "regime",
                "macro_view",
                "technical_view",
                "risk_chair_view",
                "evidence_refs",
            ],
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
                    "evidence_refs": EVIDENCE_REFS_REF,
                },
                "required": [
                    "claim",
                    "claim_type",
                    "causality",
                    "evidence_refs",
                ],
                "additionalProperties": False,
            },
        },
        "watchlist_view": {
            "type": "object",
            "properties": {
                "summary": NARRATIVE,
                "claim_type": {"type": "string", "enum": ["risk"]},
                "risk_level": {"type": "string", "enum": ["low", "medium", "high"]},
                "evidence_refs": EVIDENCE_REFS_REF,
            },
            "required": ["summary", "claim_type", "risk_level", "evidence_refs"],
            "additionalProperties": False,
        },
        "per_ticker": {
            "type": "array",
            "maxItems": PER_TICKER_MAX_ITEMS,
            "items": PER_TICKER_ITEM_REF,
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
                    "evidence_refs": EVIDENCE_REFS_REF,
                },
                "required": [
                    "date",
                    "claim_type",
                    "title",
                    "symbols",
                    "evidence_refs",
                ],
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
                    "evidence_refs": EVIDENCE_REFS_REF,
                },
                "required": ["risk", "claim_type", "severity", "evidence_refs"],
                "additionalProperties": False,
            },
        },
    },
    "required": [
        "market_view",
        "market_drivers",
        "watchlist_view",
        "per_ticker",
        "catalysts",
        "risk_summary",
    ],
    "additionalProperties": False,
}


def build_investment_schema(
    *,
    allow_confirmed: bool,
    ticker_symbols: list[str] | None = None,
    evidence_refs: list[str] | None = None,
    source_ids: list[str] | None = None,
    relax_model_constraints: bool = False,
) -> dict[str, object]:
    schema = deepcopy(INVESTMENT_SYNTHESIS_SCHEMA)
    properties = schema.get("properties")
    defs = schema.get("$defs")
    if not isinstance(properties, dict) or not isinstance(defs, dict):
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
    if ticker_symbols:
        per_ticker_schema = properties.get("per_ticker")
        if not isinstance(per_ticker_schema, dict):
            raise RuntimeError("investment synthesis per_ticker schema is invalid")
        # Gemini's structured-output validator rejects responseSchema with
        # per_ticker.maxItems left at the full PER_TICKER_MAX_ITEMS (20) as
        # INVALID_ARGUMENT, even for a batch that only asks for one or two
        # tickers (confirmed empirically: maxItems=20 on this item shape
        # -> 400, maxItems=2 -> 200). Scoping this to the batch's actual
        # symbol count keeps every real request well under whatever
        # complexity limit that is, and is also just correct: a batch of N
        # tickers should never itself be allowed to emit more than N items.
        per_ticker_schema["maxItems"] = len(ticker_symbols)
    if relax_model_constraints:
        _relax_repairable_model_constraints(schema)
    if ticker_symbols and not relax_model_constraints:
        _restrict_ticker_schema(defs, symbols=ticker_symbols)
    if evidence_refs and not relax_model_constraints:
        definition = defs.get("evidence_refs")
        items = definition.get("items") if isinstance(definition, dict) else None
        if not isinstance(items, dict):
            raise RuntimeError("investment synthesis evidence definition is invalid")
        items["enum"] = evidence_refs
    if source_ids and not relax_model_constraints:
        definition = defs.get("source_id")
        if not isinstance(definition, dict):
            raise RuntimeError("investment synthesis source definition is invalid")
        definition["enum"] = source_ids
    return schema


def _relax_repairable_model_constraints(schema: dict[str, object]) -> None:
    properties = schema.get("properties")
    defs = schema.get("$defs")
    if not isinstance(properties, dict) or not isinstance(defs, dict):
        raise RuntimeError("investment synthesis schema is invalid")
    market_view_schema = properties["market_view"]
    market_view = _schema_properties(market_view_schema)
    market_view.pop("regime", None)
    market_required = (
        market_view_schema.get("required") if isinstance(market_view_schema, dict) else None
    )
    if not isinstance(market_required, list):
        raise RuntimeError("investment synthesis market view required schema is invalid")
    market_view_schema["required"] = [field for field in market_required if field != "regime"]
    market_driver = _schema_properties(_schema_items(properties["market_drivers"]))
    for field in ("market_drivers", "catalysts", "risk_summary"):
        array_schema = properties.get(field)
        if not isinstance(array_schema, dict):
            raise RuntimeError(f"investment synthesis {field} schema is invalid")
        array_schema["maxItems"] = 6
    _relax_string_enum(market_driver["claim_type"], max_length=24)
    _relax_string_enum(market_driver["causality"], max_length=24)
    watchlist_view = _schema_properties(properties["watchlist_view"])
    _relax_string_enum(watchlist_view["claim_type"], max_length=24)
    _relax_string_enum(watchlist_view["risk_level"], max_length=24)
    per_ticker_item = _schema_properties(defs["per_ticker_item"])
    _relax_string_enum(per_ticker_item["symbol"], max_length=12)
    _relax_string_enum(per_ticker_item["status"], max_length=24)
    _relax_string_enum(per_ticker_item["qualitative_view"], max_length=24)
    for field in ("bull_points", "bear_points", "risk_flags"):
        list_schema = per_ticker_item.get(field)
        if not isinstance(list_schema, dict):
            raise RuntimeError(f"investment synthesis per-ticker {field} schema is invalid")
        list_schema["maxItems"] = 4
    catalyst = _schema_properties(_schema_items(properties["catalysts"]))
    _relax_string_enum(catalyst["claim_type"], max_length=24)
    risk = _schema_properties(_schema_items(properties["risk_summary"]))
    _relax_string_enum(risk["claim_type"], max_length=24)
    _relax_string_enum(risk["severity"], max_length=24)
    source_id = defs.get("source_id")
    if not isinstance(source_id, dict):
        raise RuntimeError("investment synthesis source_id schema is invalid")
    source_id.pop("enum", None)
    evidence_refs = defs.get("evidence_refs")
    evidence_items = evidence_refs.get("items") if isinstance(evidence_refs, dict) else None
    if not isinstance(evidence_items, dict):
        raise RuntimeError("investment synthesis evidence_refs schema is invalid")
    evidence_items.pop("enum", None)
    evidence_refs["maxItems"] = 8
    source_ids = defs.get("source_ids")
    if not isinstance(source_ids, dict):
        raise RuntimeError("investment synthesis source_ids schema is invalid")
    source_ids["minItems"] = 0
    source_ids["maxItems"] = 6


def _schema_properties(schema: object) -> dict[str, object]:
    properties = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(properties, dict):
        raise RuntimeError("investment synthesis nested schema properties are invalid")
    return properties


def _schema_items(schema: object) -> dict[str, object]:
    items = schema.get("items") if isinstance(schema, dict) else None
    if not isinstance(items, dict):
        raise RuntimeError("investment synthesis nested schema items are invalid")
    return items


def _relax_string_enum(schema: object, *, max_length: int) -> None:
    if not isinstance(schema, dict):
        raise RuntimeError("investment synthesis enum schema is invalid")
    schema.pop("enum", None)
    schema["type"] = "string"
    schema["maxLength"] = max_length


def _restrict_ticker_schema(
    defs: dict[str, object],
    *,
    symbols: list[str],
) -> None:
    per_ticker_item = defs.get("per_ticker_item")
    item_properties = (
        per_ticker_item.get("properties") if isinstance(per_ticker_item, dict) else None
    )
    symbol_schema = item_properties.get("symbol") if isinstance(item_properties, dict) else None
    if not isinstance(symbol_schema, dict):
        raise RuntimeError("investment synthesis per_ticker properties are invalid")
    symbol_schema["enum"] = symbols


def _investment_context(
    payload: dict[str, object],
    *,
    ticker_symbols: list[str] | None = None,
    source_limit: int | None = None,
    text_limit: int = 50,
) -> dict[str, object]:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    symbols = ticker_symbols if ticker_symbols is not None else _all_ticker_symbols(payload)
    sources = _select_prompt_sources(
        payload,
        tickers=tickers,
        ticker_symbols=symbols,
        limit=source_limit,
        text_limit=text_limit,
    )
    return {
        "ticker_symbols": symbols,
        "sources": sources,
        "evidence_index": build_evidence_index(payload, sources=sources, ticker_symbols=symbols),
    }


def build_evidence_index(
    payload: dict[str, object],
    *,
    sources: list[dict[str, object]] | None = None,
    ticker_symbols: list[str] | None = None,
) -> dict[str, dict[str, object]]:
    catalog = [source for source in payload.get("source_catalog", []) if isinstance(source, dict)]
    source_by_id = {
        str(source["id"]): source for source in catalog if isinstance(source.get("id"), str)
    }
    selected = sources or [_compact_source(source) for source in catalog]
    selected_source_ids = {
        str(source["id"]) for source in selected if isinstance(source.get("id"), str)
    }
    index: dict[str, dict[str, object]] = {}

    def add(
        ref: str,
        *,
        value: object,
        comparator: str | None,
        symbol: str | None,
        source_ids: list[str],
        roles: list[str],
        observation_only: bool = False,
    ) -> None:
        if source_ids:
            index[ref] = {
                "id": ref,
                "value": value,
                "comparator": comparator,
                "symbol": symbol,
                "source_ids": source_ids[:2],
                "roles": roles,
                "observation_only": observation_only,
            }

    market = payload.get("market_overview")
    macro = market.get("macro") if isinstance(market, dict) else None
    has_growth = isinstance(macro, dict) and any(key in macro for key in ("PAYEMS", "UNRATE"))
    has_inflation = isinstance(macro, dict) and any(
        key in macro for key in ("CPIAUCSL", "PCEPILFE")
    )
    if isinstance(macro, dict):
        for series in ("DGS2", "DGS10", "T10Y2Y", "VIXCLS"):
            values = macro.get(series)
            if not isinstance(values, dict) or not isinstance(values.get("source_id"), str):
                continue
            source_ids = [str(values["source_id"])]
            if source_ids[0] not in selected_source_ids:
                continue
            if values.get("value") is not None:
                add(
                    f"macro:{series}:level",
                    value=values["value"],
                    comparator="VIX 20 threshold" if series == "VIXCLS" else None,
                    symbol=None,
                    source_ids=source_ids,
                    roles=["macro", "risk_chair"],
                )
            if values.get("change") is not None:
                add(
                    f"macro:{series}:change",
                    value=values["change"],
                    comparator="previous observation",
                    symbol=None,
                    source_ids=source_ids,
                    roles=["macro", "risk_chair"],
                    observation_only=series != "VIXCLS" and not (has_growth and has_inflation),
                )

    if ticker_symbols is None:
        ticker_symbols = _all_ticker_symbols(payload)
    focus = {"SPY", *ticker_symbols}
    for row in payload.get("tickers", []):
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", "")).upper()
        if symbol not in focus:
            continue
        market_source = next(
            (
                source_id
                for source_id, source in source_by_id.items()
                if source_id in selected_source_ids
                and source.get("source_type") == "market"
                and symbol in {str(value).upper() for value in source.get("symbols", [])}
            ),
            None,
        )
        metrics = row.get("market_metrics")
        if market_source and isinstance(metrics, dict):
            metric_pairs = [("return_20d", "zero return")]
            if symbol != "SPY":
                metric_pairs.append(("relative_strength_20d", "SPY 20-day return spread"))
            for metric, comparator in metric_pairs:
                if metric in metrics:
                    add(
                        f"technical:{symbol}:{metric}",
                        value=metrics[metric],
                        comparator=comparator,
                        symbol=symbol,
                        source_ids=[market_source],
                        roles=["technical", "mixed", "risk_chair"],
                    )
        fundamental_source = next(
            (
                source_id
                for source_id, source in source_by_id.items()
                if source_id in selected_source_ids
                and source.get("source_type") == "fundamentals"
                and source.get("period_valid") is True
                and symbol in {str(value).upper() for value in source.get("symbols", [])}
            ),
            None,
        )
        fundamentals = row.get("fundamentals")
        if fundamental_source and isinstance(fundamentals, dict):
            for metric in ("revenue_yoy_pct", "eps_yoy_pct"):
                if metric in fundamentals:
                    add(
                        f"fundamental:{symbol}:{metric}",
                        value=fundamentals[metric],
                        comparator="prior-year period",
                        symbol=symbol,
                        source_ids=[fundamental_source],
                        roles=["fundamental", "mixed", "risk_chair"],
                    )

    structured_source_ids = {
        source_id
        for evidence in index.values()
        for source_id in evidence.get("source_ids", [])
        if isinstance(source_id, str)
    }
    for source in selected:
        source_id = source.get("id")
        if not isinstance(source_id, str):
            continue
        catalog_source = source_by_id.get(source_id, source)
        source_type = str(source.get("type", ""))
        symbols = source.get("symbols")
        symbol = (
            str(symbols[0]).upper() if isinstance(symbols, list) and len(symbols) == 1 else None
        )
        if source_type in {"news", "event", "filing"} and catalog_source.get("subject_symbol"):
            symbol = str(catalog_source["subject_symbol"]).upper()
        if (
            source_type in {"market", "macro", "fundamentals"}
            and source_id in structured_source_ids
        ):
            continue
        roles = {
            "market": ["technical", "macro", "mixed", "risk_chair"],
            "macro": ["macro", "risk_chair"],
            "fundamentals": ["fundamental", "mixed", "risk_chair"],
            "news": ["news_event", "mixed", "risk_chair"],
            "event": ["news_event", "mixed", "risk_chair"],
            "filing": ["news_event", "mixed", "risk_chair"],
        }.get(source_type, [])
        if source_type in {"news", "event", "filing"} and (
            catalog_source.get("subject_status") != "confirmed"
            or catalog_source.get("observation_only") is True
        ):
            roles = []
        if roles:
            add(
                f"source:{source_id}",
                value=source.get("text", ""),
                comparator=None,
                symbol=symbol,
                source_ids=[source_id],
                roles=roles,
                observation_only=source.get("observation_only") is True,
            )
            if source.get("future_event") is True:
                index[f"source:{source_id}"]["future_event"] = True
    return index


def build_investment_prompt(
    payload: dict[str, object],
    *,
    context: dict[str, object] | None = None,
) -> str:
    context = context or _investment_context(payload)
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    ticker_symbols = context["ticker_symbols"]
    assert isinstance(ticker_symbols, list)
    source_catalog = context["sources"]
    evidence_index = context["evidence_index"]
    assert isinstance(source_catalog, list) and isinstance(evidence_index, dict)
    allow_confirmed = any(source.get("causal") is True for source in source_catalog)
    packet = {
        "report_type": payload.get("report_type"),
        "report_date": payload.get("report_date"),
        "market": _compact_market_overview(
            payload.get("market_overview"),
            allowed_source_ids={
                str(source["id"]) for source in source_catalog if isinstance(source.get("id"), str)
            },
        ),
        "tickers": [
            _compact_ticker(row)
            for row in tickers
            if str(row.get("symbol", "")).upper() in ticker_symbols
        ],
        "sources": source_catalog,
        "evidence": _prompt_evidence(evidence_index),
    }
    causality_rule = (
        "Use confirmed causality only with a causal=true source; otherwise use likely or unknown."
        if allow_confirmed
        else (
            "No causal=true source is present; market drivers 不得使用 confirmed, "
            "only likely or unknown."
        )
    )
    return (
        "Act as one concise US equity research desk covering a full watchlist: Macro "
        "Strategist for market_view, and one analyst producing a qualitative write-up per "
        "ticker in per_ticker. Return conclusions only, never chain-of-thought. "
        "Use a growth-balanced risk preference and 以繁體中文輸出. "
        "Use only supplied evidence refs; invent no facts, numbers, events, "
        "or causality. "
        "Container types are mandatory: market_view={}, market_drivers=[], watchlist_view={}, "
        "per_ticker=[], catalysts=[], risk_summary=[]. watchlist_view is exactly one object, "
        "never an array. "
        "Label market causality; temporal proximity alone is not causality. "
        f"{causality_rule}"
        "Keep VIX level and direction separate; any VIX up/down wording requires "
        "macro:VIXCLS:change. Any 2Y/10Y/curve up/down wording requires that series change ref. "
        "Rising yields never imply risk-on by themselves. "
        "A curve change without growth and inflation evidence is observation only. "
        "market_view.technical_view must cite technical:* evidence; any ticker named there "
        "must have a cited technical ref for that same ticker. Macro refs cannot support "
        "technical returns, trends, momentum, or relative-strength claims. "
        "News/Event requires subject_status=confirmed and observation_only=false. "
        "Valuation, dividend, and growth adjectives require numeric evidence with a comparator. "
        "Quantitative stance and score are Python-owned and immutable; qualitative_view is an "
        "independent second opinion and is never buy/sell. "
        # "alone" used to be the whole rule here, which reads as "macro is fine
        # as a supplement". It is not: _validate_claim_entry's `mixed` claim type
        # excludes macro sources outright, so a single macro:* ref alongside
        # perfectly good same-symbol evidence discards the entire item. Observed
        # live on 2026-08-11 with gpt-oss-120b citing macro:VIXCLS:change in a
        # CRWV write-up.
        "Every per_ticker item must cite evidence for its own symbol, and must cite nothing else: "
        "macro:* refs are rejected outright inside per_ticker (not merely insufficient on their "
        "own), and so is evidence belonging to another symbol, including SPY. Keep macro and "
        "market-wide context in market_view and market_drivers instead. "
        "Python derives source_ids from evidence_refs. Every "
        "AI claim, including watchlist_view and risk_summary, must use evidence_refs and must "
        "never output source_ids. "
        f"per_ticker must include exactly one entry for every symbol in {ticker_symbols}, no "
        "more and no fewer. If a symbol has no eligible evidence, set its status to "
        "insufficient_evidence, qualitative_view to neutral, thesis to a short 證據不足 note, "
        "and leave bull_points, bear_points, catalysts, risk_flags, and evidence_refs empty. "
        "Otherwise set status to supported and cite at least one same-symbol evidence ref. "
        "For supported items, do not restate numeric direction or comparisons in thesis or "
        "points; cite evidence_refs and let Python render deterministic facts. "
        "When evidence supports it, give 2 bull_points and 2 bear_points, not 1 -- each pair "
        "must come from a distinct angle (e.g. one technical, one fundamental or news-driven), "
        "never two rewordings of the same fact. Apply the same distinct-angle rule to "
        "risk_flags. Only fall back to fewer items when the evidence genuinely does not "
        "support a second distinct point. "
        # Observed live on 2026-08-11: gpt-oss-120b copied an English source
        # headline into catalysts[].title ("CRWV earnings scheduled") while
        # writing every other field in Chinese, and _validate_per_ticker_catalysts
        # discarded the entire per_ticker row -- thesis, bull_points and
        # bear_points included. The general 以繁體中文輸出 instruction above was
        # not enough for a field whose evidence is an English headline, so the
        # rule is restated for that field with its consequence attached.
        "每一個自由文字欄位都必須是繁體中文，catalysts[].title 也不例外："
        "即使該事件的來源標題是英文，也要改寫成繁中（例如 CRWV earnings scheduled "
        "→ CRWV 財報公佈）。title 只要出現非繁中內容，整筆 per_ticker 會被判定為證據不足"
        "而丟棄，thesis 與多空點一併失效。日期欄位維持 YYYY-MM-DD。 "
        "Never provide 下單、部位大小、資產配置, broker, or automation instructions. "
        "Ticker keys s/q/v/c mean symbol, quant stance, score, and signal quality. "
        "Evidence metric returns, margins, and yields are percentages. Relative strength means "
        "20-day return spread versus benchmark, never a ratio or below/above 1. For SPY use "
        "return_20d/trend wording, not relative-strength wording. "
        "market_view、market_drivers、watchlist_view、per_ticker、"
        "catalysts、risk_summary 六個頂層欄位都不得省略; empty arrays 沒有內容也必須輸出 []. "
        "Complete all six fields before adding detail. Summaries max 120 Chinese characters; "
        "drivers, catalysts, and risks max 2 each; thesis max 120 chars, bull_points/bear_points/"
        "risk_flags max 2 items of 80 chars each. "
        "market_view requires at least one evidence ref.\n\n"
        + json.dumps(packet, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    )


def _prompt_evidence(
    evidence_index: dict[str, dict[str, object]],
) -> list[dict[str, object]]:
    compact: list[dict[str, object]] = []
    for ref, evidence in evidence_index.items():
        item: dict[str, object] = {
            "id": ref,
            "src": evidence.get("source_ids", []),
            "r": evidence.get("roles", []),
        }
        if not ref.startswith("source:"):
            item["v"] = evidence.get("value")
            if evidence.get("comparator"):
                item["cmp"] = evidence["comparator"]
        if evidence.get("symbol"):
            item["s"] = evidence["symbol"]
        if evidence.get("observation_only") is True:
            item["obs"] = True
        if evidence.get("future_event") is True:
            item["future"] = True
        compact.append(item)
    return compact


GROQ_FALLBACK_MODEL = "openai/gpt-oss-120b"


def add_investment_synthesis_to_payload(
    payload: dict[str, object],
    *,
    provider_config: ProviderConfig,
    use_live_llm: bool,
    provider_name: str | None,
    model: str | None,
    sleep: Callable[[float], object] = time.sleep,
) -> None:
    selected = select_provider(provider_config, provider_name)
    if not use_live_llm or not selected.can_call_live_api:
        reason = "live LLM not requested" if not use_live_llm else "live LLM provider disabled"
        fallback = _provider_only_synthesis(reason)
        payload["investment_synthesis"] = fallback
        payload["synthesis"] = fallback
        return

    synthesis, error = _attempt_synthesis(payload, selected=selected, model=model, sleep=sleep)
    if synthesis is None and selected.name == "gemini":
        # Gemini is the default; Groq is the documented final fallback if it's
        # unavailable entirely (rate-limited, model retired, network down --
        # exactly the class of failure this run just hit). Reusing `model`
        # here would be wrong: it names a Gemini model, and sending that
        # string to Groq's API would just be a different failure.
        primary_error = error
        try:
            groq_selected = select_provider(provider_config, "groq")
        except ValueError:
            groq_selected = None
        if groq_selected is not None and groq_selected.can_call_live_api:
            groq_synthesis, groq_error = _attempt_synthesis(
                payload,
                selected=groq_selected,
                model=GROQ_FALLBACK_MODEL,
                sleep=sleep,
            )
            if groq_synthesis is not None:
                synthesis, error = groq_synthesis, None
                # A successful Groq fallback is otherwise silent: fallback_reason
                # on the final provider block stays None (Groq itself didn't
                # fail), so nothing else records that Gemini was attempted and
                # failed first. Surface it as a warning so a run that silently
                # degrades every day is visible in the email/JSON instead of
                # only in ops logs no one is tailing.
                payload["warnings"] = [
                    *payload.get("warnings", []),
                    f"Gemini request failed, fell back to Groq: {primary_error}",
                ]
            else:
                error = groq_error or error

    if synthesis is None:
        fallback = _provider_only_synthesis(
            str(error) if error is not None else "investment synthesis request failed"
        )
        payload["investment_synthesis"] = fallback
        payload["synthesis"] = fallback
        return

    incomplete = synthesis.pop(INCOMPLETE_BATCH_KEY, None)
    if isinstance(incomplete, dict):
        uncovered = incomplete.get("uncovered_symbols") or []
        payload["warnings"] = [
            *payload.get("warnings", []),
            f"質化分析批次中途失敗，{len(uncovered)} 檔未取得模型分析"
            f"（{'、'.join(str(symbol) for symbol in uncovered)}）：{incomplete.get('reason')}",
        ]

    payload["investment_synthesis"] = synthesis
    payload["synthesis"] = synthesis


def _attempt_synthesis(
    payload: dict[str, object],
    *,
    selected: SelectedProvider,
    model: str | None,
    sleep: Callable[[float], object],
) -> tuple[dict[str, object] | None, Exception | None]:
    """Run the full batched synthesis flow against one already-selected provider.

    Returns `(synthesis, None)` on success or `(None, error)` on failure;
    never raises, so the caller can try a fallback provider afterward.
    """
    all_symbols = _all_ticker_symbols(payload)
    tokens_per_minute_budget = selected.definition.tokens_per_minute_budget
    if tokens_per_minute_budget > 0 and all_symbols:
        batches = plan_batches(
            all_symbols,
            item_text=lambda symbol: _ticker_prompt_text(payload, symbol),
            shared_text=_shared_prompt_text(payload),
            tokens_per_minute_budget=tokens_per_minute_budget,
            # plan_batches' own default (8) makes Gemini's structured-output
            # validator reject the request with a bare 400 INVALID_ARGUMENT.
            # The bound is on per_ticker's maxItems, i.e. on schema complexity
            # rather than tokens, so plan_batches' token accounting cannot see
            # it -- hence the explicit cap. See GEMINI_BATCH_SIZE_TARGET for
            # the measured ceiling and how to re-measure it; note that a batch
            # of 1 means one request per watchlist symbol, which is what the
            # provider's requests_per_minute budget has to absorb.
            batch_size_target=GEMINI_BATCH_SIZE_TARGET,
        )
    else:
        # Providers without a configured per-minute budget (Groq) keep the
        # original tight single-request behavior: only the top-ranked
        # tickers get real evidence; the rest fall back to
        # insufficient-evidence placeholders via the repair layer.
        batches = [_ranked_ticker_symbols(payload, all_symbols, limit=GROQ_FOCUS_TICKER_LIMIT)]
    if not batches:
        batches = [[]]

    text_limit = 2000 if selected.name == "gemini" else 50
    merged_per_ticker: dict[str, dict[str, object]] = {}
    market_sections: dict[str, object] | None = None
    error: Exception | None = None
    requests_per_minute = selected.definition.requests_per_minute or 60
    total_repair_count = 0
    total_requests_used = 0
    for batch_index, batch_symbols in enumerate(batches):
        if batch_index > 0:
            sleep_between_batches(batch_index, requests_per_minute=requests_per_minute, sleep=sleep)
        try:
            result = _request_synthesis_batch(
                payload,
                selected=selected,
                model=model,
                batch_symbols=batch_symbols,
                text_limit=text_limit,
            )
        except (ProviderCallError, ValueError) as exc:
            error = exc
            break
        if batch_index == 0:
            market_sections = result
        total_repair_count += int(result.get("repair_count") or 0)
        total_requests_used += int(result.get("requests_used") or 0)
        for item in result.get("per_ticker", []):
            if isinstance(item, dict) and item.get("symbol"):
                merged_per_ticker[str(item["symbol"]).upper()] = item

    if market_sections is None:
        return None, (error or ValueError("investment synthesis request failed"))

    # A batch failing partway leaves every later symbol on a placeholder row.
    # That is the right degradation, but it must not be invisible: the loop
    # above already produced usable market sections, so this returns "success"
    # with fallback_reason None, and nothing downstream would otherwise record
    # that most of the watchlist never reached the model. Hand the reason back
    # to the caller, which emits it as a warning only for the attempt whose
    # result is actually kept.
    uncovered = [symbol for symbol in all_symbols if symbol not in merged_per_ticker]
    for symbol in uncovered:
        merged_per_ticker[symbol] = _insufficient_per_ticker_item(symbol)
    synthesis = {
        **market_sections,
        "per_ticker": [merged_per_ticker[symbol] for symbol in all_symbols],
        "repair_count": total_repair_count,
        "requests_used": total_requests_used,
    }
    if error is not None and uncovered:
        synthesis[INCOMPLETE_BATCH_KEY] = {
            "reason": str(error),
            "uncovered_symbols": uncovered,
        }
    synthesis["provider"] = {
        "name": selected.name,
        "model": model or "configured-provider-default",
        "live_api_enabled": True,
        "fallback_reason": None,
    }
    return synthesis, None


def _ticker_prompt_text(payload: dict[str, object], symbol: str) -> str:
    context = _investment_context(payload, ticker_symbols=[symbol])
    return build_investment_prompt(payload, context=context)


def _shared_prompt_text(payload: dict[str, object]) -> str:
    context = _investment_context(payload, ticker_symbols=[])
    return build_investment_prompt(payload, context=context)


def _request_synthesis_batch(
    payload: dict[str, object],
    *,
    selected: SelectedProvider,
    model: str | None,
    batch_symbols: list[str],
    text_limit: int,
) -> dict[str, object]:
    source_limit = max(6, 6 * len(batch_symbols)) if batch_symbols else 6
    context = _investment_context(
        payload,
        ticker_symbols=batch_symbols,
        source_limit=source_limit,
        text_limit=text_limit,
    )
    prompt_sources = context["sources"]
    evidence_index = context["evidence_index"]
    assert isinstance(prompt_sources, list) and isinstance(evidence_index, dict)
    valid_source_ids = {
        str(source["id"]) for source in prompt_sources if isinstance(source.get("id"), str)
    }
    valid_symbols = {symbol.upper() for symbol in batch_symbols}
    source_catalog = [
        source for source in payload.get("source_catalog", []) if isinstance(source, dict)
    ]
    prompt_source_catalog = [
        source for source in source_catalog if str(source.get("id")) in valid_source_ids
    ]
    evidence_source_ids = sorted(
        {
            source_id
            for evidence in evidence_index.values()
            for source_id in evidence.get("source_ids", [])
            if isinstance(source_id, str)
        }
    )
    confirmed_source_ids = {
        str(source["id"])
        for source in prompt_sources
        if source.get("causal") is True and isinstance(source.get("id"), str)
    }
    prompt = build_investment_prompt(payload, context=context)
    schema = build_investment_schema(
        allow_confirmed=bool(confirmed_source_ids),
        ticker_symbols=batch_symbols,
        evidence_refs=list(evidence_index),
        source_ids=evidence_source_ids,
        relax_model_constraints=True,
    )
    last_error: ValueError | None = None
    for attempt in range(selected.definition.max_requests_per_run):
        response = request_synthesis_text(
            selected,
            prompt=prompt,
            model=model,
            json_schema=schema,
        )
        try:
            result = parse_investment_synthesis(
                response,
                valid_source_ids=valid_source_ids,
                valid_symbols=valid_symbols,
                confirmed_source_ids=confirmed_source_ids,
                source_catalog=prompt_source_catalog,
                evidence_index=evidence_index,
                repair_invalid_analyst_views=True,
            )
            result["requests_used"] = attempt + 1
            return result
        except ValueError as exc:
            last_error = exc
    raise last_error or ValueError("investment synthesis request budget exhausted")


def parse_investment_synthesis(
    text: str,
    *,
    valid_source_ids: set[str],
    valid_symbols: set[str],
    confirmed_source_ids: set[str] | None = None,
    source_catalog: list[dict[str, object]] | None = None,
    evidence_index: dict[str, dict[str, object]] | None = None,
    repair_invalid_analyst_views: bool = False,
) -> dict[str, Any]:
    payload = json.loads(_strip_fence(text))
    if not isinstance(payload, dict):
        raise ValueError("investment synthesis must be a JSON object")
    required = set(INVESTMENT_SYNTHESIS_SCHEMA["required"])
    if set(payload) != required:
        raise ValueError("investment synthesis fields do not match the required schema")
    if repair_invalid_analyst_views:
        _strip_model_supplied_derived_fields(payload)
        _trim_evidence_refs(payload)
    _derive_source_ids(payload, evidence_index=evidence_index or {})
    _attach_deterministic_facts(payload, evidence_index=evidence_index or {})
    if repair_invalid_analyst_views:
        before_repair = _repair_snapshot(payload)
        _repair_invalid_model_sections(
            payload,
            source_catalog=source_catalog,
            evidence_index=evidence_index or {},
            confirmed_source_ids=confirmed_source_ids or set(),
            valid_symbols=valid_symbols,
        )
        payload["repair_count"] = _count_repairs(before_repair, payload)
    assert_no_prohibited_content(json.dumps(payload, ensure_ascii=False))
    _validate_narrative(
        payload["market_view"],
        fields=("macro_view", "technical_view", "risk_chair_view"),
    )
    _validate_items(payload["market_drivers"], narrative_fields=("claim",), max_items=2)
    _validate_narrative(payload["watchlist_view"], fields=("summary",))
    _validate_items(
        payload["per_ticker"],
        narrative_fields=(),
        valid_symbols=valid_symbols,
        max_items=PER_TICKER_MAX_ITEMS,
    )
    _validate_items(payload["catalysts"], narrative_fields=("title",), max_items=2)
    _validate_items(payload["risk_summary"], narrative_fields=("risk",), max_items=2)
    _validate_source_ids(payload, valid_source_ids=valid_source_ids)
    _validate_evidence_refs(payload, evidence_index=evidence_index or {})
    _validate_confirmed_causality(
        payload["market_drivers"],
        confirmed_source_ids=confirmed_source_ids or set(),
    )
    validate_investment_claims(payload, source_catalog=source_catalog)
    validate_investment_evidence(payload, evidence_index=evidence_index or {})
    return deepcopy(payload)


def _repair_snapshot(payload: dict[str, Any]) -> dict[str, object]:
    """Capture just enough of the raw model response to count repairs after the fact.

    A diff against the post-repair payload is cheaper and less invasive than
    threading a counter through every individual `_repair_*`/`_drop_invalid_*`
    function, and produces the same signal: how much of this response did
    Python have to override rather than trust.
    """
    market_view = payload.get("market_view")
    per_ticker = payload.get("per_ticker")
    return {
        "market_drivers": len(payload.get("market_drivers") or []),
        "catalysts": len(payload.get("catalysts") or []),
        "risk_summary": len(payload.get("risk_summary") or []),
        "per_ticker_supported": {
            str(item.get("symbol", "")).upper()
            for item in (per_ticker if isinstance(per_ticker, list) else [])
            if isinstance(item, dict) and item.get("status") == "supported"
        },
        "market_view_text": (
            {
                field: market_view.get(field)
                for field in ("macro_view", "technical_view", "risk_chair_view")
            }
            if isinstance(market_view, dict)
            else {}
        ),
    }


def _count_repairs(before: dict[str, object], payload: dict[str, Any]) -> int:
    count = 0
    for field in ("market_drivers", "catalysts", "risk_summary"):
        before_len = before[field]
        assert isinstance(before_len, int)
        after_len = len(payload.get(field) or [])
        count += max(0, before_len - after_len)
    per_ticker = payload.get("per_ticker")
    after_supported = {
        str(item.get("symbol", "")).upper()
        for item in (per_ticker if isinstance(per_ticker, list) else [])
        if isinstance(item, dict) and item.get("status") == "supported"
    }
    before_supported = before["per_ticker_supported"]
    assert isinstance(before_supported, set)
    count += len(before_supported - after_supported)
    market_view = payload.get("market_view")
    market_view_text = market_view if isinstance(market_view, dict) else {}
    before_text = before["market_view_text"]
    assert isinstance(before_text, dict)
    for field, original in before_text.items():
        if market_view_text.get(field) != original:
            count += 1
    return count


def _repair_invalid_model_sections(
    payload: dict[str, Any],
    *,
    source_catalog: list[dict[str, object]] | None,
    evidence_index: dict[str, dict[str, object]],
    confirmed_source_ids: set[str],
    valid_symbols: set[str],
) -> None:
    sources = {
        str(source.get("id")): source
        for source in source_catalog or []
        if isinstance(source.get("id"), str)
    }
    _repair_schema_scalar_values(payload)
    _repair_market_view_semantics(payload, evidence_index=evidence_index)
    _repair_watchlist_view(payload, sources=sources)
    _repair_per_ticker_items(
        payload,
        valid_symbols=valid_symbols,
        sources=sources,
        evidence_index=evidence_index,
    )
    _repair_market_drivers(
        payload,
        sources=sources,
        evidence_index=evidence_index,
        confirmed_source_ids=confirmed_source_ids,
    )
    _drop_invalid_catalysts(payload, sources=sources, evidence_index=evidence_index)
    _drop_invalid_risks(payload, sources=sources)
    _trim_source_ids(payload)


def _trim_source_ids(value: object) -> None:
    if isinstance(value, dict):
        source_ids = value.get("source_ids")
        if isinstance(source_ids, list):
            value["source_ids"] = list(dict.fromkeys(str(item) for item in source_ids))[:3]
        for child in value.values():
            _trim_source_ids(child)
    elif isinstance(value, list):
        for child in value:
            _trim_source_ids(child)


def _trim_evidence_refs(value: object) -> None:
    if isinstance(value, dict):
        refs = value.get("evidence_refs")
        if isinstance(refs, list):
            value["evidence_refs"] = list(dict.fromkeys(str(item) for item in refs))[:5]
        for child in value.values():
            _trim_evidence_refs(child)
    elif isinstance(value, list):
        for child in value:
            _trim_evidence_refs(child)


def _strip_model_supplied_derived_fields(value: object) -> None:
    if isinstance(value, dict):
        if "evidence_refs" in value:
            value.pop("source_ids", None)
            value.pop("deterministic_facts", None)
        for child in value.values():
            _strip_model_supplied_derived_fields(child)
    elif isinstance(value, list):
        for child in value:
            _strip_model_supplied_derived_fields(child)


def _repair_schema_scalar_values(payload: dict[str, Any]) -> None:
    market_view = payload.get("market_view")
    if isinstance(market_view, dict) and market_view.get("regime") not in {
        "risk-on",
        "neutral",
        "risk-off",
    }:
        market_view["regime"] = "neutral"
    drivers = payload.get("market_drivers")
    if isinstance(drivers, list):
        for driver in drivers:
            if not isinstance(driver, dict):
                continue
            if driver.get("causality") not in {"confirmed", "likely", "unknown"}:
                driver["causality"] = "unknown"
            normalized = _normalize_driver_claim_type(driver.get("claim_type"))
            if normalized:
                driver["claim_type"] = normalized
    catalysts = payload.get("catalysts")
    if isinstance(catalysts, list):
        for catalyst in catalysts:
            if isinstance(catalyst, dict):
                catalyst["claim_type"] = "event"
    risks = payload.get("risk_summary")
    if isinstance(risks, list):
        for risk in risks:
            if not isinstance(risk, dict):
                continue
            risk["claim_type"] = "risk"
            if risk.get("severity") not in {"low", "medium", "high"}:
                risk["severity"] = "medium"


def _repair_market_view_semantics(
    payload: dict[str, Any],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    market_view = payload.get("market_view")
    if not isinstance(market_view, dict):
        return
    neutral = {
        "macro_view": "宏觀方向證據不足，暫不形成方向判斷。",
        "technical_view": "技術證據不足，暫不形成方向判斷。",
        "risk_chair_view": "宏觀風險證據有限，維持中性觀察。",
    }
    for field, replacement in neutral.items():
        try:
            if field == "technical_view":
                _validate_market_technical_semantics(market_view, evidence_index)
            else:
                isolated = {
                    **market_view,
                    "macro_view": "",
                    "risk_chair_view": "",
                    field: market_view.get(field, ""),
                }
                _validate_macro_semantics(isolated, evidence_index)
        except (AssertionError, KeyError, TypeError, ValueError):
            market_view[field] = replacement


def _repair_watchlist_view(
    payload: dict[str, Any],
    *,
    sources: dict[str, dict[str, object]],
) -> None:
    view = payload.get("watchlist_view")
    if not isinstance(view, dict):
        view = {}
        payload["watchlist_view"] = view
    view["claim_type"] = "risk"
    if view.get("risk_level") not in {"low", "medium", "high"}:
        view["risk_level"] = "medium"
    try:
        _validate_narrative(view, fields=("summary",))
    except (AssertionError, KeyError, TypeError, ValueError):
        view["summary"] = "觀察清單風險證據有限，暫以中性風險處理。"
        view["risk_level"] = "medium"
    if "證據有限" in str(view.get("summary", "")) or "中性風險" in str(view.get("summary", "")):
        view["risk_level"] = "medium"
    if not sources:
        return
    try:
        _validate_claim_entry(view, sources=sources, allowed={"risk"})
    except (AssertionError, KeyError, TypeError, ValueError):
        source_ids = _fallback_claim_source_ids(sources, claim_type="risk")
        if source_ids:
            view["source_ids"] = source_ids
            view["summary"] = "觀察清單風險證據有限，暫以中性風險處理。"
            view["risk_level"] = "medium"


def _repair_per_ticker_items(
    payload: dict[str, Any],
    *,
    valid_symbols: set[str],
    sources: dict[str, dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    raw_items = payload.get("per_ticker")
    by_symbol: dict[str, dict[str, object]] = {}
    for item in raw_items if isinstance(raw_items, list) else []:
        if not isinstance(item, dict):
            continue
        symbol = str(item.get("symbol", "")).upper()
        if symbol not in valid_symbols or symbol in by_symbol:
            continue
        item["symbol"] = symbol
        _repair_per_ticker_item(item, symbol=symbol, sources=sources, evidence_index=evidence_index)
        by_symbol[symbol] = item
    for symbol in valid_symbols:
        if symbol not in by_symbol:
            by_symbol[symbol] = _insufficient_per_ticker_item(symbol)
    payload["per_ticker"] = [by_symbol[symbol] for symbol in sorted(by_symbol)]


def _repair_per_ticker_item(
    item: dict[str, object],
    *,
    symbol: str,
    sources: dict[str, dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    if item.get("qualitative_view") not in set(QUALITATIVE_VIEW_ENUM):
        item["qualitative_view"] = "neutral"
    if item.get("status") not in set(STATUS_ENUM):
        item["status"] = "supported" if item.get("evidence_refs") else "insufficient_evidence"
    try:
        _validate_narrative(item, fields=("thesis",))
        _validate_narrative_list(item.get("bull_points"), max_items=2)
        _validate_narrative_list(item.get("bear_points"), max_items=2)
        _validate_narrative_list(item.get("risk_flags"), max_items=2)
        _validate_per_ticker_catalysts(item.get("catalysts"))
        if item.get("status") != "supported":
            raise ValueError("per-ticker item declares insufficient evidence")
        if not _view_has_same_symbol_evidence(item, symbol=symbol, evidence_index=evidence_index):
            raise ValueError("per-ticker item lacks same-symbol evidence")
        if _cites_only_observation_only_evidence(item, evidence_index=evidence_index):
            raise ValueError("observation-only evidence cannot support a directional view")
        if sources:
            _validate_claim_entry(
                {**item, "claim_type": "mixed"},
                sources=sources,
                allowed={"mixed"},
                symbols={symbol},
            )
        if _unsupported_metric_language_reason(
            {
                "status": "supported",
                "view": item.get("thesis", ""),
                "evidence_refs": item.get("evidence_refs", []),
            },
            evidence_index=evidence_index,
        ):
            raise ValueError("unsupported metric language")
    except (AssertionError, KeyError, TypeError, ValueError):
        _mark_per_ticker_insufficient(item, symbol=symbol)


def _cites_only_observation_only_evidence(
    item: dict[str, object],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> bool:
    refs = item.get("evidence_refs")
    if not isinstance(refs, list) or not refs:
        return False
    return all(evidence_index.get(str(ref), {}).get("observation_only") is True for ref in refs)


def _validate_per_ticker_catalysts(value: object) -> None:
    if not isinstance(value, list) or len(value) > 2:
        raise ValueError("investment synthesis per-ticker catalysts is invalid")
    for catalyst in value:
        if not isinstance(catalyst, dict):
            raise ValueError("investment synthesis per-ticker catalyst must be an object")
        if not isinstance(catalyst.get("date"), str) or not catalyst["date"].strip():
            raise ValueError("investment synthesis per-ticker catalyst date is invalid")
        _validate_narrative(catalyst, fields=("title",))


def _mark_per_ticker_insufficient(item: dict[str, object], *, symbol: str) -> None:
    item["symbol"] = symbol
    item["status"] = "insufficient_evidence"
    item["qualitative_view"] = "neutral"
    item["thesis"] = "同標的證據不足，暫不形成質化判斷。"
    item["bull_points"] = []
    item["bear_points"] = []
    item["catalysts"] = []
    item["risk_flags"] = []
    item["evidence_refs"] = []
    item["source_ids"] = []
    item.pop("deterministic_facts", None)


def _insufficient_per_ticker_item(symbol: str) -> dict[str, object]:
    item: dict[str, object] = {}
    _mark_per_ticker_insufficient(item, symbol=symbol)
    return item


def _normalize_driver_claim_type(value: object) -> str | None:
    normalized = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
    normalized = {
        "news": "news_event",
        "event": "news_event",
        "market_event": "news_event",
    }.get(normalized, normalized)
    return normalized if normalized in {"market", "macro", "policy", "news_event"} else None


def _fallback_claim_source_ids(
    sources: dict[str, dict[str, object]],
    *,
    claim_type: str,
) -> list[str]:
    for source_id in sources:
        try:
            _validate_claim_entry(
                {"claim_type": claim_type, "source_ids": [source_id]},
                sources=sources,
                allowed={claim_type},
            )
        except (AssertionError, KeyError, TypeError, ValueError):
            continue
        return [source_id]
    return []


def _repair_market_drivers(
    payload: dict[str, Any],
    *,
    sources: dict[str, dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
    confirmed_source_ids: set[str],
) -> None:
    drivers = payload.get("market_drivers")
    if not isinstance(drivers, list):
        return
    kept = []
    for driver in drivers:
        if not isinstance(driver, dict):
            continue
        try:
            _validate_narrative(driver, fields=("claim",))
            _validate_evidence_refs(driver, evidence_index=evidence_index)
            if sources:
                _validate_claim_entry(
                    driver,
                    sources=sources,
                    allowed={"market", "macro", "policy", "news_event"},
                )
            if driver.get("causality") == "confirmed":
                source_ids = driver.get("source_ids")
                if not isinstance(source_ids, list) or not set(source_ids).intersection(
                    confirmed_source_ids
                ):
                    driver["causality"] = "likely"
        except (AssertionError, KeyError, TypeError, ValueError):
            continue
        kept.append(driver)
    payload["market_drivers"] = kept[:2]


def _drop_invalid_catalysts(
    payload: dict[str, Any],
    *,
    sources: dict[str, dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    catalysts = payload.get("catalysts")
    if not isinstance(catalysts, list):
        return
    kept = []
    for catalyst in catalysts:
        if not isinstance(catalyst, dict):
            continue
        try:
            _validate_narrative(catalyst, fields=("title",))
            _validate_evidence_refs(catalyst, evidence_index=evidence_index)
            raw_symbols = catalyst.get("symbols")
            symbols = (
                {str(symbol).upper() for symbol in raw_symbols}
                if isinstance(raw_symbols, list)
                else None
            )
            if sources:
                _validate_claim_entry(catalyst, sources=sources, allowed={"event"}, symbols=symbols)
            refs = [evidence_index.get(str(ref), {}) for ref in catalyst.get("evidence_refs", [])]
            if not any(ref.get("future_event") is True for ref in refs):
                raise ValueError("catalyst requires a future event source")
        except (AssertionError, KeyError, TypeError, ValueError):
            continue
        kept.append(catalyst)
    payload["catalysts"] = kept[:2]


def _drop_invalid_risks(
    payload: dict[str, Any],
    *,
    sources: dict[str, dict[str, object]],
) -> None:
    risks = payload.get("risk_summary")
    if not isinstance(risks, list):
        return
    kept = []
    for risk in risks:
        if not isinstance(risk, dict):
            continue
        try:
            _validate_narrative(risk, fields=("risk",))
            if sources:
                _validate_claim_entry(risk, sources=sources, allowed={"risk"})
        except (AssertionError, KeyError, TypeError, ValueError):
            continue
        kept.append(risk)
    payload["risk_summary"] = kept[:2]


def _derive_source_ids(
    value: object,
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    if isinstance(value, dict):
        refs = value.get("evidence_refs")
        if isinstance(refs, list):
            derived = list(
                dict.fromkeys(
                    source_id
                    for ref in refs
                    for source_id in evidence_index.get(str(ref), {}).get("source_ids", [])
                    if isinstance(source_id, str)
                )
            )
            supplied = value.get("source_ids")
            if supplied is not None and (
                not isinstance(supplied, list) or set(supplied) != set(derived)
            ):
                raise ValueError("source_ids do not match evidence_refs")
            value["source_ids"] = derived
        for child in value.values():
            _derive_source_ids(child, evidence_index=evidence_index)
    elif isinstance(value, list):
        for child in value:
            _derive_source_ids(child, evidence_index=evidence_index)


def _attach_deterministic_facts(
    payload: dict[str, Any],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    for item in payload.get("per_ticker", []):
        if not isinstance(item, dict):
            continue
        refs = item.get("evidence_refs")
        if not isinstance(refs, list):
            continue
        facts = [
            fact
            for ref in refs
            if (fact := _deterministic_fact_text(str(ref), evidence_index.get(str(ref), {})))
        ]
        if facts:
            item["deterministic_facts"] = list(dict.fromkeys(facts))[:3]


def _deterministic_fact_text(ref: str, evidence: dict[str, object]) -> str:
    value = evidence.get("value")
    if not isinstance(value, int | float):
        return ""
    if ref.endswith(":relative_strength_20d"):
        return f"20日相對報酬差 {float(value):+.2f} 個百分點。"
    if ref.endswith(":return_20d"):
        return f"20日報酬 {float(value):+.2f}%。"
    if ref.endswith(":return_1d"):
        return f"1日報酬 {float(value):+.2f}%。"
    if ref.startswith("macro:VIXCLS:change"):
        return f"VIX 變化 {float(value):+.2f} 點。"
    if ref.startswith("macro:") and ref.endswith(":change"):
        series = ref.split(":")[1]
        return f"{series} 變化 {float(value):+.2f}。"
    if ref.startswith("macro:") and ref.endswith(":level"):
        series = ref.split(":")[1]
        return f"{series} 最新值 {float(value):.2f}。"
    if ref.endswith(":revenue_yoy_pct"):
        return f"營收年增 {float(value):+.2f}%。"
    if ref.endswith(":eps_yoy_pct"):
        return f"EPS 年增 {float(value):+.2f}%。"
    return ""


def _view_has_same_symbol_evidence(
    value: dict[str, object],
    *,
    symbol: str,
    evidence_index: dict[str, dict[str, object]],
) -> bool:
    refs = value.get("evidence_refs")
    if not isinstance(refs, list):
        return False
    return any(
        str(evidence_index.get(str(ref), {}).get("symbol", "")).upper() == symbol for ref in refs
    )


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
    _validate_claim_entry(
        {"claim_type": "market", "source_ids": payload["market_view"]["source_ids"]},
        sources=sources,
        allowed={"market"},
    )
    for item in payload["market_drivers"]:
        _validate_claim_entry(
            item,
            sources=sources,
            allowed={"market", "macro", "policy", "news_event"},
        )
    _validate_claim_entry(payload["watchlist_view"], sources=sources, allowed={"risk"})
    for item in payload["per_ticker"]:
        if item.get("status") == "insufficient_evidence":
            continue
        symbols = {str(item.get("symbol", "")).upper()}
        _validate_claim_entry(
            {**item, "claim_type": "mixed"},
            sources=sources,
            allowed={"mixed"},
            symbols=symbols,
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


def validate_investment_evidence(
    payload: dict[str, Any],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    _validate_evidence_refs(payload, evidence_index=evidence_index)
    market_view = payload.get("market_view")
    per_ticker = payload.get("per_ticker")
    if not isinstance(market_view, dict) or not isinstance(per_ticker, list):
        raise ValueError("investment synthesis contract is invalid")
    for field in ("macro_view", "technical_view", "risk_chair_view", "evidence_refs"):
        if field not in market_view:
            raise ValueError("investment synthesis market view is incomplete")
    for item in per_ticker:
        if not isinstance(item, dict):
            raise ValueError("investment synthesis per-ticker item is invalid")
        _validate_per_ticker_item(item, evidence_index=evidence_index)
    _validate_macro_semantics(market_view, evidence_index)
    _validate_market_technical_semantics(market_view, evidence_index)
    _validate_relative_strength_language(market_view, per_ticker, evidence_index)
    _validate_metric_language(per_ticker, evidence_index)
    for catalyst in payload.get("catalysts", []):
        if not isinstance(catalyst, dict):
            continue
        refs = [evidence_index.get(str(ref), {}) for ref in catalyst.get("evidence_refs", [])]
        if not any(ref.get("future_event") is True for ref in refs):
            raise ValueError("catalyst requires a future event source")


def _validate_per_ticker_item(
    item: dict[str, object],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    symbol = str(item.get("symbol", "")).upper()
    if item.get("qualitative_view") not in set(QUALITATIVE_VIEW_ENUM):
        raise ValueError("investment synthesis qualitative_view is invalid")
    refs = item.get("evidence_refs")
    source_ids = item.get("source_ids")
    if item.get("status") == "insufficient_evidence":
        if refs or source_ids:
            raise ValueError("insufficient evidence per-ticker item must not cite evidence")
        if (
            item.get("qualitative_view") != "neutral"
            or item.get("bull_points")
            or item.get("bear_points")
        ):
            raise ValueError("insufficient evidence per-ticker item must stay neutral")
        _validate_narrative(item, fields=("thesis",))
        return
    if item.get("status") != "supported":
        raise ValueError("investment synthesis per-ticker status is invalid")
    _validate_narrative(item, fields=("thesis",))
    _validate_narrative_list(item.get("bull_points"), max_items=2)
    _validate_narrative_list(item.get("bear_points"), max_items=2)
    _validate_narrative_list(item.get("risk_flags"), max_items=2)
    _validate_per_ticker_catalysts(item.get("catalysts"))
    if not refs or not source_ids:
        raise ValueError("supported per-ticker item requires evidence")
    _validate_role_evidence(item, role="mixed", symbol=symbol, evidence_index=evidence_index)
    if _cites_only_observation_only_evidence(item, evidence_index=evidence_index):
        raise ValueError("observation-only evidence cannot support a directional view")


def _validate_narrative_list(values: object, *, max_items: int) -> None:
    if not isinstance(values, list) or len(values) > max_items:
        raise ValueError("investment synthesis narrative list is invalid")
    for text in values:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("investment synthesis narrative list item must be text")
        if len(text) > SHORT_TEXT_MAX_LENGTH:
            raise ValueError("investment synthesis narrative list item exceeds length limit")
        if not re.search("[㐀-鿿]", text):
            raise ValueError("investment synthesis narrative list item must use Chinese")


def _validate_role_evidence(
    value: dict[str, object],
    *,
    role: str,
    symbol: str,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    refs = value.get("evidence_refs")
    source_ids = value.get("source_ids")
    if not isinstance(refs, list) or not refs or not isinstance(source_ids, list) or not source_ids:
        raise ValueError("investment synthesis role evidence is missing")
    supported_sources: set[str] = set()
    for ref in refs:
        evidence = evidence_index.get(str(ref))
        if evidence is None:
            raise ValueError(f"unknown evidence ref: {ref}")
        roles = evidence.get("roles")
        if not isinstance(roles, list) or role not in roles:
            raise ValueError("claim source is not eligible for role")
        evidence_symbol = evidence.get("symbol")
        if evidence_symbol and str(evidence_symbol).upper() != symbol:
            raise ValueError(
                "claim evidence crosses ticker boundary: "
                f"role={role}, symbol={symbol}, ref={ref}, evidence_symbol={evidence_symbol}"
            )
        supported_sources.update(str(item) for item in evidence.get("source_ids", []))
    if not set(str(item) for item in source_ids).issubset(supported_sources):
        raise ValueError("claim source is not eligible for evidence")


def _validate_macro_semantics(
    market_view: dict[str, object],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    refs = [str(ref) for ref in market_view.get("evidence_refs", [])]
    cited = [evidence_index[ref] for ref in refs if ref in evidence_index]
    risk_on_terms = (
        "risk-on",
        "風險偏好上升",
        "風險偏好改善",
        "偏向風險偏好",
        "風險環境偏多",
        "支撐風險資產",
    )
    direction_terms = ("上升", "下降", "增加", "減少", "走高", "走低", "回落")
    texts = [
        str(market_view.get(field, ""))
        for field in ("macro_view", "risk_chair_view")
        if str(market_view.get(field, "")).strip()
    ]
    for text in texts:
        if "VIX" in text.upper() and any(term in text for term in direction_terms):
            if "macro:VIXCLS:change" not in refs:
                raise ValueError("VIX direction requires change evidence")
        yield_terms = ("10年", "十年", "2年", "兩年", "殖利率", "收益率", "曲線")
        if any(term in text for term in yield_terms):
            if any(term in text for term in direction_terms) and not any(
                ref in refs
                for ref in ("macro:DGS2:change", "macro:DGS10:change", "macro:T10Y2Y:change")
            ):
                raise ValueError("yield direction requires change evidence")
    yield_refs = ("macro:DGS2:change", "macro:DGS10:change", "macro:T10Y2Y:change")
    if any(ref.startswith(yield_refs) for ref in refs):
        if cited and all(item.get("observation_only") is True for item in cited):
            if any(any(term in text for term in risk_on_terms) for text in texts):
                raise ValueError(
                    "yield change cannot imply risk-on without growth/inflation evidence"
                )
    rate_change_refs = ("macro:DGS2:change", "macro:DGS10:change")
    if any(
        ref in evidence_index and _number(evidence_index[ref].get("value")) > 0
        for ref in rate_change_refs
        if ref in refs
    ) and any(any(term in text for term in risk_on_terms) for text in texts):
        raise ValueError("rising rates cannot imply improving risk appetite")
    if "macro:VIXCLS:change" in refs and any(
        any(term in text for term in risk_on_terms) for text in texts
    ):
        if _number(evidence_index["macro:VIXCLS:change"].get("value")) > 0:
            raise ValueError("rising VIX cannot imply improving risk appetite")


def _validate_market_technical_semantics(
    market_view: dict[str, object],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    text = str(market_view.get("technical_view", "")).strip()
    if not text or "技術證據不足" in text:
        return
    refs = [str(ref) for ref in market_view.get("evidence_refs", [])]
    technical_refs = [
        ref
        for ref in refs
        if ref in evidence_index and "technical" in evidence_index[ref].get("roles", [])
    ]
    if not technical_refs:
        raise ValueError("market technical view requires technical evidence")
    known_symbols = {
        str(item.get("symbol", "")).upper()
        for item in evidence_index.values()
        if item.get("symbol")
    }
    mentioned_symbols = {
        symbol
        for symbol in known_symbols
        if re.search(rf"(?<![A-Z0-9]){re.escape(symbol)}(?![A-Z0-9])", text.upper())
    }
    cited_symbols = {str(evidence_index[ref].get("symbol", "")).upper() for ref in technical_refs}
    if not mentioned_symbols.issubset(cited_symbols):
        raise ValueError("market technical view evidence does not match named ticker")


def _validate_relative_strength_language(
    market_view: dict[str, object],
    per_ticker: list[dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    values: list[dict[str, object]] = [
        {"view": market_view.get(field), "evidence_refs": market_view.get("evidence_refs", [])}
        for field in ("macro_view", "technical_view", "risk_chair_view")
    ]
    for item in per_ticker:
        refs = item.get("evidence_refs", [])
        for text in (
            item.get("thesis", ""),
            *item.get("bull_points", []),
            *item.get("bear_points", []),
            *item.get("risk_flags", []),
        ):
            values.append({"view": text, "evidence_refs": refs})
    ratio_pattern = re.compile(
        r"(相對強弱|relative strength).{0,12}(低於|高於|小於|大於|below|above)\s*1",
        re.I,
    )
    for value in values:
        text = str(value.get("view", ""))
        if ratio_pattern.search(text):
            raise ValueError("relative strength is a return spread, not a ratio")
        refs = [str(ref) for ref in value.get("evidence_refs", [])]
        if "相對強弱" in text and any(
            ref == "technical:SPY:relative_strength_20d"
            or (
                ref in evidence_index
                and evidence_index[ref].get("symbol") == "SPY"
                and ref.endswith(":relative_strength_20d")
            )
            for ref in refs
        ):
            raise ValueError("SPY relative strength must use return or trend wording")


def _validate_metric_language(
    per_ticker: list[dict[str, object]],
    evidence_index: dict[str, dict[str, object]],
) -> None:
    for item in per_ticker:
        if item.get("status") == "insufficient_evidence":
            continue
        refs = item.get("evidence_refs", [])
        texts = (item.get("thesis", ""), *item.get("bull_points", []), *item.get("bear_points", []))
        for text in texts:
            reason = _unsupported_metric_language_reason(
                {"status": "supported", "view": text, "evidence_refs": refs},
                evidence_index=evidence_index,
            )
            if reason:
                raise ValueError(reason)


def _unsupported_metric_language_reason(
    value: dict[str, object],
    *,
    evidence_index: dict[str, dict[str, object]],
) -> str | None:
    if value.get("status") == "insufficient_evidence":
        return None
    valuation_terms = ("便宜", "昂貴", "高估", "低估")
    growth_terms = ("強勁", "高成長")
    text = str(value.get("view", ""))
    terms = valuation_terms if any(term in text for term in valuation_terms) else growth_terms
    if not any(term in text for term in terms):
        return None
    refs = [(str(ref), evidence_index.get(str(ref), {})) for ref in value.get("evidence_refs", [])]
    if any(
        ref_id.startswith("fundamental:")
        and isinstance(ref.get("value"), int | float)
        and ref.get("comparator")
        for ref_id, ref in refs
    ):
        return None
    label = "valuation" if terms is valuation_terms else "growth"
    return f"{label} language requires fundamental comparator"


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
        "risk_chair": {
            "market",
            "macro",
            "fundamentals",
            "news",
            "event",
            "filing",
            "research",
        },
        "risk": {"market", "macro", "news", "event", "research"},
    }[claim_type]
    invalid = [
        f"{source.get('id')}:{source.get('source_type')}"
        for source in cited
        if str(source.get("source_type")) not in eligible_types
    ]
    if not cited or invalid:
        details = ",".join(invalid) if invalid else "no valid source"
        raise ValueError(f"claim source is not eligible for claim_type {claim_type}: {details}")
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
            cited_symbols = sorted({symbol for values in source_symbols for symbol in values})
            raise ValueError(
                "claim source does not match ticker symbol "
                f"{sorted(symbols)}; cited symbols={cited_symbols}"
            )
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
        for field in (
            "claim",
            "summary",
            "view",
            "conclusion",
            "catalyst",
            "reason",
            "title",
        )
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
        limit = (
            SHORT_TEXT_MAX_LENGTH
            if field in {"view", "risk_note", "conclusion", "unresolved_unknown"}
            else NARRATIVE_MAX_LENGTH
        )
        if len(text) > limit:
            raise ValueError(f"investment synthesis field {field} exceeds length limit")
        if not re.search(r"[㐀-鿿]", text):
            raise ValueError(f"investment synthesis field {field} must use Traditional Chinese")


def _validate_source_ids(value: object, *, valid_source_ids: set[str]) -> None:
    if isinstance(value, dict):
        if "source_ids" in value:
            source_ids = value["source_ids"]
            if not isinstance(source_ids, list):
                raise ValueError("every investment judgment requires source_ids")
            if not source_ids and value.get("status") != "insufficient_evidence":
                raise ValueError("every investment judgment requires source_ids")
            for source_id in source_ids:
                if source_id not in valid_source_ids:
                    raise ValueError(f"unknown source id: {source_id}")
        for child in value.values():
            _validate_source_ids(child, valid_source_ids=valid_source_ids)
    elif isinstance(value, list):
        for child in value:
            _validate_source_ids(child, valid_source_ids=valid_source_ids)


def _validate_evidence_refs(
    value: object,
    *,
    evidence_index: dict[str, dict[str, object]],
) -> None:
    if isinstance(value, dict):
        if "evidence_refs" in value:
            refs = value["evidence_refs"]
            if not isinstance(refs, list):
                raise ValueError("investment synthesis evidence_refs is invalid")
            if not refs and value.get("status") != "insufficient_evidence":
                raise ValueError("every investment judgment requires evidence_refs")
            for ref in refs:
                if str(ref) not in evidence_index:
                    raise ValueError(f"unknown evidence ref: {ref}")
        for child in value.values():
            _validate_evidence_refs(child, evidence_index=evidence_index)
    elif isinstance(value, list):
        for child in value:
            _validate_evidence_refs(child, evidence_index=evidence_index)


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


def _compact_ticker(row: dict[str, object]) -> dict[str, object]:
    return {
        "s": row.get("symbol"),
        "q": row.get("quant_stance", row.get("stance")),
        "v": row.get("score"),
        "c": row.get("confidence"),
    }


def _compact_market_overview(
    value: object,
    *,
    allowed_source_ids: set[str] | None = None,
) -> dict[str, object]:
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
            and (
                allowed_source_ids is None
                or (isinstance(values, dict) and str(values.get("source_id")) in allowed_source_ids)
            )
        },
    }


def _select_prompt_sources(
    payload: dict[str, object],
    *,
    tickers: list[dict[str, object]],
    ticker_symbols: list[str],
    limit: int | None = None,
    text_limit: int = 50,
) -> list[dict[str, object]]:
    catalog = [source for source in payload.get("source_catalog", []) if isinstance(source, dict)]
    by_id = {str(source["id"]): source for source in catalog if isinstance(source.get("id"), str)}
    resolved_limit = limit if limit is not None else max(6, 6 * max(1, len(ticker_symbols)))
    selected_ids: list[str] = []

    def add(source_id: object) -> None:
        normalized = str(source_id)
        under_limit = len(selected_ids) < resolved_limit
        if normalized in by_id and normalized not in selected_ids and under_limit:
            selected_ids.append(normalized)

    for symbol in ticker_symbols:
        row = next(
            (r for r in tickers if str(r.get("symbol", "")).upper() == symbol),
            None,
        )
        if row is None:
            continue
        for category in ("technical", "fundamental", "news_event"):
            source = next(
                (
                    candidate
                    for candidate in catalog
                    if _source_supports_role(candidate, symbol=symbol, role=category)
                ),
                None,
            )
            if source is not None:
                add(source.get("id"))

    for source in catalog:
        if _source_supports_role(source, symbol="SPY", role="technical"):
            add(source.get("id"))
            break
    market = payload.get("market_overview")
    macro = market.get("macro") if isinstance(market, dict) else None
    if isinstance(macro, dict):
        vix = macro.get("VIXCLS")
        if isinstance(vix, dict):
            add(vix.get("source_id"))
        for series in ("DGS10", "T10Y2Y", "DGS2"):
            values = macro.get(series)
            if isinstance(values, dict) and values.get("source_id") in by_id:
                add(values.get("source_id"))
                break

    for symbol in ticker_symbols:
        row = next(
            (r for r in tickers if str(r.get("symbol", "")).upper() == symbol),
            None,
        )
        if row is None:
            continue
        for source_id in row.get("source_ids", []):
            source = by_id.get(str(source_id))
            if source is not None and source.get("source_type") in {"news", "event", "filing"}:
                if not _source_supports_role(source, symbol=symbol, role="news_event"):
                    continue
            if source is not None and _prompt_source_is_claim_eligible(source):
                add(source_id)

    for source in catalog:
        source_type = source.get("source_type")
        if source_type == "macro" or (
            source_type in {"event", "news", "filing"}
            and any(
                _source_supports_role(source, symbol=symbol, role="news_event")
                for symbol in ticker_symbols
            )
        ):
            add(source.get("id"))

    for source in catalog:
        if source.get("source_type") in {"news", "event", "filing", "fundamentals", "market"}:
            symbols = {str(value).upper() for value in source.get("symbols", [])}
            if symbols and not ({"SPY", *ticker_symbols} & symbols):
                continue
        if source.get("source_type") in {"news", "event", "filing"} and ticker_symbols:
            if not any(
                _source_supports_role(source, symbol=symbol, role="news_event")
                for symbol in ticker_symbols
            ):
                continue
        add(source.get("id"))
    return [_compact_source(by_id[source_id], text_limit=text_limit) for source_id in selected_ids]


def _source_supports_role(
    source: dict[str, object],
    *,
    symbol: str,
    role: str,
) -> bool:
    symbols = {str(value).upper() for value in source.get("symbols", [])}
    if symbol not in symbols:
        return False
    source_type = str(source.get("source_type", ""))
    if role == "technical":
        return source_type == "market"
    if role == "fundamental":
        return source_type == "fundamentals" and source.get("period_valid") is True
    if role == "news_event":
        subject_symbol = str(source.get("subject_symbol", "")).upper()
        if not subject_symbol and len(symbols) == 1:
            subject_symbol = next(iter(symbols))
        return (
            source_type in {"news", "event", "filing"}
            and source.get("subject_status") == "confirmed"
            and source.get("observation_only") is not True
            and subject_symbol == symbol
        )
    return False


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


def _compact_source(source: dict[str, object], *, text_limit: int = 50) -> dict[str, object]:
    source_type = source.get("source_type")
    compact: dict[str, object] = {
        "id": source.get("id"),
        "type": source_type,
    }
    if source_type not in {"market", "macro", "fundamentals"}:
        compact["text"] = _short_text(
            f"{source.get('title', '')}: {source.get('summary', '')}", text_limit
        )
    if source.get("published_at"):
        compact["date"] = source["published_at"]
    if isinstance(source.get("symbols"), list) and source["symbols"]:
        compact["symbols"] = source["symbols"][:3]
    if source.get("causal_link_explicit") is True:
        compact["causal"] = True
    for field in (
        "subject_symbol",
        "subject_status",
        "event_date",
        "future_event",
        "observation_only",
    ):
        if source.get(field) not in {None, "", False}:
            compact[field] = source[field]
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


def _all_ticker_symbols(payload: dict[str, object]) -> list[str]:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    symbols: list[str] = []
    for row in tickers:
        symbol = str(row.get("symbol", "")).upper()
        if symbol and symbol not in symbols:
            symbols.append(symbol)
    return symbols


def _ranked_ticker_symbols(
    payload: dict[str, object],
    symbols: list[str],
    *,
    limit: int,
) -> list[str]:
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    support = _role_support_matrix(payload, tickers=tickers)
    eligible = [
        row for row in tickers if len(support.get(str(row.get("symbol", "")).upper(), set())) >= 2
    ]
    ranked = sorted(
        eligible,
        key=lambda row: (
            len(support.get(str(row.get("symbol", "")).upper(), set())),
            abs(_number(row.get("score"))) * _number(row.get("confidence")),
        ),
        reverse=True,
    )
    ranked_symbols = [str(row.get("symbol", "")).upper() for row in ranked]
    allowed = set(symbols)
    return [symbol for symbol in ranked_symbols if symbol in allowed][:limit]


def _role_support_matrix(
    payload: dict[str, object],
    *,
    tickers: list[dict[str, object]],
) -> dict[str, set[str]]:
    catalog = [source for source in payload.get("source_catalog", []) if isinstance(source, dict)]
    matrix: dict[str, set[str]] = {}
    for row in tickers:
        symbol = str(row.get("symbol", "")).upper()
        roles: set[str] = set()
        metrics = row.get("market_metrics")
        if (
            isinstance(metrics, dict)
            and "return_20d" in metrics
            and any(
                _source_supports_role(source, symbol=symbol, role="technical") for source in catalog
            )
        ):
            roles.add("technical")
        fundamentals = row.get("fundamentals")
        if (
            isinstance(fundamentals, dict)
            and any(metric in fundamentals for metric in ("revenue_yoy_pct", "eps_yoy_pct"))
            and any(
                _source_supports_role(source, symbol=symbol, role="fundamental")
                for source in catalog
            )
        ):
            roles.add("fundamental")
        if any(
            _source_supports_role(source, symbol=symbol, role="news_event") for source in catalog
        ):
            roles.add("news_event")
        matrix[symbol] = roles
    return matrix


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
