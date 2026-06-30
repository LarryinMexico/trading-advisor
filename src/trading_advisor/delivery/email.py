from __future__ import annotations

import os
import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.message import EmailMessage
from pathlib import Path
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
    html_path: Path | None = None,
    json_path: Path | None = None,
    html_text: str | None = None,
    body_html_text: str | None = None,
    json_bytes: bytes | None = None,
    json_filename: str | None = None,
    html_filename: str | None = None,
) -> EmailMessage:
    normalized_type = report_type.strip().lower()
    if normalized_type not in {"daily", "weekly"}:
        raise EmailConfigError(f"Unsupported report type: {report_type}")
    resolved_html = html_text if html_text is not None else _read_html(html_path)
    resolved_body_html = body_html_text or resolved_html
    resolved_json = json_bytes if json_bytes is not None else _read_json(json_path)
    json_attachment_name = json_filename or _json_filename(json_path)
    html_attachment_name = html_filename or _html_filename(html_path)

    message = EmailMessage()
    message["Subject"] = f"[trading-advisor] {normalized_type.title()} Report - {report_date}"
    message["From"] = settings.sender
    message["To"] = settings.recipient
    message.set_content(
        f"{normalized_type.title()} report for {report_date}. "
        "Open this message in an HTML-capable email client."
    )
    message.add_alternative(resolved_body_html, subtype="html")
    message.add_attachment(
        resolved_html.encode(),
        maintype="text",
        subtype="html",
        filename=html_attachment_name,
    )
    message.add_attachment(
        resolved_json,
        maintype="application",
        subtype="json",
        filename=json_attachment_name,
    )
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


def _read_html(path: Path | None) -> str:
    if path is None or not path.exists():
        raise EmailConfigError("HTML report file does not exist")
    return path.read_text()


def _read_json(path: Path | None) -> bytes:
    if path is None or not path.exists():
        raise EmailConfigError("JSON report file does not exist")
    return path.read_bytes()


def _json_filename(path: Path | None) -> str:
    if path is None:
        raise EmailConfigError("JSON attachment filename is required")
    return path.name


def _html_filename(path: Path | None) -> str:
    if path is None:
        raise EmailConfigError("HTML attachment filename is required")
    return path.name
