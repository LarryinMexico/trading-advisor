from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

import pytest

from trading_advisor.delivery.email import (
    EmailConfigError,
    EmailDeliveryError,
    EmailSettings,
    build_report_email,
    load_email_settings,
    send_report_email,
)
from trading_advisor.delivery.readiness import ReportReadinessError
from trading_advisor.delivery.service import deliver_generated_report


def test_build_daily_email_uses_digest_body_and_report_attachments(tmp_path: Path) -> None:
    html_path = tmp_path / "2026-06-25-daily-report.html"
    json_path = tmp_path / "2026-06-25-daily-report.json"
    html_path.write_text("<html><body><h1>Full daily report</h1></body></html>")
    json_path.write_text(json.dumps({"report_type": "daily", "report_date": "2026-06-25"}))

    message = build_report_email(
        report_type="daily",
        report_date="2026-06-25",
        html_path=html_path,
        body_html_text="<html><body><h1>Concise digest</h1></body></html>",
        json_path=json_path,
        settings=_settings(),
    )

    assert message["Subject"] == "[trading-advisor] Daily Report - 2026-06-25"
    assert message["From"] == "sender@example.com"
    assert message["To"] == "recipient@example.com"
    html_parts = [part for part in message.walk() if part.get_content_type() == "text/html"]
    assert len(html_parts) == 2
    assert "Concise digest" in html_parts[0].get_content()
    attachments = list(message.iter_attachments())
    assert len(attachments) == 2
    assert attachments[0].get_content_type() == "text/html"
    assert attachments[0].get_filename() == "2026-06-25-daily-report.html"
    assert "Full daily report" in attachments[0].get_content()
    assert attachments[1].get_content_type() == "application/json"
    assert attachments[1].get_filename() == "2026-06-25-daily-report.json"


def test_build_weekly_email_subject() -> None:
    message = build_report_email(
        report_type="weekly",
        report_date="2026-06-25",
        html_text="<html><body>Weekly</body></html>",
        html_filename="2026-06-25-weekly-report.html",
        json_bytes=b'{"report_type":"weekly"}',
        json_filename="2026-06-25-weekly-report.json",
        settings=_settings(),
    )

    assert message["Subject"] == "[trading-advisor] Weekly Report - 2026-06-25"


def test_load_email_settings_requires_smtp_environment() -> None:
    with pytest.raises(EmailConfigError, match="SMTP_APP_PASSWORD"):
        load_email_settings(
            {
                "SMTP_USERNAME": "sender@example.com",
                "REPORT_EMAIL_TO": "recipient@example.com",
            }
        )


def test_load_email_settings_does_not_fall_back_for_empty_mapping() -> None:
    with pytest.raises(EmailConfigError, match="SMTP_USERNAME"):
        load_email_settings({})


def test_report_email_from_defaults_to_smtp_username() -> None:
    settings = load_email_settings(
        {
            "SMTP_USERNAME": "sender@example.com",
            "SMTP_APP_PASSWORD": "app-password",
            "REPORT_EMAIL_TO": "recipient@example.com",
        }
    )

    assert settings.sender == "sender@example.com"


def test_send_report_email_uses_smtp_ssl() -> None:
    smtp = FakeSmtp()
    message = EmailMessage()
    message["Subject"] = "test"

    send_report_email(
        message,
        settings=_settings(),
        smtp_factory=lambda *_args, **_kwargs: smtp,
    )

    assert smtp.login_args == ("sender@example.com", "app-password")
    assert smtp.sent_message is message


def test_smtp_failure_does_not_expose_app_password() -> None:
    secret = "private-app-password"

    with pytest.raises(EmailDeliveryError) as error:
        send_report_email(
            EmailMessage(),
            settings=EmailSettings(
                username="sender@example.com",
                app_password=secret,
                recipient="recipient@example.com",
                sender="sender@example.com",
            ),
            smtp_factory=lambda *_args, **_kwargs: FailingSmtp(secret),
        )

    assert secret not in str(error.value)


def test_delivery_service_validates_then_sends_report(tmp_path: Path) -> None:
    smtp = FakeSmtp()
    json_path = tmp_path / "daily.json"
    html_path = tmp_path / "daily.html"
    json_path.write_text(
        json.dumps(
            {
                "report_type": "daily",
                "report_date": "2026-06-25",
                "synthesis": {
                    "provider": {
                        "name": "groq",
                        "model": "openai/gpt-oss-120b",
                        "live_api_enabled": True,
                        "fallback_reason": None,
                    }
                },
                "tickers": [
                    {
                        "symbol": "MSFT",
                        "evidence_sources": [{"provider": "sec"}],
                    }
                ],
            }
        )
    )
    html_path.write_text("<html><body>Daily</body></html>")

    deliver_generated_report(
        report_type="daily",
        json_path=json_path,
        html_path=html_path,
        expected_watchlist=["MSFT"],
        settings=_settings(),
        smtp_factory=lambda *_args, **_kwargs: smtp,
    )

    assert smtp.sent_message is not None


def test_delivery_service_does_not_send_unready_report(tmp_path: Path) -> None:
    smtp = FakeSmtp()
    json_path = tmp_path / "daily.json"
    html_path = tmp_path / "daily.html"
    json_path.write_text(
        json.dumps(
            {
                "report_type": "daily",
                "report_date": "2026-06-25",
                "synthesis": {
                    "provider": {
                        "name": "local",
                        "model": "deterministic-fallback",
                        "live_api_enabled": False,
                        "fallback_reason": "live LLM not requested",
                    }
                },
                "tickers": [
                    {
                        "symbol": "MSFT",
                        "evidence_sources": [{"provider": "sec"}],
                    }
                ],
            }
        )
    )
    html_path.write_text("<html><body>Daily</body></html>")

    with pytest.raises(ReportReadinessError):
        deliver_generated_report(
            report_type="daily",
            json_path=json_path,
            html_path=html_path,
            expected_watchlist=["MSFT"],
            settings=_settings(),
            smtp_factory=lambda *_args, **_kwargs: smtp,
        )

    assert smtp.sent_message is None


class FakeSmtp:
    def __init__(self) -> None:
        self.login_args: tuple[str, str] | None = None
        self.sent_message: EmailMessage | None = None

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *_args: object) -> None:
        return None

    def login(self, username: str, password: str) -> None:
        self.login_args = (username, password)

    def send_message(self, message: EmailMessage) -> None:
        self.sent_message = message


class FailingSmtp(FakeSmtp):
    def __init__(self, secret: str) -> None:
        super().__init__()
        self.secret = secret

    def login(self, username: str, password: str) -> None:
        raise RuntimeError(f"authentication failed for {self.secret}")


def _settings() -> EmailSettings:
    return EmailSettings(
        username="sender@example.com",
        app_password="app-password",
        recipient="recipient@example.com",
        sender="sender@example.com",
    )
