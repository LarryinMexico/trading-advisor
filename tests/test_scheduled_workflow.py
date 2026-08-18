from __future__ import annotations

from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = ROOT / ".github/workflows/scheduled-reports.yml"
CI_WORKFLOW_PATH = ROOT / ".github/workflows/ci.yml"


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
    assert workflow["concurrency"] == {
        "group": "scheduled-reports-${{ github.event_name }}",
        "cancel-in-progress": "${{ github.event_name == 'push' }}",
    }
    assert workflow["on"]["push"] == {
        "branches": ["main"],
        "paths": [
            ".github/workflows/scheduled-reports.yml",
            "config/**",
            "scripts/**",
            "src/**",
            ".python-version",
            "pyproject.toml",
            "uv.lock",
        ],
    }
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
    assert 'select(.event != "push")' in text
    assert "actions: read" in text
    assert "cancel-in-progress: ${{ github.event_name == 'push' }}" in text


def test_scheduled_workflow_uploads_a_long_retention_compressed_db_snapshot() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "name: Create compressed DB snapshot" in text
    assert "gzip -c data/app.db > data/app.db.gz" in text
    assert "name: Upload compressed DB snapshot (long-retention backstop)" in text
    assert "trading-advisor-db-snapshot" in text
    assert "retention-days: 90" in text
    assert text.index("name: Upload SQLite state") < text.index(
        "name: Create compressed DB snapshot"
    )
    assert text.index("name: Create compressed DB snapshot") < text.index(
        "name: Upload compressed DB snapshot (long-retention backstop)"
    )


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


def test_scheduled_workflow_refreshes_calibration_manifest_on_the_weekly_run_only() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "name: Refresh weekly quant calibration manifest" in text
    assert "scripts/calibrate_quant_scores.py" in text
    assert "--fetch-live" in text
    assert "--model-version deterministic-quant-v1" in text
    assert (
        "if: ${{ always() && github.event_name != 'push' && "
        "steps.report.outputs.report_type == 'weekly' }}"
    ) in text
    assert "continue-on-error: true" in text
    assert text.index("name: Restore quant calibration manifest") < text.index(
        "name: Refresh weekly quant calibration manifest"
    )
    assert text.index("name: Refresh weekly quant calibration manifest") < text.index(
        "name: Generate report"
    )


def test_scheduled_workflow_uses_repository_secrets_and_live_guards() -> None:
    text = WORKFLOW_PATH.read_text()

    for secret_name in [
        "GROQ_API_KEY",
        "GEMINI_API_KEY",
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
    assert "MAX_LLM_REQUESTS_PER_RUN: ${{ github.event_name == 'push' && '2' || '1' }}" in text
    assert 'MAX_TWELVE_DATA_CREDITS_PER_RUN: "50"' in text
    assert 'MAX_FINNHUB_REQUESTS_PER_RUN: "50"' in text
    assert 'MAX_FRED_REQUESTS_PER_RUN: "15"' in text
    assert 'MAX_SEC_REQUESTS_PER_RUN: "40"' in text
    assert "github.event_name == 'push'" in text
    # Push review stays pinned to Groq's small model; scheduled/manual runs use the larger one.
    # LLM_MODEL_REPORT must name a model belonging to config/providers.yml's
    # default_llm_provider, since scheduled runs pass no --llm-provider.
    assert "openai/gpt-oss-20b" in text
    assert "openai/gpt-oss-120b" in text
    assert '--llm-model "${LLM_MODEL_REPORT}"' in text
    assert "--require-live-synthesis" in text
    assert '--expected-llm-model "${LLM_MODEL_REPORT}"' in text
    assert "provider_args=(--llm-provider groq)" in text


def test_scheduled_workflow_runs_daily_and_weekly_commands() -> None:
    text = WORKFLOW_PATH.read_text()

    assert "scripts/run_daily.py" in text
    assert "--use-live-data" in text
    assert "--use-stooq-live" not in text
    assert "scripts/run_weekly.py" in text
    assert "--report-date" in text
    # The weekly run reads fundamentals out of the restored SQLite artifact, so
    # without this flag it has no way to repair a symbol whose daily SEC refresh
    # failed -- the readiness gate stays closed and no later run can reopen it.
    assert "--refresh-stale-fundamentals" in text


def test_ci_workflow_runs_offline_quality_gates_on_pr_and_main_push() -> None:
    workflow = yaml.load(CI_WORKFLOW_PATH.read_text(), Loader=yaml.BaseLoader)
    text = CI_WORKFLOW_PATH.read_text()

    assert workflow["on"] == {
        "pull_request": "",
        "push": {"branches": ["main"]},
    }
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] == "true"
    assert "uv sync --dev" in text
    assert "uv run ruff check ." in text
    assert "uv run ruff format --check ." in text
    assert "uv run pytest -q" in text
    assert "uv run python -m trading_advisor.pipelines.sample_report" in text
    assert "secrets." not in text
