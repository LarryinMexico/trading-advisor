import pytest

from trading_advisor.analytics.fundamentals import build_fundamental_snapshot


def test_fundamental_snapshot_aligns_quarters_and_computes_ttm_metrics() -> None:
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": _quarters([100, 110, 120, 130, 90], tag="revenue")}},
                "NetIncomeLoss": {
                    "units": {"USD": _quarters([10, 11, 12, 13, 8], tag="net-income")}
                },
                "NetCashProvidedByUsedInOperatingActivities": {
                    "units": {"USD": _quarters([20, 21, 22, 23, 18], tag="ocf")}
                },
                "PaymentsToAcquirePropertyPlantAndEquipment": {
                    "units": {"USD": _quarters([5, 5, 6, 6, 4], tag="capex")}
                },
                "CashAndCashEquivalentsAtCarryingValue": {
                    "units": {"USD": [_instant("2026-03-31", 50)]}
                },
                "LongTermDebt": {"units": {"USD": [_instant("2026-03-31", 30)]}},
            }
        }
    }

    snapshot = build_fundamental_snapshot(
        "MSFT",
        facts,
        market_cap_millions=1.0,
        fetched_at="2026-04-30T08:00:00+08:00",
    )

    assert snapshot is not None
    assert snapshot.taxonomy == "us-gaap"
    assert snapshot.period_type == "ttm"
    assert snapshot.metrics["revenue_ttm"] == 460.0
    assert snapshot.metrics["revenue_yoy_pct"] == pytest.approx(44.4444, rel=1e-3)
    assert snapshot.metrics["free_cash_flow_ttm"] == 64.0
    assert snapshot.metrics["net_cash"] == 20.0
    assert snapshot.metrics["price_to_sales"] == pytest.approx(1_000_000 / 460)


def test_fundamental_snapshot_supports_ifrs_taxonomy() -> None:
    facts = {
        "facts": {
            "ifrs-full": {
                "Revenue": {"units": {"USD": _quarters([10, 11, 12, 13], tag="revenue")}},
                "ProfitLoss": {"units": {"USD": _quarters([1, 2, 2, 3], tag="profit")}},
            }
        }
    }

    snapshot = build_fundamental_snapshot(
        "NBIS",
        facts,
        fetched_at="2026-04-30T08:00:00+08:00",
    )

    assert snapshot is not None
    assert snapshot.taxonomy == "ifrs-full"
    assert snapshot.metrics["revenue_ttm"] == 46.0


def test_fundamental_snapshot_does_not_mix_annual_and_quarterly_periods() -> None:
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {
                    "units": {
                        "USD": [
                            {
                                "start": "2025-01-01",
                                "end": "2025-12-31",
                                "val": 1000,
                                "form": "10-K",
                                "filed": "2026-02-01",
                            },
                            *_quarters([100, 110], tag="revenue")[:2],
                        ]
                    }
                }
            }
        }
    }

    snapshot = build_fundamental_snapshot("TEST", facts)

    assert snapshot is not None
    assert snapshot.period_type == "annual"
    assert snapshot.metrics["revenue_ttm"] == 1000.0


def _quarters(values: list[float], *, tag: str) -> list[dict[str, object]]:
    dates = [
        ("2025-04-01", "2025-06-30", "CY2025Q2"),
        ("2025-07-01", "2025-09-30", "CY2025Q3"),
        ("2025-10-01", "2025-12-31", "CY2025Q4"),
        ("2026-01-01", "2026-03-31", "CY2026Q1"),
        ("2025-01-01", "2025-03-31", "CY2025Q1"),
    ]
    return [
        {
            "start": start,
            "end": end,
            "val": value,
            "form": "10-Q",
            "filed": end,
            "frame": frame,
            "tag": tag,
        }
        for value, (start, end, frame) in zip(values, dates, strict=False)
    ]


def _instant(end: str, value: float) -> dict[str, object]:
    return {"end": end, "val": value, "form": "10-Q", "filed": end, "frame": "CY2026Q1I"}
