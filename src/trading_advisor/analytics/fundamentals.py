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
    "total_assets": {
        "us-gaap": ("Assets",),
        "ifrs-full": ("Assets",),
    },
}


def build_fundamental_snapshot(
    symbol: str,
    companyfacts: dict[str, object],
    *,
    market_cap_millions: float | None = None,
    fetched_at: str | None = None,
    source_item_id: str | None = None,
    period_end_hint: str | None = None,
    as_of_date: str | None = None,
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
    revenue_values, period_type = _aligned_duration(
        series["revenue"],
        period_end_hint=period_end_hint,
    )
    if not revenue_values:
        return None
    period_end = max(str(value["end"]) for value in revenue_values)
    metrics: dict[str, float | None] = {}
    provenance: dict[str, dict[str, object]] = {}
    aligned: dict[str, list[dict[str, Any]]] = {"revenue": revenue_values}
    for name, values in series.items():
        aligned[name] = _select_same_periods(values, revenue_values, period_type=period_type)
        metric_name = f"{name}_ttm"
        metrics[metric_name] = _sum_values(aligned[name])
        if aligned[name]:
            provenance[metric_name] = _duration_provenance(
                aligned[name],
                taxonomy=taxonomy,
                source_item_id=source_item_id,
            )
    metrics["revenue_yoy_pct"] = _year_over_year(series["revenue"], revenue_values[-1])
    metrics["eps_yoy_pct"] = _year_over_year(series["diluted_eps"], _last(aligned["diluted_eps"]))

    cash_values = _latest_instant_values(
        taxonomy_facts,
        INSTANT_TAGS["cash"][taxonomy],
        period_end=period_end,
    )
    cash = cash_values[0]["value"] if cash_values else None
    debt_entries = _latest_instant_values(
        taxonomy_facts,
        INSTANT_TAGS["debt"][taxonomy],
        period_end=period_end,
    )
    debt_values = [entry["value"] for entry in debt_entries]
    debt = sum(debt_values) if debt_values else None
    metrics["cash"] = cash
    metrics["debt"] = debt
    metrics["net_cash"] = cash - debt if cash is not None and debt is not None else None
    if cash_values:
        provenance["cash"] = _instant_provenance(
            cash_values,
            taxonomy=taxonomy,
            source_item_id=source_item_id,
        )
    if debt_entries:
        provenance["debt"] = _instant_provenance(
            debt_entries,
            taxonomy=taxonomy,
            source_item_id=source_item_id,
        )
    total_assets_values = _latest_instant_values(
        taxonomy_facts,
        INSTANT_TAGS["total_assets"][taxonomy],
        period_end=period_end,
    )
    total_assets = total_assets_values[0]["value"] if total_assets_values else None
    metrics["total_assets"] = total_assets
    if total_assets_values:
        provenance["total_assets"] = _instant_provenance(
            total_assets_values,
            taxonomy=taxonomy,
            source_item_id=source_item_id,
        )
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
    # Novy-Marx gross-profitability (GP/assets); ROA is a fallback quality
    # proxy when gross profit isn't reported (e.g. financials, some ETFs).
    metrics["gross_profit_to_assets_pct"] = _ratio(gross_profit, total_assets, percent=True)
    metrics["roa_pct"] = _ratio(net_income, total_assets, percent=True)
    metrics["net_cash_to_assets_pct"] = _ratio(metrics.get("net_cash"), total_assets, percent=True)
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
    provenance = {
        name: {
            **details,
            "provider": "sec",
            "fetched_at": created,
        }
        for name, details in provenance.items()
    }
    stale = _is_stale_period(period_end, period_type=period_type, as_of_date=as_of_date)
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
        metric_provenance=provenance,
        is_stale=stale,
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
    candidates: list[dict[str, Any]] = []
    for tag in tags:
        fact = facts.get(tag)
        if not isinstance(fact, dict) or not isinstance(fact.get("units"), dict):
            continue
        units = fact["units"]
        assert isinstance(units, dict)
        for unit_name in ("USD", "USD/shares"):
            values = units.get(unit_name)
            if not isinstance(values, list):
                continue
            candidates.extend(
                {**value, "_tag": tag, "_unit": unit_name}
                for value in values
                if isinstance(value, dict) and _valid_duration(value)
            )
    return _dedupe_periods(candidates)


def _valid_duration(value: object) -> bool:
    if not isinstance(value, dict) or value.get("val") is None:
        return False
    if str(value.get("form", "")).upper() not in {"10-Q", "10-K", "20-F", "6-K"}:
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
    *,
    period_end_hint: str | None = None,
) -> tuple[list[dict[str, Any]], str]:
    eligible = [
        value
        for value in values
        if period_end_hint is None or str(value.get("end", "")) <= period_end_hint
    ]
    quarters = [value for value in eligible if _is_quarter(value)]
    if len(quarters) >= 4:
        selected = quarters[-4:]
        if period_end_hint is None or str(selected[-1].get("end")) == period_end_hint:
            return selected, "ttm"
    annual = [value for value in eligible if _is_annual(value)]
    if annual:
        selected = annual[-1]
        if period_end_hint is None or str(selected.get("end")) == period_end_hint:
            return [selected], "annual"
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


def _latest_instant_values(
    facts: dict[str, object],
    tags: tuple[str, ...],
    *,
    period_end: str,
) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for tag in tags:
        fact = facts.get(tag)
        if not isinstance(fact, dict) or not isinstance(fact.get("units"), dict):
            continue
        units = fact["units"]
        assert isinstance(units, dict)
        raw_values = units.get("USD")
        if not isinstance(raw_values, list):
            continue
        valid: list[dict[str, Any]] = [
            value
            for value in raw_values
            if isinstance(value, dict)
            and value.get("val") is not None
            and str(value.get("end")) == period_end
        ]
        if valid:
            latest = max(valid, key=lambda value: str(value.get("filed", "")))
            values.append(
                {
                    "value": float(latest["val"]),
                    "tag": tag,
                    "unit": "USD",
                    "end": period_end,
                    "form": latest.get("form"),
                    "filed": latest.get("filed"),
                }
            )
    return values


def _duration_provenance(
    values: list[dict[str, Any]],
    *,
    taxonomy: str,
    source_item_id: str | None,
) -> dict[str, object]:
    tags = sorted({str(value.get("_tag")) for value in values if value.get("_tag")})
    return {
        "taxonomy": taxonomy,
        "tag": tags[0] if len(tags) == 1 else tags,
        "unit": values[-1].get("_unit"),
        "period_start": values[0].get("start"),
        "period_end": values[-1].get("end"),
        "forms": sorted({str(value.get("form")) for value in values if value.get("form")}),
        "source_item_id": source_item_id,
    }


def _instant_provenance(
    values: list[dict[str, Any]],
    *,
    taxonomy: str,
    source_item_id: str | None,
) -> dict[str, object]:
    tags = [str(value["tag"]) for value in values]
    return {
        "taxonomy": taxonomy,
        "tag": tags[0] if len(tags) == 1 else tags,
        "unit": "USD",
        "period_end": values[0]["end"],
        "forms": sorted({str(value.get("form")) for value in values if value.get("form")}),
        "source_item_id": source_item_id,
    }


def _is_stale_period(period_end: str, *, period_type: str, as_of_date: str | None) -> bool:
    if not as_of_date:
        return False
    try:
        age = (date.fromisoformat(as_of_date) - date.fromisoformat(period_end)).days
    except ValueError:
        return True
    maximum_age = 180 if period_type == "ttm" else 550
    return age < 0 or age > maximum_age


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
