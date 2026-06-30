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
uv run python -m trading_advisor.pipelines.daily_report --rss-xml-path tests/fixtures/rss/market_news.xml
uv run python -m trading_advisor.pipelines.daily_report --use-llm --llm-provider groq --llm-model <model>
uv run python scripts/run_daily.py --use-llm --llm-provider groq --llm-model <model>
uv run python -m trading_advisor.pipelines.weekly_report --report-date 2026-06-25
uv run python scripts/run_weekly.py --use-llm --llm-provider groq --llm-model <model>
```

## Optional live data

The Stooq adapter can download daily CSV data without an API key:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-stooq-live
```

Live downloads are opt-in. The default command remains fixture-driven.

RSS live feeds are also opt-in:

```bash
uv run python -m trading_advisor.pipelines.daily_report --rss-url https://example.com/feed.xml
```

Persistent RSS feed URLs can be stored in `config/rss_feeds.yml`. Ticker aliases used to tag
RSS items are configured in `config/symbols.yml`.

To fetch URLs from `config/rss_feeds.yml`, opt in explicitly:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-config-rss-feeds
```

The default daily command does not fetch configured RSS feeds.

Check RSS config without fetching live feeds:

```bash
uv run python scripts/check_rss_feeds.py
```

Fetch enabled RSS feeds only when explicitly requested:

```bash
uv run python scripts/check_rss_feeds.py --use-live
```

SEC live data is opt-in and requires a descriptive User-Agent:

```bash
SEC_USER_AGENT="trading-advisor your-email@example.com"
MAX_PROVIDER_REQUESTS_PER_RUN=2
uv run python -m trading_advisor.pipelines.daily_report --use-sec-live --sec-lookback-days 30 --sec-forms 10-K,10-Q,8-K
```

SEC fixture-backed tests can run without live network access.

## Weekly report

Run daily ingestion during the week to accumulate SQLite source items. Weekly generation reads
the latest seven calendar days from SQLite and does not call live data providers:

```bash
uv run python scripts/run_weekly.py \
  --report-date 2026-06-25 \
  --use-llm \
  --llm-provider groq \
  --llm-model openai/gpt-oss-120b
```

## Optional LLM synthesis

The default daily report includes local deterministic synthesis and requires no API key:

```bash
uv run python -m trading_advisor.pipelines.daily_report
```

To test a live LLM provider:

1. Copy `.env.example` to `.env`.
2. Set the provider key if needed.
3. Set `ALLOW_LIVE_API=true`.
4. Set `MAX_LLM_REQUESTS_PER_RUN=1`.
5. Pass `--use-llm`, `--llm-provider`, and `--llm-model`.

You can also enable the same guards in `config/providers.yml` by setting
`live_api_enabled: true` and raising the provider `max_requests_per_run` above `0`.

Provider examples:

```bash
GROQ_API_KEY=...
GEMINI_API_KEY=...
LLM_MODEL_REPORT=openai/gpt-oss-120b
ALLOW_LIVE_API=true
MAX_LLM_REQUESTS_PER_RUN=1
```

Then run one provider command:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-llm --llm-provider groq --llm-model <groq-model>
uv run python -m trading_advisor.pipelines.daily_report --use-llm --llm-provider gemini --llm-model <gemini-model>
uv run python -m trading_advisor.pipelines.daily_report --use-llm --llm-provider ollama --llm-model <local-model>
uv run python scripts/report_status.py output/2026-06-09-daily-report.json
```

For Ollama, no API key is required. Keep `OLLAMA_BASE_URL=http://localhost:11434` unless you
run Ollama elsewhere.

If the provider call fails or returns invalid JSON, the report falls back to local deterministic
synthesis.

Before asking the main report pipeline to use Groq, check which models are available to your
current key:

```bash
uv run python scripts/check_groq_models.py
```

The script calls Groq `/models` and then sends a minimal chat completion probe for each
candidate. It does not print the API key.

## Secrets

Do not commit `.env` or provider keys. OpenAI API keys are outside the project boundary.

## Gmail email delivery

Gmail requires 2-Step Verification and an App Password. Add these values to `.env` for local
testing:

```env
SMTP_USERNAME=your-account@gmail.com
SMTP_APP_PASSWORD=your-16-character-app-password
REPORT_EMAIL_TO=recipient@example.com
REPORT_EMAIL_FROM=
```

`REPORT_EMAIL_FROM` is optional and defaults to `SMTP_USERNAME`.

Email body is a concise HTML digest. The full HTML report and JSON payload are attached for
long-form evidence review.

Send a local daily or weekly report:

```bash
uv run python scripts/run_daily.py \
  --use-stooq-live \
  --use-sec-live \
  --use-config-rss-feeds \
  --use-llm \
  --llm-provider groq \
  --llm-model openai/gpt-oss-120b \
  --send-email

uv run python scripts/run_weekly.py \
  --use-llm \
  --llm-provider groq \
  --llm-model openai/gpt-oss-120b \
  --send-email
```

The email readiness gate rejects fallback synthesis, incomplete watchlists, fixture-only daily
reports, empty weekly reports, and invalid weekly windows.

## GitHub Actions scheduling

`.github/workflows/scheduled-reports.yml` provides:

- Monday-Friday 08:00 Asia/Taipei daily reports.
- Saturday 09:00 Asia/Taipei weekly reports.
- Manual `workflow_dispatch` for either report type.
- SQLite state retention for 30 days.
- JSON/HTML report artifact retention for 14 days.

Add private repository secrets:

```bash
gh secret set GROQ_API_KEY --body "$GROQ_API_KEY"
gh secret set SEC_USER_AGENT --body "$SEC_USER_AGENT"
gh secret set SMTP_USERNAME --body "$SMTP_USERNAME"
gh secret set SMTP_APP_PASSWORD --body "$SMTP_APP_PASSWORD"
gh secret set REPORT_EMAIL_TO --body "$REPORT_EMAIL_TO"
```

Run and monitor a manual test:

```bash
gh workflow run scheduled-reports.yml -f report_type=daily
gh run watch
```

The workflow uploads SQLite and report artifacts before sending email. If readiness or SMTP
delivery fails, the workflow is marked failed while the generated artifacts remain available.

Codex Automation remains explicitly out of scope.
