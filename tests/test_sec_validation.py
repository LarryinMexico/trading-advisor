from trading_advisor.validation.sec_crosscheck import compare_metrics


def test_sec_crosscheck_compares_available_metrics_with_relative_tolerance() -> None:
    comparisons = compare_metrics(
        {
            "revenue_ttm": 100.0,
            "net_income_ttm": 20.0,
            "operating_cash_flow_ttm": None,
        },
        {
            "revenue_ttm": 101.0,
            "net_income_ttm": 18.0,
            "operating_cash_flow_ttm": 30.0,
        },
        relative_tolerance=0.02,
    )

    assert comparisons["revenue_ttm"]["passed"] is True
    assert comparisons["net_income_ttm"]["passed"] is False
    assert comparisons["operating_cash_flow_ttm"]["status"] == "unavailable"
