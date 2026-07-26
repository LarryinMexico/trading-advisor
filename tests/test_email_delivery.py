from __future__ import annotations

import json
from email.message import EmailMessage
from pathlib import Path

import pytest

from trading_advisor.db import connect_database, initialize_database, insert_report
from trading_advisor.delivery.email import (
    EmailConfigError,
    EmailDeliveryError,
    EmailSettings,
    build_report_email,
    load_email_settings,
    send_report_email,
)
from trading_advisor.delivery.readiness import ReportReadinessError
from trading_advisor.delivery.service import deliver_generated_report, load_previous_report_payload

ROOT = Path(__file__).resolve().parents[1]


def test_build_daily_email_uses_chinese_subject_and_has_no_attachments() -> None:
    message = build_report_email(
        report_type="daily",
        report_date="2026-06-25",
        body_html_text="<html><body><h1>美股晨報</h1></body></html>",
        regime="risk-on",
        focus_count=3,
        settings=_settings(),
    )

    assert message["Subject"] == ("[trading-advisor] 美股晨報 2026-06-25 | Risk-on | 3 項重點")
    assert message["From"] == "sender@example.com"
    assert message["To"] == "recipient@example.com"
    html_parts = [part for part in message.walk() if part.get_content_type() == "text/html"]
    assert len(html_parts) == 1
    assert "美股晨報" in html_parts[0].get_content()
    assert list(message.iter_attachments()) == []


def test_build_weekly_email_subject() -> None:
    message = build_report_email(
        report_type="weekly",
        report_date="2026-06-25",
        body_html_text="<html><body>Weekly</body></html>",
        regime="neutral",
        focus_count=2,
        settings=_settings(),
    )

    assert message["Subject"] == ("[trading-advisor] 美股週報 2026-06-25 | Neutral | 2 項重點")


def test_build_data_quality_email_has_sanitized_subject_and_no_attachments() -> None:
    message = build_report_email(
        report_type="daily",
        report_date="2026-06-25",
        body_html_text="<html><body>行情資料不完整</body></html>",
        settings=_settings(),
        quality_alert=True,
    )

    assert message["Subject"] == "[trading-advisor] 資料品質異常 - 2026-06-25"
    assert list(message.iter_attachments()) == []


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

    assert smtp.sent_message is not None
    assert smtp.sent_message["Subject"] == "[trading-advisor] 資料品質異常 - 2026-06-25"


def test_push_model_mismatch_sends_quality_alert_and_raises(tmp_path: Path) -> None:
    smtp = FakeSmtp()
    json_path = tmp_path / "2026-06-25-daily-report.json"
    html_path = tmp_path / "2026-06-25-daily-report.html"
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
                "tickers": [{"symbol": "MSFT", "evidence_sources": [{"provider": "sec"}]}],
            }
        )
    )
    html_path.write_text("<html><body>Daily</body></html>")

    with pytest.raises(ReportReadinessError, match="does not match"):
        deliver_generated_report(
            report_type="daily",
            json_path=json_path,
            html_path=html_path,
            expected_watchlist=["MSFT"],
            settings=_settings(),
            smtp_factory=lambda *_args, **_kwargs: smtp,
            require_live_synthesis=True,
            expected_synthesis_model="openai/gpt-oss-20b",
        )

    assert smtp.sent_message is not None
    assert smtp.sent_message["Subject"] == "[trading-advisor] 資料品質異常 - 2026-06-25"


def test_delivery_does_not_read_portfolio_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    smtp = FakeSmtp()
    json_path = tmp_path / "2026-06-25-daily-report.json"
    html_path = tmp_path / "2026-06-25-daily-report.html"
    payload = {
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
        "tickers": [{"symbol": "MSFT", "evidence_sources": [{"provider": "sec"}]}],
    }
    json_path.write_text(json.dumps(payload))
    html_path.write_text("<html><body>redacted report</body></html>")
    monkeypatch.setenv("PORTFOLIO_JSON", "not-valid-json")

    deliver_generated_report(
        report_type="daily",
        json_path=json_path,
        html_path=html_path,
        expected_watchlist=["MSFT"],
        settings=_settings(),
        smtp_factory=lambda *_args, **_kwargs: smtp,
    )

    assert smtp.sent_message is not None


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


def test_load_previous_report_payload_returns_none_when_db_missing(tmp_path: Path) -> None:
    json_path = tmp_path / "daily.json"
    json_path.write_text(json.dumps({"report_type": "daily", "report_date": "2026-07-10"}))

    result = load_previous_report_payload(
        tmp_path / "missing.db",
        report_type="daily",
        json_path=json_path,
    )

    assert result is None


def test_load_previous_report_payload_returns_none_for_first_report(tmp_path: Path) -> None:
    json_path = tmp_path / "daily.json"
    json_path.write_text(json.dumps({"report_type": "daily", "report_date": "2026-07-10"}))
    db_path = tmp_path / "app.db"
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")

    result = load_previous_report_payload(
        db_path,
        report_type="daily",
        json_path=json_path,
    )

    assert result is None


def test_load_previous_report_payload_returns_prior_same_type_report(tmp_path: Path) -> None:
    json_path = tmp_path / "daily.json"
    json_path.write_text(json.dumps({"report_type": "daily", "report_date": "2026-07-10"}))
    db_path = tmp_path / "app.db"
    previous = {"report_type": "daily", "report_date": "2026-07-09", "tickers": []}
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        insert_report(
            conn,
            report_type="daily",
            report_date="2026-07-09",
            generated_at="2026-07-09T21:00:00+00:00",
            provider_json="{}",
            content_md="",
            content_html="",
            json_payload=json.dumps(previous),
        )
        # A same-day weekly report must not be picked up for a daily diff.
        insert_report(
            conn,
            report_type="weekly",
            report_date="2026-07-09",
            generated_at="2026-07-09T21:00:00+00:00",
            provider_json="{}",
            content_md="",
            content_html="",
            json_payload=json.dumps({"report_type": "weekly", "report_date": "2026-07-09"}),
        )

    result = load_previous_report_payload(
        db_path,
        report_type="daily",
        json_path=json_path,
    )

    assert result == previous
