# trading-advisor

Local-first decision-support research system for a user-defined US stock watchlist.

Phase 9 builds an evidence-first daily and weekly research workflow with deterministic market
analytics, cited Groq synthesis, watchlist-wide risk analysis, and scheduled Gmail delivery. It does
not use OpenAI API keys, Codex Automation, broker APIs, or paid infrastructure.

## Scope

- Produces HTML and JSON research report files.
- Supports evidence-backed `buy`, `hold`, `sell`, and `watch` stances.
- Uses SQLite + FTS5 for local retrieval.
- Uses Twelve Data, Finnhub, FRED, SEC, official calendars/RSS, and Yahoo fallback only when
  live access is explicitly enabled.
- Emails a self-contained Traditional Chinese report with no attachments.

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
uv run python scripts/check_live_sources.py --all
uv run python scripts/run_daily.py --use-live-data --use-llm --llm-provider groq \
  --llm-model openai/gpt-oss-120b
uv run python scripts/run_weekly.py --use-llm --llm-provider groq \
  --llm-model openai/gpt-oss-120b
```

Report commands write redacted JSON and HTML diagnostics to `output/`. Fixtures are loaded only
when an explicit fixture path is supplied and are prohibited from scheduled live email.
The daily report retains every configured ticker and forces insufficient or stale coverage to
`watch`.
Report JSON includes `evidence_sources` so each row records whether a source is direct ticker
evidence or market context.
Each evidence source also carries score breakdown fields for relationship, relevance, freshness,
and source quality.
Repeated sources are deduplicated before rendering, and weak market context can be filtered by
score threshold.
Live report JSON includes deterministic market regime, technical metrics, aligned fundamentals,
quant scores, source catalog, provider health, and strict-schema Groq synthesis. Groq may add a
second opinion but cannot change quant scores, quant stances, source attribution, or market data.

## Configuration

- `config/watchlist.yml` is intentionally user-owned and should not be hardcoded in Python.
- `config/symbols.yml` configures company names, ticker aliases, sector, asset type, SEC CIK,
  forms, and companyfacts eligibility.
- `config/market_universe.yml` configures cross-asset, sector, and FRED regime inputs.
- `config/rss_feeds.yml` configures optional live RSS feed URLs.
- `config/providers.yml` configures free-tier or local-first providers.
- `config/report.yml` configures report output defaults.

The V0 watchlist is US-listed and research-oriented. It includes `NBIS` for Nebius and
`CRWV` for CoreWeave. This is a test universe for report generation, not investment advice.

## Data Sources

- Twelve Data: primary 120-session daily OHLCV, rate-limited to 8 credits/minute.
- Yahoo chart: missing-symbol fallback only. Stooq is not used by the Phase 9 live path.
- Finnhub: company news, general market news, earnings calendar, and seven-day profile cache.
- FRED: rates, curve, credit spread, volatility, inflation, and labor indicators.
- SEC EDGAR: daily submissions; companyfacts only for eligible equities/ADRs and cached for seven
  days. ETFs never request companyfacts.
- BLS calendar and Federal Reserve Monetary Policy RSS: official macro events and policy news.
- CNBC Markets RSS: fallback news that still requires ticker or configured alias matching.

No live provider is called unless `--use-live-data` or a source-specific opt-in flag is passed.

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

Daily and weekly reports can be sent through Gmail SMTP as self-contained Traditional Chinese
HTML email. No HTML or JSON attachment is sent. The email covers the configured watchlist and does
not require or process private holdings, quantities, cost basis, market value, or P&L.

Email readiness requires complete/fresh watchlist and market-universe data, zero fixture
evidence, and valid cited Groq synthesis. Failure sends a sanitized data-quality alert instead of
investment conclusions.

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

If the provider is disabled, unavailable, or returns invalid JSON, the pipeline still writes
diagnostic JSON/HTML with deterministic fallback, but the readiness gate blocks the investment
email.

Use `scripts/report_status.py` to inspect whether synthesis came from Groq or fallback:

```bash
uv run python scripts/report_status.py output/2026-06-09-daily-report.json
```

Groq model checks can be run locally with:

```bash
uv run python scripts/check_groq_models.py
```

The scheduled workflow uses `openai/gpt-oss-120b` through Groq free-tier access. Model
availability remains provider-controlled; `scripts/check_groq_models.py` verifies the current
key before use.

## Agent-local Guidance

Codex may use relevant local skills/plugins directly while working on this project, but
agent-local harness files such as `.agents/` and `.codex/` are not part of the repository
contract and should remain untracked. Broker, execution, or paid OpenAI-specific integrations
remain outside the project boundary.
