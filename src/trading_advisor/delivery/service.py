from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from trading_advisor.delivery.email import (
    EmailSettings,
    SmtpClient,
    build_report_email,
    load_email_settings,
    send_report_email,
)
from trading_advisor.delivery.readiness import validate_report_for_email
from trading_advisor.reports.render_email_summary import render_email_summary


def deliver_generated_report(
    *,
    report_type: str,
    json_path: Path,
    html_path: Path,
    expected_watchlist: list[str],
    settings: EmailSettings | None = None,
    smtp_factory: Callable[..., SmtpClient] | None = None,
) -> None:
    payload = validate_report_for_email(
        json_path=json_path,
        html_path=html_path,
        expected_report_type=report_type,
        expected_watchlist=expected_watchlist,
    )
    report_date = str(payload["report_date"])
    resolved_settings = settings or load_email_settings()
    message = build_report_email(
        report_type=report_type,
        report_date=report_date,
        html_path=html_path,
        body_html_text=render_email_summary(payload),
        json_path=json_path,
        settings=resolved_settings,
    )
    if smtp_factory is None:
        send_report_email(message, settings=resolved_settings)
    else:
        send_report_email(
            message,
            settings=resolved_settings,
            smtp_factory=smtp_factory,
        )
