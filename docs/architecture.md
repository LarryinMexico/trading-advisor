# Architecture

`trading-advisor` is a local-first research harness. V0 proves the repo shape,
data contracts, SQLite retrieval, and fixture-driven report generation before any live API work.

## Evidence-first flow

```text
explicit live opt-in
  -> Twelve Data market bars + Yahoo missing-symbol fallback
  -> remove bars newer than the completed US-session cutoff
  -> Finnhub news/events/profiles + SEC/FRED/BLS/official RSS
  -> normalize and persist non-sensitive research data in SQLite
  -> compute market regime, technical metrics, aligned fundamentals, and quant scores
  -> build prompt-local evidence refs from the existing payload and source catalog
  -> run a Gemini full-watchlist qualitative pass (Groq single-ticker fallback) with strict-shape JSON Schema
  -> validate source ids, evidence roles, freshness, coverage, and privacy
  -> render redacted JSON/HTML diagnostics
  -> send self-contained Chinese watchlist email
```

The daily report path must preserve the configured watchlist even when the fixture set has no
matching source evidence for a ticker. Missing-evidence rows use a `watch` stance and explicit
warnings so report coverage is visible instead of silently dropping tickers.

## Boundaries

The system stops at decision-support research reports. It can express a research stance
of `buy`, `hold`, `sell`, or `watch`, but it must not produce executable trading instructions,
position sizing, portfolio allocation, broker integration, or autonomous rebalancing.

## Provider strategy

Offline fixture tests require no external APIs. Live reports use only explicitly enabled,
configurable free-tier or official sources. Per-provider request/credit budgets prevent runaway
usage. Groq, Gemini, and Ollama remain configurable. Scheduled/manual evidence-first reports
default to Groq (`openai/gpt-oss-120b`), one tight request scoped to the top-ranked ticker. Gemini
(`gemini-3.5-flash`) was the default until 2026-08-10 for its full-watchlist batching, but its
free tier now caps `generate_content` at 20 requests per day while rejecting batches larger than
one ticker, which makes watchlist-wide coverage unaffordable there — see `config/providers.yml`.
When a run does select Gemini and a request attempt fails outright (provider error or exhausted
retry budget) and Groq is configured, `add_investment_synthesis_to_payload` automatically retries
against Groq rather than giving up to a no-synthesis fallback. This only triggers on a runtime
failure; a Gemini disabled in config is never attempted and does not auto-fall-back. Push
review uses `openai/gpt-oss-20b` and may retry one model-contract failure; provider failures are
not retried.

OpenAI paid API services are not part of this project.

LLM synthesis is a post-processing layer over the deterministic report. It adds cited market,
watchlist-risk, catalyst, and ticker opinions, but cannot overwrite market data, fundamentals,
quant scores, quant stances, signal quality, source ids, or evidence attribution. A live
scheduled/manual evidence-first report may degrade to a deterministic-only email when every
provider in the fallback chain (Gemini, then Groq) fails. Push review instead requires live Groq
synthesis from the expected model; fallback or model mismatch sends only a data-quality alert. The
controlled fallback must
contain provider diagnostics only; the email omits all AI
opinions and labels the degradation explicitly. Fixture, freshness, coverage, fundamental,
citation, and privacy failures remain blocking.

LLM claim validation checks more than source-id existence. It enforces claim type, source type,
same-symbol eligibility, and valid fundamental period. Market and macro sources may provide broad
context; SEC filings and fundamentals never cross ticker boundaries. Unsupported prose is removed
or treated as an observation.

