# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project

`trading-advisor` is a local-first, evidence-first decision-support research system for a
user-defined US stock watchlist. It generates daily/weekly reports with cited `buy`/`hold`/
`sell`/`watch` stances and emails a self-contained Traditional Chinese HTML summary. It is not a
trading system.

**Hard boundaries (do not cross without an explicit user instruction changing them):**
- No OpenAI API keys, no Codex Automation, no broker integration, trade execution, order
  placement, position sizing, portfolio allocation, or autonomous rebalancing.
- Never hardcode the user's watchlist in Python — `config/watchlist.yml` is user-owned.
- Prefer free-tier or local-first providers; all external providers must be configurable and
  usage-guarded (request/credit budgets).

**Source of truth docs** (read before changing behavior in that area — they are kept current,
not aspirational):
- `docs/architecture.md` — system design, provider fallback chains, delivery flow
- `docs/schemas.md` — data contracts (source items, report payload, provider envelope)
- `docs/prompt-contracts.md` — LLM input/output contracts, required/prohibited output
- `docs/ops.md` — commands, secrets, GitHub Actions scheduling, backfill/disaster recovery
- `README.md` — scope, quant scoring math (factor weights, regime, signal quality), config file
  reference

## Commands

```bash
uv sync --all-extras --dev          # install deps (+ validation extra for EdgarTools oracle)
uv run pytest -q                    # full test suite (offline, fixture-driven, no network)
uv run pytest tests/test_reports.py -q                      # one file
uv run pytest tests/test_reports.py::test_name -q           # one test
uv run ruff check .                 # lint
uv run ruff format .                # format (format --check . for CI-style check-only)
uv run python -m trading_advisor.pipelines.sample_report    # fixture-driven sample report
uv run python scripts/check_live_sources.py --all           # validate live provider config, no secrets printed
uv run python scripts/check_llm_models.py                   # probe which Groq/Gemini models the configured key(s) can actually call
uv run python scripts/run_daily.py --use-live-data --use-llm --llm-model openai/gpt-oss-120b
uv run python scripts/run_weekly.py --use-llm --llm-model openai/gpt-oss-120b
uv run python scripts/report_status.py output/<date>-<type>-report.json   # inspect live vs fallback synthesis
uv run python scripts/backfill_history.py --max-twelve-data-credits 20    # deep history for calibration (one-shot, not scheduled)
uv run python scripts/calibrate_quant_scores.py --fetch-live              # v1 walk-forward calibration manifest
```

No command touches the network unless `--use-live-data`, `--use-llm`, or a source-specific opt-in
flag is passed. Tests run entirely offline against fixtures. `--llm-provider` defaults to
`config/providers.yml`'s `default_llm_provider` (`groq`), and `--llm-model` must name a model
belonging to whichever provider is selected — a Gemini model name sent to Groq is just a
different failure. Pass `--llm-provider gemini --llm-model gemini-3.5-flash` to force Gemini.

## Architecture

### Evidence-first pipeline (the core flow)

```
explicit live opt-in
  -> Twelve Data market bars + Yahoo missing-symbol fallback (collectors/)
  -> drop bars newer than the completed US-session cutoff (analytics/market_session.py)
  -> Finnhub news/events/profiles + SEC/FRED/BLS/official RSS (collectors/)
  -> normalize + persist to SQLite (db.py)
  -> compute market regime, technical metrics, aligned fundamentals, quant scores
     (analytics/factors.py, scoring.py, fundamentals.py, market.py)
  -> build prompt-local evidence refs from the payload + source catalog
  -> Gemini full-watchlist qualitative pass, Groq single-ticker fallback (llm/investment_synthesis.py)
  -> validate source ids, evidence roles, freshness, coverage, privacy (delivery/readiness.py)
  -> render redacted JSON/HTML (reports/render_*.py)
  -> send self-contained Chinese watchlist email (delivery/service.py, reports/render_email_summary.py)
```

