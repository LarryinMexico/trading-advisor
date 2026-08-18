from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

from trading_advisor.analytics.fundamental_validation import (
    VALID_FUNDAMENTAL_STATUSES,
    validate_fundamental_fields,
)
from trading_advisor.analytics.market_session import completed_daily_bar_cutoff
from trading_advisor.llm.investment_synthesis import (
    build_evidence_index,
    validate_investment_claims,
    validate_investment_evidence,
)

# Share of non-ETF watchlist rows that must carry a `valid` fundamental snapshot
# before a weekly report may be emailed.
WEEKLY_FUNDAMENTAL_COVERAGE_FLOOR = 0.8


class ReportReadinessError(ValueError):
    """Raised when a generated report is not safe to email.

    ``details`` carries optional per-symbol diagnostics that the data-quality
    alert email renders underneath the headline failure. Without them a blocked
    send only tells the user *which gate* failed, not *which tickers* caused it,
    which previously meant inspecting the SQLite state by hand after every
    failure. Detail strings must stay privacy-safe and free of provider
    URLs/stack traces -- ``render_data_quality_alert`` redacts anything that
    looks like a transport error, so keep them symbol/status shaped.
    """

    def __init__(self, message: str, *, details: list[str] | None = None) -> None:
        super().__init__(message)
        self.details: tuple[str, ...] = tuple(details or ())


def validate_report_for_email(
    *,
    json_path: Path,
    html_path: Path,
    expected_report_type: str,
    expected_watchlist: list[str],
    require_live_synthesis: bool = False,
    expected_synthesis_model: str | None = None,
) -> dict[str, object]:
    _require_file(json_path, "JSON report")
    _require_file(html_path, "HTML report")
    payload = _load_payload(json_path)
    return validate_report_payload_for_email(
        payload,
        expected_report_type=expected_report_type,
        expected_watchlist=expected_watchlist,
        require_live_synthesis=require_live_synthesis,
        expected_synthesis_model=expected_synthesis_model,
    )


def validate_report_payload_for_email(
    payload: dict[str, object],
    *,
    expected_report_type: str,
    expected_watchlist: list[str],
    require_live_synthesis: bool = False,
    expected_synthesis_model: str | None = None,
) -> dict[str, object]:
    """Apply the email readiness contract to an in-memory report payload."""
    report_type = str(payload.get("report_type", ""))
    if report_type != expected_report_type:
        raise ReportReadinessError(
            f"Report type {report_type!r} does not match {expected_report_type!r}"
        )
    validate_llm = _validate_synthesis(
        payload,
        allow_deterministic_fallback=(
            not require_live_synthesis
            and _is_evidence_first(payload)
            and payload.get("evidence_first_required") is True
        ),
        expected_model=expected_synthesis_model,
    )
    rows = _validate_watchlist(payload, expected_watchlist)
    if payload.get("live_data_required") is True and not _is_evidence_first(payload):
        raise ReportReadinessError("即時行情未能建立 evidence-first 報告")
    if payload.get("evidence_first_required") is True and not _is_evidence_first(payload):
        raise ReportReadinessError("報告缺少 evidence-first 研究資料")
    if _is_evidence_first(payload):
        _validate_evidence_first(payload, rows, validate_llm=validate_llm)
    if report_type == "daily":
        _validate_daily_evidence(rows)
    elif report_type == "weekly":
        _validate_weekly_window(payload)
        _validate_weekly_evidence(rows)
        if _is_evidence_first(payload):
            _validate_weekly_fundamental_coverage(rows)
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


def _validate_synthesis(
    payload: dict[str, object],
    *,
    allow_deterministic_fallback: bool,
    expected_model: str | None,
) -> bool:
    synthesis = payload.get("synthesis")
    if not isinstance(synthesis, dict):
        raise ReportReadinessError("Report synthesis is missing")
    provider = synthesis.get("provider")
    if not isinstance(provider, dict):
        raise ReportReadinessError("Synthesis provider metadata is missing")
    if provider.get("fallback_reason") not in {None, ""}:
        if allow_deterministic_fallback and _is_controlled_synthesis_fallback(payload, synthesis):
            return False
        raise ReportReadinessError("Synthesis fallback report cannot be emailed")
    live_provider = provider.get("live_api_enabled") is True
    if provider.get("name") not in {"gemini", "groq"} or not live_provider:
        raise ReportReadinessError("Synthesis must come from a live Gemini or Groq provider")
    model = provider.get("model")
    if not isinstance(model, str) or not model.strip():
        raise ReportReadinessError("Synthesis model is missing")
    if expected_model is not None and model != expected_model:
        raise ReportReadinessError(f"Synthesis model {model!r} does not match {expected_model!r}")
    return True


def _is_controlled_synthesis_fallback(
    payload: dict[str, object],
    synthesis: dict[str, object],
) -> bool:
    investment_synthesis = payload.get("investment_synthesis")
    provider = synthesis.get("provider")
    reason = provider.get("fallback_reason") if isinstance(provider, dict) else None
    return (
        set(synthesis) == {"provider"}
        and isinstance(investment_synthesis, dict)
        and investment_synthesis == synthesis
        and isinstance(reason, str)
        and bool(reason.strip())
        and provider.get("name") == "local"
        and provider.get("model") == "no-investment-synthesis"
        and provider.get("live_api_enabled") is False
    )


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