Market-level narrative (`market_view`'s Macro/Quant-Technical/Risk-Chair views) is role separation
inside one model call, not independent agents; each view may only cite evidence refs eligible for
its role, and none of it can alter the deterministic score or stance.

Per-ticker output is flat, not role-based: `per_ticker` holds one qualitative write-up per symbol
(`qualitative_view` — constructive/neutral/cautious, never buy/sell — plus `thesis`, `bull_points`,
`bear_points`, `catalysts`, `risk_flags`, all backed by one shared `evidence_refs` list), replacing
the old three-role-plus-bull/bear/risk-chair committee per ticker. Gemini requests batch across the
whole watchlist (`llm/budget.py::plan_batches`), each batch getting a source budget and source-text
length scaled to how many tickers are in scope. Batch size is capped by
`GEMINI_BATCH_SIZE_TARGET`, a measured limit on Gemini's structured-output schema rather than a
token-budget figure; it is currently 1, so "batched" presently means one request per symbol and
the free tier's 20-per-day `generate_content` quota — not its token budget — is the binding
constraint on a full-watchlist run. A batch failing partway leaves the remaining symbols on
insufficient-evidence rows and raises a warning naming them, since the run otherwise reports
success. The Groq default keeps the original tight
single-ticker selection (one ticker with at least two same-symbol support categories) so the
complete response stays inside Groq's free-tier TPM limit. Selected source ids bound the
model-visible market packet, evidence index, and parser in every case. Python derives source ids
and deterministic numeric fact text from evidence refs; quant stance and score are never in the
schema at all, so the model has no field through which to emit one. The model may add non-numeric
caveats, but email rendering uses Python-owned fact wording for return, spread, macro-change, and
fundamental values. A `per_ticker` item without same-symbol evidence support is downgraded to
`status = insufficient_evidence` (neutral view, no points, no citations) rather than removed, so
the repaired output always names every ticker in scope — including symbols the model skipped
entirely, which Python backfills as `insufficient_evidence` placeholders.
The live provider schema enforces the object shape and length limits, while Python validates and
repairs repairable enum drift before the final source-eligibility gate. In live repair mode,
market commentary that states a VIX, yield, or curve direction without the matching change ref is
replaced with a neutral evidence-insufficient statement; the strict non-repair validator continues
to reject the unsupported wording.

## Live provider routing

The Phase 9 live path is explicitly enabled with `--use-live-data`. Twelve Data supplies at
least 120 daily bars for the watchlist plus cross-asset and sector baskets. Yahoo is used only
for symbols missing from Twelve Data. Stooq remains available only for legacy fixture/manual
compatibility and is not part of the scheduled live path.
Both live providers are filtered before source-item creation, metrics, SQLite persistence, and LLM
evidence. The shared `America/New_York` cutoff excludes the current day's bar before 16:15 ET and
accepts it at or after 16:15. Weekends resolve to Friday, holidays fall back because no bar exists,
early closes remain conservatively excluded until 16:15, and weekly DB reads use the same filter.

Finnhub supplies ticker news, general market news, earnings events, and market capitalization.
Profiles use a seven-day SQLite cache. FRED supplies macro series, BLS supplies release events,
Federal Reserve Monetary Policy RSS supplies official policy news, and CNBC is a fallback source.
All text sources are deduplicated and ranked by direct relationship, freshness, and source quality.
Finnhub company news must also match the configured ticker, company name, or explicit alias in the
title/summary. A provider endpoint or summary match alone does not establish the event subject.
Only a confirmed headline subject may support a directional ticker claim; ambiguous or competitor
news remains observation-only. Similar titles are clustered, each ticker retains only the
highest-quality items, and an uncertain event direction remains neutral.
The BLS calendar uses the official downloadable ICS endpoint and reuses the configured contact
`SEC_USER_AGENT`; generic anonymous User-Agents may be rejected by BLS.

SEC submissions and companyfacts are independent requests. ETF routing skips companyfacts;
eligible equities/ADRs use US-GAAP or IFRS period-aligned snapshots. Companyfacts snapshots use
a seven-day cache only while the cached snapshot still passes period, provenance, and freshness
validation; submissions remain daily. A filing metadata event is neutral until
supported by extracted facts or another directional source. The latest 10-Q, 10-K, or 20-F
period-of-report anchors tag selection. Duration facts must match that fiscal period and unit;
instant facts must match the same period end. Stale snapshots remain diagnostic records but do not
increase coverage. EdgarTools is an optional manual validation oracle and is not installed by the
scheduled workflow.

Every live provider returns a standard typed envelope containing status, as-of/fetch times,
request usage, coverage, freshness, fallback metadata, warnings, and typed records. SQLite retains
raw/normalized point-in-time observations, while reports expose compact health metadata and field
provenance.

## Weekly flow

The weekly pipeline reads source items already accumulated in SQLite for the report date and
preceding six calendar days. It compares each ticker stance with the latest earlier weekly report
stored in SQLite, then renders JSON and HTML.

The one external call it can make is `--refresh-stale-fundamentals`: a SEC-only retry, restricted
to watchlist symbols whose stored fundamental snapshot fails validation, sharing the daily run's
`MAX_SEC_REQUESTS_PER_RUN` budget. This exists because the weekly readiness gate requires 80% valid
fundamental coverage while the weekly run consumed only what daily runs had already written — a
symbol whose SEC refresh failed blocked the weekly email indefinitely and no later weekly run could
repair it. Failures degrade to report warnings; the readiness gate still decides whether the result
is sendable.
Daily Strategic context may reuse a stored weekly payload only after that payload passes the same
email-readiness contract. A failed, incomplete, or stale weekly artifact is omitted rather than
being presented as an accepted Strategic signal.

## Delivery flow

Email delivery validates the generated report before opening an SMTP connection. A report must
contain complete and fresh watchlist/core-market data, no fixtures, aligned fundamentals, and only
valid source citations. Valid live synthesis from Gemini or Groq is included when available. A
controlled provider-only fallback may pass only for scheduled/manual evidence-first delivery;
LLM-specific citation checks are skipped because no AI claims are rendered. Push delivery sets
`require_live_synthesis` and an expected model. Readiness also recomputes the completed-session
cutoff from `generated_at` and rejects later market dates. Gmail SMTP sends one self-contained
Traditional Chinese HTML body with no attachments.

The email is ordered for scanning, not for completeness-first reading: a one-line color-coded
status chip (`_header_chip_section`) comes first (normal / calibration failed-watch-only / data
quality warning), then a short bulleted data-scope note (`_data_scope_note`: generation time,
market/macro as-of dates, one disclaimer line -- kept to a handful of short `<li>` items rather
than one long sentence), then a "today's changes" section (`reports/diffing.py::diff_payloads`)
that diffs the current payload against the prior same-type report loaded from SQLite
(`db.py::load_latest_report_payload`) -- stance flips, |Δscore| ≥ 15, a per-ticker qualitative
`status` flip between `supported` and `insufficient_evidence`, and earnings entering the 3-day
lookout window that weren't in the previous report's `upcoming_events` at all. On a quiet day this
collapses to a single "今日無重大變化" line, which is deliberate: most days should not force the
reader through a full re-statement of the watchlist to confirm nothing changed.

`_market_section` renders only the deterministic regime badge, signal-agreement summary, and the
`market-strip` numeric table (benchmarks + macro series); it never renders the AI-generated
`market_view.macro_view`/`technical_view`/`risk_chair_view` prose, so the model is not asked to
narrate what the numbers already say twice. The watchlist summary table (`_watchlist_section`)
sorts rows by `_observation_rank` (score magnitude weighted by confidence, plus 20-day return
magnitude, plus a bonus when tactical and strategic stances diverge) so the rows most worth a
second look surface first, and shows one diverging (center-anchored) score bar per row instead of
a separate score badge and quality badge: positive scores grow the colored segment right of
center, negative scores grow it left of center, and confidence/quality is baked directly into the
bar's color saturation via `_DIRECTION_QUALITY_COLORS` rather than a second column -- the bar shape
alone carries direction (nested-table background-width, no CSS gradients, so it survives Gmail's
HTML sanitization) and its color saturation alone carries confidence. `rule_*`-prefixed signal
labels are shown without the "規則" prefix in the table (the header status chip already flags an
unvalidated calibration once, so repeating it on every row added no information).

Each row links (`#ticker-{symbol}`) to that ticker's anchored card in the qualitative appendix
below (`_focus_section`). Every ticker in the watchlist gets a card, not just the ones with
AI-supported qualitative content: the deterministic score-driver breakdown and trigger/invalidation
conditions always render, and when a ticker's `per_ticker` status is not `supported` (or the whole
synthesis fell back), the card's AI portion collapses to a single muted placeholder line instead of
omitting the card. Supported items render as color-coded blocks -- 觀點/多方論點/空方論點/風險提示/催化劑
each in their own visually distinct block -- rather than one flat bullet list, so a reader can tell
at a glance which block is the bull case versus the risk flags. `build_investment_prompt` now
explicitly asks the model to give two distinct-angle `bull_points`/`bear_points` (e.g. one
technical, one fundamental or news-driven) when evidence supports it, rather than defaulting to
one, so these cards have more to show; the model still falls back to fewer items when the evidence
doesn't support a second distinct angle. The score-guide formula (`_score_guide_text`) is no longer
its own panel -- it's a single muted reference line inside the footer risk/data-quality panel, since
it is background reference material, not a primary reading section. `scripts/send_report_email.py`
loads the previous payload itself (best-effort; a missing/uninitialized DB or unparseable
`report_date` renders as a first-report state rather than failing the send) and is the only caller
that needs `--db-path`.

