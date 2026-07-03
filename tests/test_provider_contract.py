from trading_advisor.models import ProviderResult, ProviderRun
from trading_advisor.pipelines.daily_report import _serialize_provider_result


def test_provider_result_exposes_standard_coverage_and_freshness() -> None:
    run = ProviderRun(
        run_id="2026-07-03-daily",
        provider="fred",
        status="partial",
        requests_used=2,
        expected_count=4,
        succeeded_count=2,
        fallback_count=0,
        latest_data_at="2026-07-01",
        warning="two series unavailable",
    )

    result = ProviderResult.from_run(
        run,
        as_of="2026-07-03",
        fetched_at="2026-07-03T08:00:00+08:00",
        records=("DGS10", "DGS2"),
    )

    assert result.coverage == 0.5
    assert result.freshness == 1.0
    assert result.warnings == ("two series unavailable",)
    assert result.records == ("DGS10", "DGS2")


def test_provider_result_report_metadata_excludes_records() -> None:
    run = ProviderRun(
        run_id="2026-07-03-daily",
        provider="fred",
        status="ok",
        requests_used=1,
        expected_count=1,
        succeeded_count=1,
        fallback_count=0,
        latest_data_at="2026-07-02",
        warning=None,
    )
    result = ProviderResult.from_run(
        run,
        as_of="2026-07-03",
        fetched_at="2026-07-03T08:00:00+08:00",
        records=("DGS10",),
    )

    metadata = _serialize_provider_result(result)

    assert metadata["provider"] == "fred"
    assert metadata["coverage"] == 1.0
    assert metadata["freshness"] == 1.0
    assert metadata["record_count"] == 1
    assert "records" not in metadata
