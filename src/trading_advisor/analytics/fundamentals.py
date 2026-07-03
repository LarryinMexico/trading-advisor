from __future__ import annotations

import re
from dataclasses import replace
from datetime import date, datetime
from typing import Any

from trading_advisor.models import FundamentalSnapshot

DURATION_TAGS = {
    "revenue": {
        "us-gaap": ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax"),
        "ifrs-full": ("Revenue",),
    },
    "net_income": {"us-gaap": ("NetIncomeLoss",), "ifrs-full": ("ProfitLoss",)},
    "diluted_eps": {
        "us-gaap": ("EarningsPerShareDiluted",),
        "ifrs-full": ("DilutedEarningsLossPerShare", "EarningsPerShareDiluted"),
    },
    "operating_cash_flow": {
        "us-gaap": ("NetCashProvidedByUsedInOperatingActivities",),
        "ifrs-full": ("CashFlowsFromUsedInOperatingActivities",),
    },
    "capex": {
        "us-gaap": ("PaymentsToAcquirePropertyPlantAndEquipment",),
        "ifrs-full": ("PurchaseOfPropertyPlantAndEquipment",),
    },
    "gross_profit": {"us-gaap": ("GrossProfit",), "ifrs-full": ("GrossProfit",)},
    "operating_income": {
        "us-gaap": ("OperatingIncomeLoss",),
        "ifrs-full": ("ProfitLossFromOperatingActivities",),
    },
}

INSTANT_TAGS = {
    "cash": {
        "us-gaap": (
            "CashAndCashEquivalentsAtCarryingValue",
            "CashAndCashEquivalentsAndShortTermInvestments",
        ),
        "ifrs-full": ("CashAndCashEquivalents",),
    },
    "debt": {
        "us-gaap": ("LongTermDebt", "LongTermDebtAndFinanceLeaseObligationsCurrent"),
        "ifrs-full": ("Borrowings", "CurrentBorrowings"),
    },
}


def build_fundamental_snapshot(
    symbol: str,
    companyfacts: dict[str, object],
    *,
    market_cap_millions: float | None = None,
    fetched_at: str | None = None,
    source_item_id: str | None = None,
) -> FundamentalSnapshot | None:
    facts = companyfacts.get("facts")
    if not isinstance(facts, dict):
        return None
    taxonomy = next(
        (name for name in ("us-gaap", "ifrs-full") if isinstance(facts.get(name), dict)),
        None,
    )
    if taxonomy is None:
        return None
    taxonomy_facts = facts[taxonomy]
    assert isinstance(taxonomy_facts, dict)
    series = {
        name: _duration_series(taxonomy_facts, DURATION_TAGS[name][taxonomy])
        for name in DURATION_TAGS
    }
    revenue_values, period_type = _aligned_duration(series["revenue"])
    if not revenue_values:
        return None
    period_end = max(str(value["end"]) for value in revenue_values)
    metrics: dict[str, float | None] = {}
    aligned: dict[str, list[dict[str, Any]]] = {"revenue": revenue_values}
    for name, values in series.items():
        aligned[name] = _select_same_periods(values, revenue_values, period_type=period_type)
        metrics[f"{name}_ttm"] = _sum_values(aligned[name])
    metrics["revenue_yoy_pct"] = _year_over_year(series["revenue"], revenue_values[-1])
    metrics["eps_yoy_pct"] = _year_over_year(series["diluted_eps"], _last(aligned["diluted_eps"]))

    cash = _latest_instant(taxonomy_facts, INSTANT_TAGS["cash"][taxonomy])
    debt_values = _latest_instant_values(taxonomy_facts, INSTANT_TAGS["debt"][taxonomy])
    debt = sum(debt_values) if debt_values else None
    metrics["cash"] = cash
    metrics["debt"] = debt
    metrics["net_cash"] = cash - debt if cash is not None and debt is not None else None
    ocf = metrics.get("operating_cash_flow_ttm")
    capex = metrics.get("capex_ttm")
    metrics["free_cash_flow_ttm"] = (
        ocf - abs(capex) if ocf is not None and capex is not None else None
    )
    revenue = metrics.get("revenue_ttm")
    gross_profit = metrics.get("gross_profit_ttm")
    operating_income = metrics.get("operating_income_ttm")
    net_income = metrics.get("net_income_ttm")
    metrics["gross_margin_pct"] = _ratio(gross_profit, revenue, percent=True)
    metrics["operating_margin_pct"] = _ratio(operating_income, revenue, percent=True)
    if market_cap_millions is not None and market_cap_millions > 0:
        market_cap = market_cap_millions * 1_000_000
        metrics["market_cap"] = market_cap
        metrics["price_to_sales"] = _ratio(market_cap, revenue)
        metrics["price_to_earnings"] = _ratio(market_cap, net_income)
        metrics["free_cash_flow_yield_pct"] = _ratio(
            metrics.get("free_cash_flow_ttm"), market_cap, percent=True
        )
    else:
        metrics["market_cap"] = None
        metrics["price_to_sales"] = None
        metrics["price_to_earnings"] = None
        metrics["free_cash_flow_yield_pct"] = None
    created = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    normalized = symbol.strip().upper()
    return FundamentalSnapshot(
        id=f"fundamental-{normalized.lower()}-{period_end}",
        symbol=normalized,
        period_end=period_end,
        period_type=period_type,
        taxonomy=taxonomy,
        currency="USD",
        metrics=metrics,
        source_item_id=source_item_id,
        created_at=created,
    )