Daily reports may retain missing, stale, or invalid fundamental metadata as diagnostics only when
the report builder has quarantined its metrics and excluded its source from ticker evidence. Email
readiness recomputes the status and rejects mismatches or leaked metrics. Weekly reports additionally
require at least 80% valid fundamental coverage across applicable equity and ADR rows; a failure
carries per-symbol detail (status, period end, issues) into the data-quality alert email so the
blocked send is diagnosable without inspecting SQLite by hand.

The delivery path does not accept holdings, quantities, cost basis, market value, or P&L. A
critical readiness failure sends a sanitized data-quality email without stances or investment
conclusions, then exits nonzero.

GitHub Actions runs offline lint, tests, and sample-report generation for every pull request and
push to `main`. A relevant push to `main` also runs the live daily pipeline and email-readiness
gate automatically, then sends the resulting review email without publishing test SQLite state.
During staged content review, push runs use Groq `openai/gpt-oss-20b`, permit at most two requests
only for a model-contract retry, and send a full report only when live synthesis passes. Scheduled
and manually dispatched runs retain one `openai/gpt-oss-120b` request, restore the newest non-push
state artifact, generate a report, upload state/report artifacts, and then attempt delivery. Generated databases
and reports never enter Git history.

## Retrieval strategy

V0 uses SQLite + FTS5. Embeddings and vector databases are deferred until local retrieval is
insufficient and a free or local embedding path is selected.