def _validate_weekly_fundamental_coverage(rows: list[dict[str, object]]) -> None:
    if not any("fundamental_status" in row for row in rows):
        return
    applicable = [
        row
        for row in rows
        if str(row.get("asset_type", "equity")).lower() != "etf"
        and row.get("fundamental_status") != "not_applicable"
    ]
    if not applicable:
        return
    valid = [row for row in applicable if row.get("fundamental_status") == "valid"]
    if len(valid) / len(applicable) < WEEKLY_FUNDAMENTAL_COVERAGE_FLOOR:
        raise ReportReadinessError(
            "週報基本面覆蓋不足",
            details=_fundamental_coverage_details(applicable, valid_count=len(valid)),
        )


def _fundamental_coverage_details(
    applicable: list[dict[str, object]],
    *,
    valid_count: int,
) -> list[str]:
    """Name the tickers that failed, so the alert email is actionable on its own."""
    ratio = valid_count / len(applicable)
    details = [
        f"基本面有效覆蓋率 {ratio:.0%}（{valid_count}/{len(applicable)}），"
        f"門檻 {WEEKLY_FUNDAMENTAL_COVERAGE_FLOOR:.0%}。"
    ]
    for row in applicable:
        status = str(row.get("fundamental_status") or "unknown")
        if status == "valid":
            continue
        symbol = str(row.get("symbol", "unknown"))
        issues = row.get("fundamental_issues")
        reasons = (
            "；".join(str(issue) for issue in issues if str(issue).strip())
            if isinstance(issues, list)
            else ""
        )
        period_end = str(row.get("fundamental_period_end") or "無期間")
        suffix = f"－{reasons}" if reasons else ""
        details.append(f"{symbol}：{status}（期間 {period_end}）{suffix}")
    return details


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


def _is_evidence_first(payload: dict[str, object]) -> bool:
    provider = payload.get("provider")
    return isinstance(provider, dict) and provider.get("name") == "evidence-first"


def _validate_evidence_first(
    payload: dict[str, object],
    rows: list[dict[str, object]],
    *,
    validate_llm: bool,
) -> None:
    _validate_no_fixture_sources(payload)
    _validate_market_coverage(payload, rows)
    if validate_llm:
        _validate_llm_source_ids(payload)
        _validate_llm_claim_eligibility(payload)
    _validate_fundamental_periods(rows, report_date=str(payload.get("report_date", "")))
    _validate_no_portfolio_persistence(payload, rows)


def _validate_no_fixture_sources(payload: dict[str, object]) -> None:
    catalog = payload.get("source_catalog")
    if not isinstance(catalog, list):
        raise ReportReadinessError("Evidence source catalog is missing")
    for source in catalog:
        if not isinstance(source, dict):
            continue
        if str(source.get("provider", "")).lower() in {"fixture", "local-fixture"}:
            raise ReportReadinessError("fixture evidence cannot be emailed")


