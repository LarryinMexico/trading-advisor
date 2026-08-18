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
uv run python scripts/run_daily.py --use-live-data --use-llm \
  --llm-model openai/gpt-oss-120b
uv run python scripts/run_weekly.py --use-llm \
  --llm-model openai/gpt-oss-120b
```

`--llm-provider` defaults to `config/providers.yml`'s `default_llm_provider` (currently `groq`),
so it can be omitted for the normal path; the model must belong to whichever provider ends up
selected. Pass `--llm-provider gemini --llm-model gemini-3.5-flash` to force Gemini — note its
free tier caps generate_content at 20 requests per day and rejects batches larger than one
ticker, so a full-watchlist run does not fit (see `config/providers.yml`'s comment).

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
the latest seven calendar days from SQLite and calls no live data provider by default:

```bash
uv run python scripts/run_weekly.py \
  --report-date 2026-06-25 \
  --use-llm \
  --llm-model openai/gpt-oss-120b
```

`--refresh-stale-fundamentals` is the one exception, and the only network access the weekly run
performs. It re-fetches SEC fundamentals for watchlist symbols whose stored snapshot fails
validation (missing, stale or invalid), inside the usual `MAX_SEC_REQUESTS_PER_RUN` budget, and
reports the attempt/repair counts as report warnings. Without it the weekly report can only ever be
as good as the last daily run: a symbol whose SEC refresh failed keeps the readiness gate closed
with no route to recovery, which is why the scheduled workflow passes the flag:

```bash
uv run python scripts/run_weekly.py \
  --report-date 2026-06-25 \
  --use-llm \
  --refresh-stale-fundamentals \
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

`MAX_LLM_REQUESTS_PER_RUN` caps retry attempts *per batch request*, not the total number of HTTP
calls in a run. Groq (the current default) never batches -- one ticker per run -- so the
distinction does not apply there. It matters for Gemini: its requests are split into batches by
`llm/budget.py::plan_batches`, capped by `GEMINI_BATCH_SIZE_TARGET` (currently 1, a schema limit
rather than a token one), so a 16-ticker watchlist issues 16 calls regardless of
`MAX_LLM_REQUESTS_PER_RUN=1` -- which does not fit in the free tier's 20-per-day
`generate_content` quota alongside anything else that day.

The actual free-tier `requests_per_minute`/`tokens_per_minute_budget` numbers live only in
`config/providers.yml`'s `gemini` block (with a comment pointing at Google's current rate-limit
page) rather than duplicated here, since Google changes them without notice and a second copy in
prose is a second thing that goes stale. Check that file, not this doc, for the numbers currently
in effect.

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

Before asking the main report pipeline to use a live provider, check which models are available to
your current key(s):

```bash
uv run python scripts/check_llm_models.py
```

The script checks whichever of `GROQ_API_KEY`/`GEMINI_API_KEY` is set (or pass `--provider groq` /
`--provider gemini` to require one explicitly), calling each provider's `/models` listing endpoint
and then sending a minimal completion probe for each candidate model. It does not print the API
key.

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
  --llm-model openai/gpt-oss-120b \
  --send-email

uv run python scripts/run_weekly.py \
  --use-llm \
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
- Push review runs stay pinned to Groq `openai/gpt-oss-20b` during the first content-validation
  stage and do not publish SQLite/calibration state artifacts. Scheduled/manual runs use Groq
  `openai/gpt-oss-120b` (the `config/providers.yml` default since 2026-08-10), which analyses the
  top-ranked ticker in one request; the rest of the watchlist gets insufficient-evidence rows.
- SQLite state retention for 30 days (`trading-advisor-state`, restored automatically at the
  start of the next scheduled/manual run).
- A separate gzip-compressed `data/app.db` snapshot (`trading-advisor-db-snapshot`) retained for
  90 days as a manual recovery backstop if the 30-day rolling state artifact ever expires or the
  restore chain breaks across several failed runs. See "Cold-start / disaster recovery" below.