Reports must preserve the configured watchlist even when evidence is missing for a ticker — those
rows get `watch` + explicit warnings, never silent omission.

### Module map

- `analytics/` — `factors.py` is the **single source of truth for scoring**: both the live report
  path (`reports/evidence_first.py`) and the walk-forward calibration backtest
  (`analytics/calibration.py`) call the exact same `compute_raw_factor_series` /
  `standardize_snapshot` / `composite_score` functions, so calibration can never silently diverge
  from what a live report would have scored. Price/volume factors use a robust median/MAD
  z-score against each symbol's own trailing 252-session history (not cross-sectional — the
  16-symbol watchlist is too small for that). `scoring.py` holds the two weight profiles
  (`TACTICAL_WEIGHTS` for daily, `STRATEGIC_WEIGHTS` for weekly); see the README's "How Quant
  Scores Work" for the full tables and the composite-score formula.
- `collectors/` — one module per external provider (Twelve Data, Yahoo, Finnhub, FRED, SEC, BLS,
  RSS, Stooq). Every collector returns a standard typed envelope (status, as-of/fetch times,
  request usage, coverage, freshness, warnings, typed records) — see `docs/schemas.md`.
- `net/` — shared HTTP retry (`retry.py`) and cache (`http_cache.py`) layer all collectors use.
- `llm/` — `investment_synthesis.py` is the live evidence-first synthesis path (flat `per_ticker`
  schema, not the old three-role committee); `providers.py` is the low-level HTTP client per
  provider; `budget.py` plans Gemini batches against token/request-rate limits; `synthesis.py` /
  `guardrails.py` are the older/simpler local-only synthesis path used when live LLM is disabled.
- `reports/` — `evidence_first.py` builds the report payload; `builder.py` is the older/sample
  path; `render_email_summary.py` is the actual email renderer (the only thing users see —
  `render_html.py`/`render_json.py`/`render_markdown.py` are separate diagnostic renderers, not
  the email); `diffing.py` computes today-vs-previous-report changes for the email's "today's
  changes" section; `status.py` has run-telemetry helpers.
- `delivery/` — `readiness.py` is the fail-closed pre-send gate (see below); `service.py` sends
  via Gmail SMTP and falls back to a sanitized data-quality alert on readiness failure;
  `email.py` builds the MIME message.
- `pipelines/` — `daily_report.py` / `weekly_report.py` / `sample_report.py` are the top-level
  orchestrators `scripts/run_daily.py` etc. call into.
- `memory/` — SQLite + FTS5 local retrieval (chunking, retrieval). Embeddings/vector DB are
  deferred until local retrieval proves insufficient.

### LLM provider fallback chain

Groq `openai/gpt-oss-120b` (single top-ranked ticker) is the default as of 2026-08-10. Gemini
(`gemini-3.5-flash`, batched) held that spot until two free-tier limits closed together: the
`maxItems` ceiling below forced one request per symbol, and `generate_content` is capped at 20
requests **per day**, so one 16-symbol run exhausts the quota and anything after it 429s partway.
Gemini stays fully configurable (`--llm-provider gemini`) and is still the better shape on a paid
tier; the switch is a free-tier economics decision, not a capability one.

