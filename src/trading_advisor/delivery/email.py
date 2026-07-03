from __future__ import annotations

import os
import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol


class EmailConfigError(ValueError):
    """Raised when required email configuration is missing."""


class EmailDeliveryError(RuntimeError):
    """Raised when an email cannot be delivered."""


class SmtpClient(Protocol):
    def __enter__(self) -> SmtpClient: ...

    def __exit__(self, *args: object) -> object: ...

    def login(self, username: str, password: str) -> object: ...

    def send_message(self, message: EmailMessage) -> object: ...


@dataclass(frozen=True)
class EmailSettings:
    username: str
    app_password: str
    recipient: str
    sender: str
    host: str = "smtp.gmail.com"
    port: int = 465


def load_email_settings(
    environ: Mapping[str, str] | None = None,
) -> EmailSettings:
    values = os.environ if environ is None else environ
    username = values.get("SMTP_USERNAME", "").strip()
    app_password = values.get("SMTP_APP_PASSWORD", "").strip()
    recipient = values.get("REPORT_EMAIL_TO", "").strip()
    sender = values.get("REPORT_EMAIL_FROM", "").strip() or username
    missing = [
        name
        for name, value in [
            ("SMTP_USERNAME", username),
            ("SMTP_APP_PASSWORD", app_password),
            ("REPORT_EMAIL_TO", recipient),
        ]
        if not value
    ]
    if missing:
        raise EmailConfigError("Missing email configuration: " + ", ".join(missing))
    return EmailSettings(
        username=username,
        app_password=app_password,
        recipient=recipient,
        sender=sender,
    )


def build_report_email(
    *,
    report_type: str,
    report_date: str,
    settings: EmailSettings,
    body_html_text: str,
    regime: str = "neutral",
    focus_count: int = 0,
    quality_alert: bool = False,
) -> EmailMessage:
    normalized_type = report_type.strip().lower()
    if normalized_type not in {"daily", "weekly"}:
        raise EmailConfigError(f"Unsupported report type: {report_type}")
    if not body_html_text.strip():
        raise EmailConfigError("Email HTML body is required")

    message = EmailMessage()
    if quality_alert:
        subject = f"[trading-advisor] 資料品質異常 - {report_date}"
    else:
        label = "美股晨報" if normalized_type == "daily" else "美股週報"
        subject = (
            f"[trading-advisor] {label} {report_date} | "
            f"{_regime_label(regime)} | {focus_count} 項重點"
        )
    message["Subject"] = subject
    message["From"] = settings.sender
    message["To"] = settings.recipient
    message.set_content("請使用支援 HTML 的郵件程式閱讀本報告。")
    message.add_alternative(body_html_text, subtype="html")
    return message


def send_report_email(
    message: EmailMessage,
    *,
    settings: EmailSettings,
    smtp_factory: Callable[..., SmtpClient] = smtplib.SMTP_SSL,
) -> None:
    try:
        context = ssl.create_default_context()
        with smtp_factory(settings.host, settings.port, context=context) as smtp:
            smtp.login(settings.username, settings.app_password)
            smtp.send_message(message)
    except Exception as exc:
        raise EmailDeliveryError("Email delivery failed.") from exc


def _regime_label(value: str) -> str:
    return {
        "risk-on": "Risk-on",
        "neutral": "Neutral",
        "risk-off": "Risk-off",
    }.get(value.strip().lower(), "Neutral")