def _validate_market_coverage(
    payload: dict[str, object],
    rows: list[dict[str, object]],
) -> None:
    missing = [str(row.get("symbol")) for row in rows if not row.get("market_metrics")]
    if missing:
        raise ReportReadinessError("觀察清單行情不完整")
    market = payload.get("market_overview")
    benchmarks = market.get("benchmarks") if isinstance(market, dict) else None
    if not isinstance(benchmarks, dict):
        raise ReportReadinessError("核心市場行情不完整")
    required = {"SPY", "QQQ", "IWM", "RSP", "TLT", "HYG", "LQD", "GLD", "USO", "UUP"}
    if not required.issubset(benchmarks):
        raise ReportReadinessError("核心市場行情不完整")
    macro = market.get("macro") if isinstance(market, dict) else None
    required_macro = {"DGS2", "DGS10", "T10Y2Y", "VIXCLS"}
    if not isinstance(macro, dict) or not required_macro.issubset(macro):
        raise ReportReadinessError("核心宏觀資料不完整")
    try:
        generated_at = datetime.fromisoformat(str(payload["generated_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError) as exc:
        raise ReportReadinessError("報告生成時間無法驗證") from exc
    if generated_at.tzinfo is None:
        raise ReportReadinessError("報告生成時間無法驗證")
    expected_cutoff = completed_daily_bar_cutoff(generated_at)
    if (
        market.get("session_basis") != "completed_us_session"
        or market.get("completed_bar_cutoff") != expected_cutoff.isoformat()
    ):
        raise ReportReadinessError("已完成交易日基準無法驗證")
    latest_dates: list[date] = []
    for metrics in [*(row.get("market_metrics") for row in rows), *benchmarks.values()]:
        if not isinstance(metrics, dict):
            raise ReportReadinessError("行情新鮮度無法驗證")
        try:
            latest_dates.append(date.fromisoformat(str(metrics["latest_date"])))
        except (KeyError, ValueError) as exc:
            raise ReportReadinessError("行情新鮮度無法驗證") from exc
    report_date = date.fromisoformat(str(payload.get("report_date")))
    if any(market_date > expected_cutoff for market_date in latest_dates):
        raise ReportReadinessError("行情包含未完成交易日")
    if any(
        market_date > report_date or (report_date - market_date).days > 4
        for market_date in latest_dates
    ):
        raise ReportReadinessError("行情資料已過期")
    try:
        macro_dates = [date.fromisoformat(str(macro[series]["date"])) for series in required_macro]
    except (KeyError, TypeError, ValueError) as exc:
        raise ReportReadinessError("宏觀資料新鮮度無法驗證") from exc
    if any(
        macro_date > report_date or (report_date - macro_date).days > 7
        for macro_date in macro_dates
    ):
        raise ReportReadinessError("宏觀資料已過期")


def _validate_llm_source_ids(payload: dict[str, object]) -> None:
    catalog = payload.get("source_catalog")
    assert isinstance(catalog, list)
    valid_ids = {
        str(source.get("id")) for source in catalog if isinstance(source, dict) and source.get("id")
    }
    synthesis = payload.get("investment_synthesis")
    if not isinstance(synthesis, dict):
        raise ReportReadinessError("Strict investment synthesis is missing")

    def visit(value: object) -> None:
        if isinstance(value, dict):
            source_ids = value.get("source_ids")
            if source_ids is not None:
                if not isinstance(source_ids, list):
                    raise ReportReadinessError("LLM source IDs are missing")
                if not source_ids and value.get("status") != "insufficient_evidence":
                    raise ReportReadinessError("LLM source IDs are missing")
                if any(str(source_id) not in valid_ids for source_id in source_ids):
                    raise ReportReadinessError("LLM source ID is invalid")
            for child in value.values():
                visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)

    visit(synthesis)


def _validate_fundamental_periods(
    rows: list[dict[str, object]],
    *,
    report_date: str,
) -> None:
    allowed = {None, "", "ttm", "annual", "unavailable"}
    for row in rows:
        symbol = str(row.get("symbol", "unknown"))
        status = str(row.get("fundamental_status") or "").strip().lower()
        fundamentals = row.get("fundamentals")
        if status not in VALID_FUNDAMENTAL_STATUSES or not isinstance(fundamentals, dict):
            raise ReportReadinessError(f"財務期間對齊失敗：{symbol}")
        if row.get("fundamental_period_type") not in allowed:
            raise ReportReadinessError(f"財務期間對齊失敗：{symbol}")
        period_end = row.get("fundamental_period_end")
        period_type = row.get("fundamental_period_type")
        if period_end in {None, ""} and period_type in {None, "", "unavailable"}:
            if status not in {"missing", "not_applicable"} or fundamentals:
                raise ReportReadinessError(f"財務期間對齊失敗：{symbol}")
            if row.get("fundamental_is_stale") is True:
                raise ReportReadinessError(f"財務資料已過期：{symbol}")
            continue
        validation = validate_fundamental_fields(
            period_end=period_end,
            period_type=period_type,
            taxonomy=row.get("fundamental_taxonomy"),
            provenance=row.get("fundamental_provenance"),
            source_item_id=row.get("fundamental_source_item_id"),
            report_date=report_date,
            persisted_is_stale=False,
        )
        if validation.status != status:
            if validation.is_stale or row.get("fundamental_is_stale") is True:
                raise ReportReadinessError(f"財務資料已過期：{symbol}")
            raise ReportReadinessError(f"財務期間對齊失敗：{symbol}")
        if bool(row.get("fundamental_is_stale")) != validation.is_stale:
            raise ReportReadinessError(f"財務資料已過期：{symbol}")
        if not validation.is_valid and fundamentals:
            raise ReportReadinessError(f"無效財務資料未隔離：{symbol}")


def _validate_llm_claim_eligibility(payload: dict[str, object]) -> None:
    catalog = payload.get("source_catalog")
    synthesis = payload.get("investment_synthesis")
    if not isinstance(catalog, list) or not isinstance(synthesis, dict):
        raise ReportReadinessError("LLM claim eligibility cannot be verified")
    try:
        validate_investment_claims(
            synthesis,
            source_catalog=[source for source in catalog if isinstance(source, dict)],
        )
        validate_investment_evidence(
            synthesis,
            evidence_index=build_evidence_index(payload),
        )
    except (AssertionError, KeyError, TypeError, ValueError) as exc:
        raise ReportReadinessError("LLM claim source is not eligible") from exc


def _validate_no_portfolio_persistence(
    payload: dict[str, object],
    rows: list[dict[str, object]],
) -> None:
    if any(key in payload for key in ("portfolio", "portfolio_snapshot", "positions")):
        raise ReportReadinessError("持股敏感資料不得寫入報告")
    sensitive = {"quantity", "average_cost", "total_cost", "market_value", "unrealized_pnl"}
    if any(sensitive.intersection(row) for row in rows):
        raise ReportReadinessError("持股敏感資料不得寫入報告")
