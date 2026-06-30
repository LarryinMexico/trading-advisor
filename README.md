# trading-advisor

Local-first decision-support research system for a user-defined US stock watchlist.

The V0 milestone builds the harness, schema, fixture-driven sample report, and tests.
It does not require OpenAI API keys, Codex Automation, broker APIs, or paid infrastructure.

## Scope

- Produces HTML and JSON research report files.
- Supports evidence-backed `buy`, `hold`, `sell`, and `watch` stances.
- Uses SQLite + FTS5 for local retrieval.
- Keeps providers configurable and starts with fixtures before live APIs.

## Non-goals

- Trade execution
- Broker integration
- Order placement
- Position sizing
- Portfolio allocation
- Autonomous rebalancing
- OpenAI paid API services
- Codex Automation

## Quickstart

```bash
uv sync --all-extras --dev
uv run pytest -q
uv run ruff check .
uv run python -m trading_advisor.pipelines.sample_report
uv run python -m trading_advisor.pipelines.daily_report
uv run python -m trading_advisor.pipelines.daily_report --stooq-csv-dir tests/fixtures/stooq
uv run python -m trading_advisor.pipelines.daily_report --rss-xml-path tests/fixtures/rss/market_news.xml
uv run python -m trading_advisor.pipelines.daily_report --use-llm --llm-provider groq --llm-model <model>
uv run python scripts/run_daily.py --use-llm --llm-provider groq --llm-model <model>
uv run python -m trading_advisor.pipelines.weekly_report --report-date 2026-06-25
uv run python scripts/run_weekly.py --use-llm --llm-provider groq --llm-model <model>
uv run python scripts/check_rss_feeds.py
uv run python scripts/check_groq_models.py
uv run python scripts/report_status.py output/<date>-daily-report.json
```

The sample and daily report commands write JSON and HTML outputs to `output/` and use fixture
data only.
The daily report is watchlist-driven, so tickers with no fixture evidence are retained and
marked `watch` with missing-data warnings.
Report JSON includes `evidence_sources` so each row records whether a source is direct ticker
evidence or market context.
Each evidence source also carries score breakdown fields for relationship, relevance, freshness,
and source quality.
Repeated sources are deduplicated before rendering, and weak market context can be filtered by
score threshold.
Daily report JSON also includes a `synthesis` section. By default it is generated locally and
deterministically, so no API key is required.

## Configuration

- `config/watchlist.yml` is intentionally user-owned and should not be hardcoded in Python.
- `config/symbols.yml` configures company names, ticker aliases, and SEC CIKs.
- `config/rss_feeds.yml` configures optional live RSS feed URLs.
- `config/providers.yml` configures free-tier or local-first providers.
- `config/report.yml` configures report output defaults.

The V0 watchlist is US-listed and research-oriented. It includes `NBIS` for Nebius and
`CRWV` for CoreWeave. This is a test universe for report generation, not investment advice.

## Data Sources

V0 starts offline and fixture-driven. The first keyless live-data adapter is Stooq daily CSV:

- `--stooq-csv-dir <dir>` loads local Stooq-style CSV files for deterministic testing.
- `--use-stooq-live` opts into live Stooq CSV downloads.
- When Stooq is blocked by browser verification, the live pipeline attempts a no-key Yahoo chart
  fallback for the same market-data slot.
- Live Stooq access is disabled unless the command flag is provided.

RSS is the first keyless text evidence adapter:

- `--rss-xml-path <file>` loads local RSS XML for deterministic testing.
- `--rss-url <url>` opts into live RSS downloads for one feed.
- `config/rss_feeds.yml` can hold a persistent list of RSS URLs.
- `--use-config-rss-feeds` opts into the URLs stored in `config/rss_feeds.yml`.
- Configured RSS feeds are not fetched by the default command.
- RSS items are retained only when they mention configured watchlist tickers or known aliases.
  Aliases come from `config/symbols.yml`.
- Federal Reserve macro items without ticker matches become SPY/QQQ/TLT market context.
- The configured Fed and CNBC feeds are enabled, but still require
  `--use-config-rss-feeds` before any network request.

SEC EDGAR is the first keyless filings/fundamentals adapter:

- `--use-sec-live` opts into live SEC submissions and companyfacts requests.
- `SEC_USER_AGENT` must be set before live SEC access.
- `MAX_PROVIDER_REQUESTS_PER_RUN` must be at least `2` before live SEC access.
- `--sec-lookback-days` and `--sec-forms` control recent filing evidence.

## Weekly Report

Weekly reports read the most recent seven calendar days from SQLite and do not re-fetch live
providers. Each ticker row includes `previous_stance` and `stance_change` compared with the
previous weekly report.

```bash
uv run python scripts/run_weekly.py \
  --use-llm \
  --llm-provider groq \
  --llm-model openai/gpt-oss-120b
```

## Email And Scheduling

Daily and weekly reports can be sent through Gmail SMTP with a concise HTML digest as the message
body. The full HTML report and JSON report are attached. Email delivery requires a live Groq
synthesis and a ready report; fallback reports are not sent.

GitHub Actions runs:

- Daily: Monday-Friday at 08:00 Asia/Taipei.
- Weekly: Saturday at 09:00 Asia/Taipei.

The workflow stores SQLite state in private workflow artifacts rather than committing databases
or generated reports to Git.

## Optional LLM Synthesis

External LLM synthesis is opt-in and guarded by `config/providers.yml`:

- `live_api_enabled` must be `true`, or `.env` must set `ALLOW_LIVE_API=true`.
- The selected provider must have `max_requests_per_run` greater than `0`, or `.env` must set
  `MAX_LLM_REQUESTS_PER_RUN` above `0`.
- `--use-llm` must be passed.
- `--llm-provider` may be `groq`, `gemini`, or `ollama`.
- `--llm-model` must be provided unless `LLM_MODEL_REPORT` is set.

If the provider is disabled, missing credentials, unavailable, or returns invalid JSON, the
pipeline falls back to local deterministic synthesis and still writes JSON and HTML.

Use `scripts/report_status.py` to inspect whether synthesis came from Groq or fallback:

```bash
uv run python scripts/report_status.py output/2026-06-09-daily-report.json
```

Groq model checks can be run locally with:

```bash
uv run python scripts/check_groq_models.py
```

Current working Groq candidates for report synthesis include:

- `openai/gpt-oss-120b`
- `llama-3.3-70b-versatile`
- `openai/gpt-oss-20b`
- `llama-3.1-8b-instant`
- `qwen/qwen3-32b`
- `meta-llama/llama-4-scout-17b-16e-instruct`

## Agent-local Guidance

Codex may use relevant local skills/plugins directly while working on this project, but
agent-local harness files such as `.agents/` and `.codex/` are not part of the repository
contract and should remain untracked. Broker, execution, or paid OpenAI-specific integrations
remain outside the project boundary.
