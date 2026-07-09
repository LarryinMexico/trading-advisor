from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/scheduled-reports.yml"


def test_scheduled_workflow_has_expected_schedules_and_permissions() -> None:
    workflow = yaml.load(WORKFLOW_PATH.read_text(), Loader=yaml.BaseLoader)

    schedules = workflow["on"]["schedule"]
    assert schedules == [
        {"cron": "0 8 * * 1-5", "timezone": "Asia/Taipei"},
        {"cron": "0 9 * * 6", "timezone": "Asia/Taipei"},
    ]
    assert workflow["permissions"] == {
        "contents": "read",
        "actions": "read",
    }
    assert workflow["concurrency"]["cancel-in-progress"] == "false"
    assert workflow["on"]["workflow_dispatch"]["inputs"]["report_type"]["options"] == [
        "daily",
        "weekly",
    ]


def test_scheduled_workflow_restores_and_uploads_state_before_email() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "trading-advisor-state" in text
    assert "No prior workflow runs could be listed" in text
    assert "No prior SQLite state artifact found" in text
    assert "astral-sh/setup-uv@08807647e7069bb48b6ef5acd8ec9567f424441b" in text
    assert "actions/upload-artifact@v7" in text
    assert "uv sync --dev" in text
    assert "uv sync --all-extras" not in text
    assert "retention-days: 30" in text
    assert "retention-days: 14" in text
    assert "steps.report_files.outputs.exists == 'true'" in text
    assert "Report files were not generated" in text
    assert "scripts/send_report_email.py" in text
    assert "PORTFOLIO_JSON" not in text
    assert text.index("name: Check report artifact files") < text.index(
        "name: Upload report artifact"
    )
    assert text.index("name: Upload SQLite state") < text.index("name: Send report email")
    assert text.index("name: Upload report artifact") < text.index("name: Send report email")
    assert "name: Send report email\n        if: ${{ always() }}" in text
    assert "actions: read" in text
    assert "cancel-in-progress: false" in text


def test_scheduled_workflow_restores_and_passes_quant_calibration_manifest() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "name: Restore quant calibration manifest" in text
    assert "quant-calibration-latest" in text
    assert "data/artifacts/quant-calibration-latest.json" in text
    assert "--calibration-manifest" in text
    assert "calibration_args" in text
    assert text.index("name: Restore quant calibration manifest") < text.index(
        "name: Generate report"
    )


def test_scheduled_workflow_uses_repository_secrets_and_live_guards() -> None:
    text = WORKFLOW_PATH.read_text()

    for secret_name in [
        "GROQ_API_KEY",
        "SEC_USER_AGENT",
        "TWELVE_DATA_API_KEY",
        "FINNHUB_API_KEY",
        "FRED_API_KEY",
        "SMTP_USERNAME",
        "SMTP_APP_PASSWORD",
        "REPORT_EMAIL_TO",
    ]:
        assert f"secrets.{secret_name}" in text
    assert 'ALLOW_LIVE_API: "true"' in text
    assert 'MAX_LLM_REQUESTS_PER_RUN: "1"' in text
    assert 'MAX_TWELVE_DATA_CREDITS_PER_RUN: "50"' in text
    assert 'MAX_FINNHUB_REQUESTS_PER_RUN: "50"' in text
    assert 'MAX_FRED_REQUESTS_PER_RUN: "15"' in text
    assert 'MAX_SEC_REQUESTS_PER_RUN: "40"' in text
    assert "openai/gpt-oss-120b" in text


def test_scheduled_workflow_runs_daily_and_weekly_commands() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "scripts/run_daily.py" in text
    assert "--use-live-data" in text
    assert "--use-stooq-live" not in text
    assert "scripts/run_weekly.py" in text
    assert "--report-date" in text