## Evidence selection

Daily reports score evidence before rendering ticker rows. Ticker-specific sources are labeled
`direct` and ranked ahead of broad-market context. Market-wide sources from symbols such as
`SPY`, `QQQ`, or `TLT` may be attached as `market_context`, but they do not count as direct
ticker evidence. Report JSON preserves `evidence_sources` with relationship, provider, source
type, total score, relationship score, relevance score, freshness score, and quality score for
each selected source.

Evidence selection deduplicates repeated sources before rendering. The source key preference is
URL, then provider/external id, then source id. Direct evidence and market context can use
separate minimum score thresholds so weak or stale context does not crowd out ticker-specific
evidence.

## Factor library

`analytics/factors.py` is the single source of truth for scoring: both the live report
(`reports/evidence_first.py`) and the walk-forward calibration backtest (`analytics/calibration.py`)
call the same `compute_raw_factor_series` / `standardize_snapshot` / `composite_score` functions on
the same bars, so the backtest can never silently diverge from what a live report would have scored.
Price/volume factors are standardized with a time-series robust median/MAD z-score against each
symbol's own trailing 252-session history (clipped to `[-3, +3]`), not a cross-sectional z -- the
16-symbol watchlist is too small a cross-section for that to be meaningful. Short-history symbols
shrink their MAD denominator toward a peer-pooled MAD. Fundamental factors use a fixed scale
instead, since quarterly cadence doesn't give a rolling 252-session window enough independent
observations. Two weight profiles (`analytics/scoring.py::TACTICAL_WEIGHTS`/`STRATEGIC_WEIGHTS`)
apply the same factor snapshot differently for daily vs. weekly reports; see "How Quant Scores
Work" in the README for the full factor and weight tables. Coverage counts only the factors with
non-zero weight in the active profile, so a factor nothing currently supplies data for (peer
momentum ranks, earnings-surprise history) cannot drag a symbol below the `0.75` coverage bar --
see the module's docstring for exactly which factors are currently wired versus pinned at zero
weight.

## Quant calibration

`deterministic-quant-v1` remains the live report calibration model and is an explainable heuristic
until it demonstrates stable out-of-sample behavior. The opt-in v1 calibration path reconstructs
historical factor snapshots via the shared factor library, uses expanding walk-forward folds, and
evaluates 5D/20D forward returns, Spearman rank IC, ICIR, stance hit rates, and score buckets.
Training and evaluation ranges never overlap. The generated manifest records formula version, scope,
date range, samples, and results. A failed calibration keeps factor diagnostics visible but forces
deterministic report stances to `watch`; email display uses `strong`/`weak`/`neutral` labels instead
of formal Buy/Sell. Unvalidated or insufficient calibration displays rule-based labels only.
Scheduled reports restore the latest `quant-calibration-latest` artifact when present; manifests
with the wrong model version raise, and manifests whose history has gone stale (past `max_age_days`)
fail closed to `stale` -- treated identically to `failed`, never falling back to `unvalidated`. The
process does not optimize thresholds on the evaluation period.

`deterministic-quant-v2` is a manual shadow calibration path evaluated over the same factor library
(`analytics.factors.FACTOR_NAMES`), fitting IC-weighted feature weights on each training window
before scoring the next test fold, capping any single factor at 35%, and recording thresholds as
training-derived; the last fold's weights are frozen into the manifest's `weights` field as what
production would use if promoted. V2 signals use close-T data, entry references are the next
session open, outcomes are 5D/20D closes, and metrics include absolute and SPY-excess returns with
0/10/25 bps cost sensitivity. Strict gates require enough out-of-sample folds, extreme-bucket
samples, positive 20D rank IC lower bound, positive 20D strong-minus-weak net excess-return lower
bound at 25 bps, positive spread in at least 60% of folds, non-negative 5D evidence, leave-one-
symbol-out robustness, and confidence-quintile hit-rate monotonicity (using signal strength as a
practical stand-in for confidence, since true confidence depends on calibration-derived reliability
and would be circular to compute during calibration itself). The v2 manifest is always
`shadow_mode: true` and `live_signal_enabled: false`; report generation does not consume it for
live stances. Promoting v2 requires regenerating a manifest against backfilled
`calibration_universe.yml` history, confirming gates pass, and updating
`load_calibration_status`'s default expected model version together with the pipeline call sites.
