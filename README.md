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
The single Groq request acts as a compact investment committee: Macro, Quant/Technical,
Fundamental, News/Event, Bull, Bear, and Risk Chair. The free-tier prompt currently selects the
single highest-priority, best-supported ticker for role-by-role review; the schema permits up to
three. All configured tickers remain in the deterministic table.

## How Quant Scores Work

The report uses deterministic, explainable rules. These scores are research diagnostics: they are
not a probability of profit, a forecast return, or a substitute for independent investment
judgment. The live report path still uses `deterministic-quant-v1`; its weights and thresholds are
heuristic until the walk-forward calibration workflow demonstrates stable out-of-sample predictive
value. `deterministic-quant-v2` is currently a shadow-only calibration research artifact and does
not change report stances.

### Market Regime

The market regime combines six signals: trend, breadth, credit, rates, volatility, and sectors.
Each available signal contributes `-1`, `0`, or `+1`, so the total ranges from `-6` to `+6`.
`score >= 2` is `risk-on`, `score <= -2` is `risk-off`, and the remaining range is `neutral`.
Agreement is the larger of the positive or negative signal counts divided by the number of
available signals. For example, a score of `+4` with four positive and two neutral signals is
displayed as "4 of 6 signals positive", not as a percentage return.

### Daily Tactical Score

Every dimension ranges from `-100` to `+100`. The weighted sum therefore also ranges from `-100`
to `+100`.

| Dimension | Weight |
| --- | ---: |
| `trend` | 25% |
| `relative_strength` | 20% |
| `momentum` | 15% |
| `volume_volatility` | 10% |
| `events` | 20% |
| `regime` | 10% |

If data coverage is below `0.75`, the stance is forced to `watch`. Otherwise, scores at or above
`+25` map to `buy`, scores at or below `-25` map to `sell`, and scores between those thresholds
map to `watch`. Calibration controls how those labels are shown to readers: validated manifests may
show formal Buy/Sell/Watch, unvalidated or insufficient manifests show rule-based labels, and failed
manifests keep the formal stance at Watch while displaying only bias labels such as strong, weak, or
neutral. A score exactly at a threshold is a borderline signal, not a strong conviction.

Example calculations from the current rules:

```text
AAPL: trend +25 + relative strength +10 + regime +10 = +45 (buy)
QQQ:  trend -12.5 + relative strength -10 + momentum -15 + regime +10 = -27.5 (sell)
```

### Weekly Strategic Score

The weekly score uses period-aligned fundamentals and medium-term context:

| Dimension | Weight |
| --- | ---: |
| `growth` | 20% |
| `profitability_cashflow` | 20% |
| `balance_sheet` | 15% |
| `valuation` | 15% |
| `catalysts` | 10% |
| `medium_trend` | 10% |
| `macro` | 10% |

### Signal Quality

The internal `confidence` field is shown to readers as signal quality. It is calculated as:

```text
min(0.95, coverage * freshness * non-zero signal agreement)
```

Coverage measures which required inputs are available, freshness penalizes stale market data,
and agreement measures whether the non-zero dimensions point in the same direction. A value of
`0.95` means that the available inputs are fresh and internally consistent; it does not mean that
the ticker has a 95% chance of rising or that the recommendation has a 95% historical hit rate.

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

SEC fundamentals can be cross-checked manually against EdgarTools without adding it to the
scheduled runtime:

```bash
uv sync --extra validation --dev
uv run python scripts/validate_sec_fundamentals.py \
  --symbols AAPL,MSFT,META,AVGO,JPM,NBIS
```

This command is a validation oracle for period ends and key values. The production parser remains
the lightweight implementation in this repository.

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
evidence, confirmed company-news subjects for directional claims, future-dated catalysts, and
valid cited Groq synthesis. Failure sends a sanitized data-quality alert instead of investment
conclusions.

The email includes a short score guide. `+25` or above is `buy`, `-25` or below is `sell`, and the
middle range is `watch`; coverage below `75%` forces `watch`. Signal quality describes data
coverage, freshness, and agreement, not win probability.

GitHub Actions runs:

- CI on every pull request and push to `main`: Ruff, formatting, pytest, and sample report.
- Live daily readiness validation and review email after relevant code/config pushes to `main`,
  without production state upload. The first content-review stage uses Groq
  `openai/gpt-oss-20b`; scheduled/manual delivery retains `openai/gpt-oss-120b`.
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
diagnostic JSON/HTML with deterministic fallback. A required evidence-first report may pass
readiness only with the controlled provider-only fallback and renders no AI opinions; other
fallback reports remain blocked.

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

## Quant Calibration

The deterministic score can be evaluated without enabling execution or portfolio simulation. The
calibration command optionally backfills up to five years of Twelve Data daily bars, then writes an
ignored point-in-time v1 manifest with 5D/20D forward returns, rank IC, ICIR, stance hit rates,
score-bucket results, and expanding walk-forward folds:

```bash
uv run python scripts/calibrate_quant_scores.py --fetch-live
```

The v1 command requires at least 756 SPY sessions and does not tune weights or thresholds. Its
`price-regime-only` scope deliberately excludes historical news and filing signals unless those
point-in-time datasets are added later. A failed or insufficient result must not be presented as
validated predictive performance. Pass the resulting manifest to a report command with
`--calibration-manifest`; a manifest marked `failed` keeps factor diagnostics but forces the
deterministic stance to `watch` and the email displays only strong/weak/neutral bias labels.
Scheduled reports restore the latest `quant-calibration-latest` artifact when present; manifests
with the wrong model version or history older than 90 days are treated as unvalidated.

The experimental v2 path is manual and shadow-only:

```bash
uv run python scripts/calibrate_quant_scores.py \
  --fetch-live \
  --model-version deterministic-quant-v2 \
  --output data/artifacts/quant-calibration-v2-shadow.json
```

`deterministic-quant-v2` evaluates price/volume factors only, derives fold weights from training
data before scoring the test fold, uses close-T signals with next-session-open entry references,
reports absolute and SPY-excess 5D/20D outcomes, and records 0/10/25 bps cost sensitivity. Its
manifest always includes `shadow_mode: true` and `live_signal_enabled: false`; it is not consumed by
scheduled reports or report stance generation.

## Agent-local Guidance

Codex may use relevant local skills/plugins directly while working on this project, but
agent-local harness files such as `.agents/` and `.codex/` are not part of the repository
contract and should remain untracked. Broker, execution, or paid OpenAI-specific integrations
remain outside the project boundary.