- JSON/HTML report artifact retention for 14 days.
- The Saturday weekly run (never daily or push) re-runs `scripts/calibrate_quant_scores.py
  --fetch-live --model-version deterministic-quant-v1` before generating that week's report,
  refreshing `data/artifacts/quant-calibration-latest.json` and re-uploading it as the
  `quant-calibration-latest` artifact. This is what makes the stale-manifest fail-closed in
  `analytics/calibration.py` self-heal: without a weekly refresh, the restored manifest only ever
  gets older until it expires into `stale` (treated the same as `failed` -- watch-only). The step
  runs with `continue-on-error: true`; a failed refresh just leaves that week's report using the
  previously restored manifest rather than blocking generation or delivery.

`.github/workflows/ci.yml` runs Ruff, formatting, pytest, and fixture sample-report generation on
every pull request and push to `main`. It does not use repository secrets or live providers.

Add private repository secrets:

```bash
gh secret set GROQ_API_KEY --body "$GROQ_API_KEY"
gh secret set GEMINI_API_KEY --body "$GEMINI_API_KEY"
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

## Historical data backfill (calibration)

`data/app.db` accumulates daily bars through the live pipeline over time, but factor
calibration needs deep, broad history that the daily run alone won't build quickly: 10+ years
per symbol, across the watchlist plus a much larger calibration-only universe
(`config/calibration_universe.yml`, ~100 large-cap symbols; see the comments in that file for
why it exists). `scripts/backfill_history.py` fills that gap in one pass, without touching the
live daily/weekly report path:

```bash
# Stooq full-history backfill only (no API key required, safe default):
uv run python scripts/backfill_history.py

# Also backfill the watchlist from Twelve Data (outputsize=5000, opt-in via budget):
uv run python scripts/backfill_history.py --max-twelve-data-credits 20
```

What it does:

- Fetches full Stooq history (`collectors/stooq.py::collect_stooq_daily_history`) for every
  symbol in the watchlist, `market_universe.yml`, and `calibration_universe.yml`, tagged
  `provider="stooq-backfill"`.
- If `TWELVE_DATA_API_KEY` is set and `--max-twelve-data-credits` is above 0, also re-fetches the
  watchlist from Twelve Data at `outputsize=5000`, tagged `provider="twelve-data"` (the same tag
  live collection uses).
- Where both providers cover the same symbol/date, it does **not** discard either row --
  `market_bar`'s primary key is `(symbol, date, provider)`, so both are kept for lineage/audit.
  `db.py::load_market_bars` already prefers `twelve-data` over `stooq`/`stooq-backfill` on read,
  so this is safe: the live report path is unaffected, and calibration gets the deepest available
  history. Overlapping closes that differ by more than 1% are printed as data-quality warnings
  (worth a look, but do not block the backfill).
- Bars are upserted idempotently; re-running the script is always safe.

Run it once to seed history, then periodically (e.g. after adding symbols to
`calibration_universe.yml`) to extend coverage. It is a manual/local operation, not part of the
scheduled workflow, since it is a one-shot seeding step rather than something that needs to run
daily.

### Cold-start / disaster recovery

If `data/app.db` is ever lost (expired 30-day state artifact, corrupted database, fresh clone):

1. Download the latest `trading-advisor-db-snapshot` artifact from a recent `scheduled-reports`
   run (`gh run download <run-id> -n trading-advisor-db-snapshot`), then
   `gunzip -c app.db.gz > data/app.db` to restore the most recent daily-pipeline state.
2. If no snapshot artifact is available at all (e.g. past the 90-day retention window), start
   from an empty database and run `uv run python scripts/backfill_history.py
   --max-twelve-data-credits 20` to rebuild deep history from scratch. This is a few minutes of
   network I/O, not a multi-day recovery.
3. Either way, let the next scheduled run proceed normally -- it uploads a fresh
   `trading-advisor-state` artifact and compressed snapshot automatically.
