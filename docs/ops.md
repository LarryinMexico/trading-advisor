# Operations

Local commands and GitHub Actions use the same evidence-first report and readiness gates.

## Commands

```bash
uv sync --all-extras --dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python -m trading_advisor.pipelines.sample_report
uv run python scripts/check_live_sources.py --all
uv run python scripts/run_daily.py --use-live-data --use-llm --llm-provider groq \
  --llm-model openai/gpt-oss-120b
uv run python scripts/run_weekly.py --use-llm --llm-provider groq \
  --llm-model openai/gpt-oss-120b
```

## Optional live data

Live downloads remain explicit opt-in. `--use-live-data` enables configured Twelve Data,
Finnhub, SEC, FRED, BLS, and enabled RSS sources. Yahoo is used only for missing market symbols.
The default pipeline command does not access the network.

Check RSS config without fetching live feeds:

```bash
uv run python scripts/check_rss_feeds.py
```

Fetch enabled RSS feeds only when explicitly requested:

```bash
uv run python scripts/check_rss_feeds.py --use-live
```

Validate all configured live sources without printing credentials:

```bash
uv run python scripts/check_live_sources.py --all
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

Email is a self-contained Traditional Chinese HTML report with no attachments. Redacted JSON and
HTML remain private workflow diagnostics only.

Send a local daily or weekly report:

```bash
uv run python scripts/run_daily.py \
  --use-live-data \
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

The email readiness gate rejects incomplete/stale watchlist or market data, fixture evidence,
invalid source ids, unexpected private position fields, empty weekly reports, and invalid weekly
windows. A controlled evidence-first synthesis fallback may send deterministic content only. A
failed production gate sends a sanitized data-quality email and exits nonzero.

## GitHub Actions scheduling

`.github/workflows/scheduled-reports.yml` provides:

- Monday-Friday 08:00 Asia/Taipei daily reports.
- Saturday 09:00 Asia/Taipei weekly reports.
- Manual `workflow_dispatch` for either report type.
- Automatic live daily generation, readiness validation, and review email after relevant pushes
  to `main`.
- Push review runs use Groq `openai/gpt-oss-20b` during the first content-validation stage and do
  not publish SQLite/calibration state artifacts. Scheduled/manual runs retain
  `openai/gpt-oss-120b`.
- SQLite state retention for 30 days.
- JSON/HTML report artifact retention for 14 days.

`.github/workflows/ci.yml` runs Ruff, formatting, pytest, and fixture sample-report generation on
every pull request and push to `main`. It does not use repository secrets or live providers.

Add private repository secrets:

```bash
gh secret set GROQ_API_KEY --body "$GROQ_API_KEY"
gh secret set SEC_USER_AGENT --body "$SEC_USER_AGENT"
gh secret set TWELVE_DATA_API_KEY --body "$TWELVE_DATA_API_KEY"
gh secret set FINNHUB_API_KEY --body "$FINNHUB_API_KEY"
gh secret set FRED_API_KEY --body "$FRED_API_KEY"
gh secret set SMTP_USERNAME --body "$SMTP_USERNAME"
gh secret set SMTP_APP_PASSWORD --body "$SMTP_APP_PASSWORD"
gh secret set REPORT_EMAIL_TO --body "$REPORT_EMAIL_TO"
```

Manual execution remains available for weekly tests or explicit email delivery:

```bash
gh workflow run scheduled-reports.yml -f report_type=daily
gh run watch
```

Relevant code/config pushes to `main` automatically run the live daily path, readiness gate, and
review email, so routine validation does not require `workflow_dispatch`. After the small-model
email is approved, change the push model to `openai/gpt-oss-120b` and push once more for the final
content review. Scheduled/manual runs upload SQLite and redacted report artifacts before sending
email. If generation, readiness, or SMTP delivery fails, the workflow is marked failed while
available diagnostics remain private in Actions artifacts.

Codex Automation remains explicitly out of scope.
