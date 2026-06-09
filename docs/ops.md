# Operations

V0 is local and manually triggered.

## Commands

```bash
uv sync --all-extras --dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python -m trading_advisor.pipelines.sample_report
uv run python -m trading_advisor.pipelines.daily_report
uv run python -m trading_advisor.pipelines.daily_report --stooq-csv-dir tests/fixtures/stooq
```

## Optional live data

The Stooq adapter can download daily CSV data without an API key:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-stooq-live
```

Live downloads are opt-in. The default command remains fixture-driven.

## Secrets

Do not commit `.env` or provider keys. OpenAI API keys are outside the project boundary.

## Scheduling

Codex Automation is explicitly out of scope. GitHub Actions or local cron may be considered
after the fixture-driven and local daily report paths are stable.