The automatic Gemini→Groq retry in `add_investment_synthesis_to_payload` still exists for runs
that explicitly select Gemini: if a Gemini request fails outright at runtime (provider error,
retired model name, exhausted retry budget) and Groq is configured, the whole request is retried
against Groq. It does not cover Gemini being disabled in config (`live_api_enabled: false` or
`max_requests_per_run: 0`) — that is never attempted at all. A successful Groq fallback is
otherwise silent in the final `provider` block (`fallback_reason` stays `None` since Groq itself
didn't fail), so `add_investment_synthesis_to_payload` appends a `payload["warnings"]` entry.

The same silent-degradation trap applies *within* a batched run: once batch 0 succeeds,
`_attempt_synthesis` returns success even if a later batch fails, leaving the remaining symbols on
insufficient-evidence placeholders. It hands the reason back via `INCOMPLETE_BATCH_KEY` so the
caller emits a warning naming the uncovered symbols — without it, "15 of 16 tickers never reached
the model" is invisible in both the JSON and the email.

Gemini's structured-output schema validator rejects a `per_ticker` array whose `maxItems` is too
large for the actual batch **regardless of prompt token count** — a bare 400 `INVALID_ARGUMENT`
that `llm/budget.py::plan_batches`' token accounting can't predict. `GEMINI_BATCH_SIZE_TARGET` in
`investment_synthesis.py` caps batch size for exactly this reason. **This ceiling moves**: it was
2 on 2026-07-26 and 1 on 2026-08-10, and while it was stale every single live run 400'd and fell
back to Groq. Treat the value as a measurement with an expiry date, not a constant — check the
comment next to it, and if requests start 400ing, re-measure by holding the request fixed and
varying only `per_ticker.maxItems` against the real API. Mocked tests cannot catch this class of
failure, so a passing suite is not evidence that a larger batch size is safe.

### Readiness gate (`delivery/readiness.py`)

Fail-closed by design: incomplete/stale watchlist or market data, fixture evidence in a live
report, unconfirmed news subjects, invalid source ids, cross-symbol evidence citations, and
invalid weekly windows all block sending. A blocked send fires `_send_quality_alert` (a sanitized
"data quality" email with no stances/conclusions) and then re-raises, so CI shows the run as
failed even though the user was still notified. When re-validating a finished report payload here
(as opposed to during generation), evidence indexes must be rebuilt with the same ticker scope as
generation used — `build_evidence_index(payload)` called with no `ticker_symbols` needs to resolve
to *every* ticker in the payload, not just SPY, or legitimately-cited per-ticker evidence looks
unknown right before send. This is the kind of cross-module invariant that's easy to break by
changing one call site without the other.

### Calibration

`deterministic-quant-v1` is the only calibration that affects live report stances (walk-forward,
expanding folds, 5D/20D forward returns, rank IC). `deterministic-quant-v2` is a manual,
shadow-only path (`shadow_mode: true`, `live_signal_enabled: false`) that is never consumed by
report generation — see `docs/architecture.md`'s "Quant calibration" section for the full gate
list before touching promotion logic.

### Config files (all user-facing, never hardcode their contents in Python)

`config/watchlist.yml`, `config/symbols.yml` (names/aliases/CIK/sector/asset type),
`config/market_universe.yml` (cross-asset/sector/FRED inputs), `config/rss_feeds.yml`,
`config/providers.yml` (LLM provider budgets/models), `config/report.yml`,
`config/calibration_universe.yml` (calibration-only symbol universe, larger than the watchlist).

## Testing conventions

- Tests run offline against fixtures (`tests/fixtures/`) — no live network access required or
  expected in CI.
- Add or update tests when changing schemas, prompts, provider normalization, retrieval, or report
  rendering (this is enforced by review, not tooling).
- When a bug involves cross-provider behavior (Gemini schema limits, fallback chains), a passing
  mocked test is not sufficient evidence of a fix — the empirical batch-size limit above was only
  found by an actual failing live API call. Prefer verifying against `scripts/check_llm_models.py`
  or a real `--use-live-data --use-llm` run when the change touches live-provider request shape.

## Agent-local files

`AGENTS.md`, `.agents/`, `.codex/`, and `plan.md` are intentionally gitignored — agent-local
harness/planning files, not part of the repository contract. `AGENTS.md` is the project's own
mission/boundaries/cost-policy statement (read it for the Codex-facing equivalent of this file).
This file is the exception: it is committed, because it records empirically-earned
findings (the Gemini `maxItems` ceiling, the readiness-gate evidence-index invariant)
that are expensive to rediscover. `.claude/` is committed too — it carries the
PreToolUse credential guard, a project safety control rather than agent instructions.
`.claude/scheduled_tasks.lock` stays ignored as runtime state.
