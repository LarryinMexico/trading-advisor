from __future__ import annotations

from collections.abc import Mapping

VALIDATION_METRICS = (
    "revenue_ttm",
    "net_income_ttm",
    "operating_cash_flow_ttm",
)


def compare_metrics(
    actual: Mapping[str, float | None],
    reference: Mapping[str, float | None],
    *,
    relative_tolerance: float = 0.02,
) -> dict[str, dict[str, object]]:
    comparisons: dict[str, dict[str, object]] = {}
    for name in VALIDATION_METRICS:
        actual_value = actual.get(name)
        reference_value = reference.get(name)
        if actual_value is None or reference_value is None:
            comparisons[name] = {
                "actual": actual_value,
                "reference": reference_value,
                "relative_error": None,
                "passed": False,
                "status": "unavailable",
            }
            continue
        denominator = max(abs(float(reference_value)), 1e-12)
        relative_error = abs(float(actual_value) - float(reference_value)) / denominator
        comparisons[name] = {
            "actual": float(actual_value),
            "reference": float(reference_value),
            "relative_error": relative_error,
            "passed": relative_error <= relative_tolerance,
            "status": "matched" if relative_error <= relative_tolerance else "mismatch",
        }
    return comparisons


def load_edgartools_reference(
    symbol: str,
    *,
    period_type: str,
) -> tuple[str | None, dict[str, float | None]]:
    try:
        from edgar import Company
    except ImportError as exc:  # pragma: no cover - exercised only with the optional extra
        raise RuntimeError(
            "EdgarTools is not installed; run `uv sync --extra validation --dev`."
        ) from exc

    company = Company(symbol)
    quarterly = period_type == "ttm"
    financials = company.get_quarterly_financials() if quarterly else company.get_financials()
    if financials is None:
        return None, {name: None for name in VALIDATION_METRICS}
    offsets = range(4) if quarterly else range(1)
    metrics = {
        "revenue_ttm": _sum_periods(financials.get_revenue, offsets),
        "net_income_ttm": _sum_periods(financials.get_net_income, offsets),
        "operating_cash_flow_ttm": _sum_periods(
            financials.get_operating_cash_flow,
            offsets,
        ),
    }
    forms = ("10-Q",) if quarterly else ("10-K", "20-F")
    period_end = None
    for form in forms:
        filing = company.latest(form)
        if filing is not None and filing.period_of_report:
            period_end = str(filing.period_of_report)
            break
    return period_end, metrics


def _sum_periods(getter: object, offsets: range) -> float | None:
    values: list[float] = []
    for offset in offsets:
        value = getter(period_offset=offset)  # type: ignore[operator]
        if not isinstance(value, int | float):
            return None
        values.append(float(value))
    return sum(values)
