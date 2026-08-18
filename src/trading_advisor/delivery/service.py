from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date
from email.message import EmailMessage
from pathlib import Path

from trading_advisor.db import connect_database, load_latest_report_payload
from trading_advisor.delivery.email import (
    EmailSettings,
    SmtpClient,
    build_report_email,
    load_email_settings,
    send_report_email,
)
from trading_advisor.delivery.readiness import ReportReadinessError, validate_report_for_email
from trading_advisor.reports.render_email_summary import (
    render_data_quality_alert,
    render_email_summary,
)


def deliver_generated_report(
    *,
    report_type: str,
    json_path: Path,
    html_path: Path,
    expected_watchlist: list[str],
    settings: EmailSettings | None = None,
    smtp_factory: Callable[..., SmtpClient] | None = None,
    require_live_synthesis: bool = False,
    expected_synthesis_model: str | None = None,
    previous_payload: dict[str, object] | None = None,
) -> None:
    resolved_settings = settings or load_email_settings()
    try:
        payload = validate_report_for_email(
            json_path=json_path,
            html_path=html_path,
            expected_report_type=report_type,
            expected_watchlist=expected_watchlist,
            require_live_synthesis=require_live_synthesis,
            expected_synthesis_model=expected_synthesis_model,
        )
    except ReportReadinessError as exc:
        _send_quality_alert(
            report_type=report_type,
            report_date=_report_date_from_path(json_path),
            failures=[str(exc), *exc.details],
            settings=resolved_settings,
            smtp_factory=smtp_factory,
        )
        raise
    report_date = str(payload["report_date"])
    market = payload.get("market_overview")
    regime = str(market.get("regime", "neutral")) if isinstance(market, dict) else "neutral"
    synthesis = payload.get("investment_synthesis")
    if not isinstance(synthesis, dict):
        synthesis = payload.get("synthesis")
    per_ticker = synthesis.get("per_ticker", []) if isinstance(synthesis, dict) else []
    focus_count = sum(
        1 for item in per_ticker if isinstance(item, dict) and item.get("status") == "supported"
    )
    message = build_report_email(
        report_type=report_type,
        report_date=report_date,
        body_html_text=render_email_summary(payload, previous_payload=previous_payload),
        regime=regime,
        focus_count=focus_count,
        settings=resolved_settings,
    )
    _send(message, settings=resolved_settings, smtp_factory=smtp_factory)


def load_previous_report_payload(
    db_path: Path,
    *,
    report_type: str,
    json_path: Path,
) -> dict[str, object] | None:
    """Best-effort lookup of the prior same-type report for the email's "today's changes" diff.

    Returns None (rendered as a first-report state) whenever the state is
    unavailable -- a missing/uninitialized DB, an unreadable JSON report, or a
    report_date field that cannot be parsed -- rather than failing the caller.
    """
    if not db_path.exists():
        return None
    try:
        current = json.loads(json_path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    report_date = current.get("report_date") if isinstance(current, dict) else None
    if not isinstance(report_date, str):
        return None
    try:
        with connect_database(db_path) as conn:
            return load_latest_report_payload(
                conn,
                report_type=report_type,
                before_date=report_date,
            )
    except sqlite3.OperationalError:
        return None


def _send_quality_alert(
    *,
    report_type: str,
    report_date: str,
    failures: list[str],
    settings: EmailSettings,
    smtp_factory: Callable[..., SmtpClient] | None,
) -> None:
    message = build_report_email(
        report_type=report_type,
        report_date=report_date,
        body_html_text=render_data_quality_alert(report_date, failures),
        settings=settings,
        quality_alert=True,
    )
    _send(message, settings=settings, smtp_factory=smtp_factory)


def _report_date_from_path(path: Path) -> str:
    try:
        payload = json.loads(path.read_text())
        if isinstance(payload, dict):
            return date.fromisoformat(str(payload.get("report_date"))).isoformat()
    except (OSError, ValueError, json.JSONDecodeError):
        pass
    prefix = path.name[:10]
    try:
        return date.fromisoformat(prefix).isoformat()
    except ValueError:
        return date.today().isoformat()


def _send(
    message: EmailMessage,
    *,
    settings: EmailSettings,
    smtp_factory: Callable[..., SmtpClient] | None,
) -> None:
    if smtp_factory is None:
        send_report_email(message, settings=settings)
    else:
        send_report_email(
            message,
            settings=settings,
            smtp_factory=smtp_factory,
        )
