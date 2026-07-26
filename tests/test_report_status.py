from __future__ import annotations

from trading_advisor.reports.status import (
    REPAIR_COUNT_WARNING_THRESHOLD,
    repair_count_warning,
    run_telemetry_line,
    synthesis_status_line,
)


def test_synthesis_status_line_reports_provider_model_and_fallback() -> None:
    payload = {
        "synthesis": {
            "provider": {
                "name": "gemini",
                "model": "gemini-2.5-flash",
                "fallback_reason": None,
            }
        }
    }

    assert synthesis_status_line(payload) == (
        "Synthesis provider=gemini model=gemini-2.5-flash fallback=none"
    )


def test_synthesis_status_line_handles_missing_synthesis() -> None:
    assert synthesis_status_line({}) == ("Synthesis provider=unknown model=unknown fallback=none")


def test_repair_count_warning_is_none_below_threshold() -> None:
    payload = {
        "synthesis": {
            "repair_count": REPAIR_COUNT_WARNING_THRESHOLD - 1,
            "provider": {"model": "gemini-2.5-flash"},
        }
    }

    assert repair_count_warning(payload) is None


def test_repair_count_warning_fires_at_threshold() -> None:
    payload = {
        "synthesis": {
            "repair_count": REPAIR_COUNT_WARNING_THRESHOLD,
            "provider": {"model": "gemini-2.5-flash"},
        }
    }

    warning = repair_count_warning(payload)

    assert warning is not None
    assert str(REPAIR_COUNT_WARNING_THRESHOLD) in warning
    assert "gemini-2.5-flash" in warning


def test_repair_count_warning_is_none_without_live_synthesis() -> None:
    assert repair_count_warning({}) is None
    assert repair_count_warning({"synthesis": {"provider": {}}}) is None


def test_run_telemetry_line_includes_llm_and_provider_stats() -> None:
    payload = {
        "synthesis": {"repair_count": 2, "requests_used": 3},
        "data_health": [
            {"provider": "twelve_data", "requests_used": 4, "succeeded_count": 10},
            {"provider": "finnhub", "requests_used": 1, "succeeded_count": 1},
        ],
    }

    line = run_telemetry_line(payload)

    assert "repairs=2" in line
    assert "llm_requests=3" in line
    assert "twelve_data(req=4,cache=6)" in line
    assert "finnhub(req=1,cache=0)" in line


def test_run_telemetry_line_prefers_explicit_synthesis_over_payload_synthesis() -> None:
    payload = {"synthesis": {"repair_count": 99}, "data_health": []}

    line = run_telemetry_line(payload, synthesis={"repair_count": 1, "requests_used": 2})

    assert "repairs=1" in line
    assert "llm_requests=2" in line
    assert "repairs=99" not in line


def test_run_telemetry_line_handles_missing_data_gracefully() -> None:
    assert run_telemetry_line({}) == "Run telemetry: no data"