def enrich_snapshot_valuation(
    snapshot: FundamentalSnapshot,
    *,
    market_cap_millions: float | None,
) -> FundamentalSnapshot:
    if market_cap_millions is None or market_cap_millions <= 0:
        return snapshot
    metrics = dict(snapshot.metrics)
    market_cap = market_cap_millions * 1_000_000
    metrics["market_cap"] = market_cap
    metrics["price_to_sales"] = _ratio(market_cap, metrics.get("revenue_ttm"))
    metrics["price_to_earnings"] = _ratio(market_cap, metrics.get("net_income_ttm"))
    metrics["free_cash_flow_yield_pct"] = _ratio(
        metrics.get("free_cash_flow_ttm"), market_cap, percent=True
    )
    return replace(snapshot, metrics=metrics)


def _duration_series(facts: dict[str, object], tags: tuple[str, ...]) -> list[dict[str, Any]]:
    for tag in tags:
        fact = facts.get(tag)
        if not isinstance(fact, dict) or not isinstance(fact.get("units"), dict):
            continue
        units = fact["units"]
        assert isinstance(units, dict)
        values = units.get("USD") or units.get("USD/shares")
        if not isinstance(values, list):
            continue
        valid = [value for value in values if _valid_duration(value)]
        if valid:
            return _dedupe_periods(valid)
    return []


def _valid_duration(value: object) -> bool:
    if not isinstance(value, dict) or value.get("val") is None:
        return False
    start = _date(value.get("start"))
    end = _date(value.get("end"))
    return start is not None and end is not None and end >= start


def _dedupe_periods(values: list[dict[str, Any]]) -> list[dict[str, Any]]:
    best: dict[tuple[str, str], dict[str, Any]] = {}
    for value in values:
        key = (str(value.get("start")), str(value.get("end")))
        if key not in best or str(value.get("filed", "")) > str(best[key].get("filed", "")):
            best[key] = value
    return sorted(best.values(), key=lambda value: str(value.get("end", "")))


def _aligned_duration(
    values: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], str]:
    quarters = [value for value in values if _is_quarter(value)]
    if len(quarters) >= 4:
        return quarters[-4:], "ttm"
    annual = [value for value in values if _is_annual(value)]
    if annual:
        return [annual[-1]], "annual"
    return [], "unavailable"


def _select_same_periods(
    values: list[dict[str, Any]],
    reference: list[dict[str, Any]],
    *,
    period_type: str,
) -> list[dict[str, Any]]:
    ends = {str(value.get("end")) for value in reference}
    candidates = [
        value
        for value in values
        if str(value.get("end")) in ends
        and (
            (_is_quarter(value) and period_type == "ttm")
            or (_is_annual(value) and period_type == "annual")
        )
    ]
    return sorted(candidates, key=lambda value: str(value.get("end", "")))


def _is_quarter(value: dict[str, Any]) -> bool:
    frame = str(value.get("frame", ""))
    if re.fullmatch(r"CY\d{4}Q[1-4]", frame):
        return True
    start = _date(value.get("start"))
    end = _date(value.get("end"))
    return bool(start and end and 60 <= (end - start).days <= 120)


def _is_annual(value: dict[str, Any]) -> bool:
    start = _date(value.get("start"))
    end = _date(value.get("end"))
    return bool(start and end and 300 <= (end - start).days <= 400)


def _year_over_year(values: list[dict[str, Any]], latest: dict[str, Any] | None) -> float | None:
    if latest is None or not _is_quarter(latest):
        return None
    latest_end = _date(latest.get("end"))
    if latest_end is None:
        return None
    comparisons = [
        value
        for value in values
        if _is_quarter(value)
        and (end := _date(value.get("end"))) is not None
        and 330 <= (latest_end - end).days <= 400
    ]
    if not comparisons:
        return None
    prior = comparisons[-1]
    prior_value = float(prior["val"])
    return ((float(latest["val"]) / prior_value) - 1) * 100 if prior_value else None


def _latest_instant(facts: dict[str, object], tags: tuple[str, ...]) -> float | None:
    values = _latest_instant_values(facts, tags)
    return values[0] if values else None


def _latest_instant_values(facts: dict[str, object], tags: tuple[str, ...]) -> list[float]:
    values: list[tuple[str, float]] = []
    for tag in tags:
        fact = facts.get(tag)
        if not isinstance(fact, dict) or not isinstance(fact.get("units"), dict):
            continue
        units = fact["units"]
        assert isinstance(units, dict)
        raw_values = units.get("USD")
        if not isinstance(raw_values, list):
            continue
        valid = [
            value
            for value in raw_values
            if isinstance(value, dict) and value.get("val") is not None and value.get("end")
        ]
        if valid:
            latest = max(valid, key=lambda value: (str(value.get("end")), str(value.get("filed"))))
            values.append((str(latest["end"]), float(latest["val"])))
    if not values:
        return []
    latest_end = max(end for end, _value in values)
    return [value for end, value in values if end == latest_end]


def _sum_values(values: list[dict[str, Any]]) -> float | None:
    return sum(float(value["val"]) for value in values) if values else None


def _ratio(
    numerator: float | None,
    denominator: float | None,
    *,
    percent: bool = False,
) -> float | None:
    if numerator is None or denominator in {None, 0}:
        return None
    result = numerator / denominator
    return result * 100 if percent else result


def _last(values: list[dict[str, Any]]) -> dict[str, Any] | None:
    return values[-1] if values else None


def _date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None
