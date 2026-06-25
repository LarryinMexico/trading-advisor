from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path


class ReportReadinessError(ValueError):
    """Raised when a generated report is not safe to email."""


def validate_report_for_email(
    *,
    json_path: Path,
    html_path: Path,
    expected_report_type: str,
    expected_watchlist: list[str],
) -> dict[str, object]:
    _require_file(json_path, "JSON report")
    _require_file(html_path, "HTML report")
    payload = _load_payload(json_path)
    report_type = str(payload.get("report_type", ""))
    if report_type != expected_report_type:
        raise ReportReadinessError(
            f"Report type {report_type!r} does not match {expected_report_type!r}"
        )
    _validate_synthesis(payload)
    rows = _validate_watchlist(payload, expected_watchlist)
    if report_type == "daily":
        _validate_daily_evidence(rows)
    elif report_type == "weekly":
        _validate_weekly_window(payload)
        _validate_weekly_evidence(rows)
    else:
        raise ReportReadinessError(f"Unsupported report type: {report_type}")
    return payload


def _require_file(path: Path, label: str) -> None:
    if not path.exists() or not path.is_file():
        raise ReportReadinessError(f"{label} file does not exist")


def _load_payload(path: Path) -> dict[str, object]:
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as exc:
        raise ReportReadinessError("JSON report is unreadable") from exc
    if not isinstance(payload, dict):
        raise ReportReadinessError("JSON report must contain an object")
    return payload


def _validate_synthesis(payload: dict[str, object]) -> None:
    synthesis = payload.get("synthesis")
    if not isinstance(synthesis, dict):
        raise ReportReadinessError("Report synthesis is missing")
    provider = synthesis.get("provider")
    if not isinstance(provider, dict):
        raise ReportReadinessError("Synthesis provider metadata is missing")
    if provider.get("fallback_reason") not in {None, ""}:
        raise ReportReadinessError("Synthesis fallback report cannot be emailed")
    if provider.get("name") != "groq" or provider.get("live_api_enabled") is not True:
        raise ReportReadinessError("Synthesis must come from a live Groq provider")
    model = provider.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ReportReadinessError("Synthesis model is missing")


def _validate_watchlist(
    payload: dict[str, object],
    expected_watchlist: list[str],
) -> list[dict[str, object]]:
    raw_rows = payload.get("tickers")
    if not isinstance(raw_rows, list) or not raw_rows:
        raise ReportReadinessError("Report watchlist rows are missing")
    rows = [row for row in raw_rows if isinstance(row, dict)]
    symbols = [str(row.get("symbol", "")) for row in rows]
    expected = [symbol.strip().upper() for symbol in expected_watchlist]
    if (
        len(rows) != len(expected)
        or len(symbols) != len(set(symbols))
        or set(symbols) != set(expected)
    ):
        raise ReportReadinessError("Report watchlist is incomplete")
    return rows


def _validate_daily_evidence(rows: list[dict[str, object]]) -> None:
    providers = _evidence_providers(rows)
    if not any(provider not in {"fixture", "local-fixture"} for provider in providers):
        raise ReportReadinessError("Daily report needs at least one non-fixture evidence source")


def _validate_weekly_evidence(rows: list[dict[str, object]]) -> None:
    if not _evidence_providers(rows):
        raise ReportReadinessError("Weekly report needs at least one source item")


def _validate_weekly_window(payload: dict[str, object]) -> None:
    try:
        report_date = date.fromisoformat(str(payload["report_date"]))
        window_start = date.fromisoformat(str(payload["window_start"]))
        window_end = date.fromisoformat(str(payload["window_end"]))
    except (KeyError, ValueError) as exc:
        raise ReportReadinessError("Weekly report window is invalid") from exc
    if window_end != report_date or window_start != window_end - timedelta(days=6):
        raise ReportReadinessError("Weekly report window must cover exactly seven calendar days")


def _evidence_providers(rows: list[dict[str, object]]) -> set[str]:
    providers: set[str] = set()
    for row in rows:
        sources = row.get("evidence_sources")
        if not isinstance(sources, list):
            continue
        for source in sources:
            if not isinstance(source, dict):
                continue
            provider = str(source.get("provider", "")).strip()
            if provider:
                providers.add(provider)
    return providers
