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
  -> run one compact Groq investment committee with strict-shape JSON Schema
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
usage. Groq, Gemini, and Ollama remain configurable. Scheduled/manual evidence-first reports use
Groq `openai/gpt-oss-120b` with one strict-shape request. Push review uses
`openai/gpt-oss-20b` and may retry one model-contract failure; provider failures are not retried.

OpenAI paid API services are not part of this project.

LLM synthesis is a post-processing layer over the deterministic report. It adds cited market,
watchlist-risk, catalyst, and ticker opinions, but cannot overwrite market data, fundamentals,
quant scores, quant stances, signal quality, source ids, or evidence attribution. A live
scheduled/manual evidence-first report may degrade to a deterministic-only email when the
free-tier LLM call falls back. Push review instead requires live Groq synthesis from the expected
model; fallback or model mismatch sends only a data-quality alert. The controlled fallback must
contain provider diagnostics only; the email omits all AI
opinions and labels the degradation explicitly. Fixture, freshness, coverage, fundamental,
citation, and privacy failures remain blocking.

LLM claim validation checks more than source-id existence. It enforces claim type, source type,
same-symbol eligibility, and valid fundamental period. Market and macro sources may provide broad
context; SEC filings and fundamentals never cross ticker boundaries. Unsupported prose is removed
or treated as an observation.

The committee is role separation inside one model call, not independent agents. Macro,
Quant/Technical, Fundamental, News/Event, Bull, Bear, and Risk Chair may only cite evidence refs
eligible for their role. The Risk Chair produces the final AI second opinion but cannot alter the
deterministic score or stance. The schema caps focus analysis at three tickers; the free-tier
prompt currently selects at most one ticker with at least two same-symbol support categories to
keep the complete response inside Groq's TPM limit. Its six source slots reserve focus market,
period-valid fundamental, and confirmed event evidence before broad SPY, VIX, and yield context.
Those selected ids bound the model-visible market packet, evidence index, and parser. Python
derives source ids, deterministic numeric fact text, and Quant/AI alignment from evidence refs and
immutable quant and AI stances. The model may add non-numeric caveats, but email rendering uses
Python-owned fact wording for return, spread, macro-change, and fundamental values. Zero-support
focus output is removed; one-support output is forced to `watch` and receives a neutral
deterministic Risk Chair conclusion.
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
preceding six calendar days. It does not call external providers. It compares each ticker stance
with the latest earlier weekly report stored in SQLite, then renders JSON and HTML.
Daily Strategic context may reuse a stored weekly payload only after that payload passes the same
email-readiness contract. A failed, incomplete, or stale weekly artifact is omitted rather than
being presented as an accepted Strategic signal.

## Delivery flow

Email delivery validates the generated report before opening an SMTP connection. A report must
contain complete and fresh watchlist/core-market data, no fixtures, aligned fundamentals, and only
valid source citations. Valid live Groq synthesis is included when available. A controlled
provider-only fallback may pass only for scheduled/manual evidence-first delivery; LLM-specific
citation checks are skipped because no AI claims are rendered. Push delivery sets
`require_live_synthesis` and an expected model. Readiness also recomputes the completed-session
cutoff from `generated_at` and rejects later market dates. Gmail SMTP sends one self-contained
Traditional Chinese HTML body with no attachments.

Daily reports may retain missing, stale, or invalid fundamental metadata as diagnostics only when
the report builder has quarantined its metrics and excluded its source from ticker evidence. Email
readiness recomputes the status and rejects mismatches or leaked metrics. Weekly reports additionally
require at least 80% valid fundamental coverage across applicable equity and ADR rows.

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

## Quant calibration

`deterministic-quant-v1` remains the live report calibration model and is an explainable heuristic
until it demonstrates stable out-of-sample behavior. The opt-in v1 calibration path reconstructs
historical price/regime scores, uses expanding walk-forward folds, and evaluates 5D/20D forward
returns, Spearman rank IC, ICIR, stance hit rates, and score buckets. Training and evaluation ranges
never overlap. The generated manifest records formula version, scope, date range, samples, and
results. A failed calibration keeps factor diagnostics visible but forces deterministic report
stances to `watch`; email display uses `strong`/`weak`/`neutral` labels instead of formal Buy/Sell.
Unvalidated or insufficient calibration displays rule-based labels only. Scheduled reports restore
the latest `quant-calibration-latest` artifact when present and ignore manifests with the wrong
model version or stale history. The process does not optimize thresholds on the evaluation period.

`deterministic-quant-v2` is a manual shadow calibration path. It evaluates price/volume factors
only, fits feature weights on each training window before scoring the next test fold, caps any
single factor at 35%, and records thresholds as training-derived. V2 signals use close-T data, entry
references are the next session open, outcomes are 5D/20D closes, and metrics include absolute and
SPY-excess returns with 0/10/25 bps cost sensitivity. Strict gates require enough out-of-sample
folds, extreme-bucket samples, positive 20D rank IC lower bound, positive 20D strong-minus-weak
net excess-return lower bound at 25 bps, positive spread in at least 60% of folds, non-negative 5D
evidence, and leave-one-symbol-out robustness. The v2 manifest is always `shadow_mode: true` and
`live_signal_enabled: false`; report generation does not consume it for live stances.
