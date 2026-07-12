# Schemas

This document is the source of truth for V0 data contracts.

## Source item

- `id`: stable source id
- `source_type`: `news`, `filing`, `fundamentals`, `market`, `research`, or `fixture`
- `provider`: provider or fixture name
- `external_id`: provider-specific id
- `url`: optional source URL
- `title`: human-readable title
- `published_at`: ISO timestamp or date string
- `fetched_at`: ISO timestamp or date string
- `summary`: normalized source summary
- `symbols`: list of related US ticker symbols

Twelve Data bars are stored in `market_bar` with `provider = twelve-data`. Yahoo bars use
`provider = yahoo` only when the primary source misses a symbol.

Yahoo chart fallback rows are normalized as `source_type = market`, `provider = yahoo`, and
`external_id = <ticker>`.

RSS XML items are normalized as `source_type = news`, `provider = rss:<feed_name>`, and
`external_id = <guid or title slug>`. RSS items with no configured ticker match are dropped.
Ticker aliases used for RSS matching are configured in `config/symbols.yml`.

SEC submissions are normalized as `source_type = filing`, `provider = sec`, and
`external_id = <accession number>`. SEC companyfacts are normalized as
`source_type = fundamentals`, `provider = sec`, and `external_id = companyfacts:<cik>:<date>`.
Each normalized fundamental field retains its tag, taxonomy, form, fiscal period, unit, period
end, filed date, source id, and fetch timestamp. A duration fact must match the anchored filing
period; an instant fact must match the same period end.

## Configuration contracts

`config/symbols.yml`:

- `symbols.<ticker>.company_name`
- `symbols.<ticker>.aliases`: list of strings used for source tagging
- `symbols.<ticker>.cik`: optional 10-digit SEC CIK used for SEC evidence
- `symbols.<ticker>.asset_type`: `equity`, `etf`, or `adr`
- `symbols.<ticker>.sec_companyfacts`: whether companyfacts is applicable
- `symbols.<ticker>.sec_forms`: supported SEC forms
- `symbols.<ticker>.sector`: configured sector classification

`config/rss_feeds.yml`:

- `feeds`: list of RSS feed entries. Empty by default.
- Each feed may include `name`, `url`, `enabled`, and `category`.

The daily pipeline fetches these URLs only with `--use-live-data` or
`--use-config-rss-feeds`.

`config/market_universe.yml` defines core cross-asset symbols, sector ETFs, and FRED series.

## Market and provider state

`market_bar` stores symbol/date OHLCV, provider, and fetch timestamp. `fundamental_snapshot`
stores one period-aligned US-GAAP/IFRS metric set with period type, taxonomy, source id,
field-level provenance, and a stale flag. Quarterly/TTM snapshots older than 180 days and annual
or ADR snapshots older than 550 days are stale and do not increase research coverage.

`provider_run` stores provider status, requests, expected/succeeded coverage, fallback count,
freshness, and sanitized warning. Live collectors also return a typed provider envelope with:

- `provider`, `status`, `as_of`, and `fetched_at`
- `requests_used`, `expected_count`, `succeeded_count`, and `fallback_count`
- `coverage`, `freshness`, `latest_data_at`, and sanitized `warnings`
- typed `records`; report diagnostics persist only `record_count`, not duplicated raw records

FRED source ids include the observation date and report-as-of date. New observations are appended
as point-in-time records rather than silently changing the source id used by an older report.

## Memory chunk

- `source_item_id`: source item id
- `chunk_index`: zero-based index
- `chunk_text`: chunk text used for FTS5 retrieval

## Report payload

- `report_type`: `daily`, `weekly`, or `sample`
- `report_date`: ISO date string
- `generated_at`: ISO datetime string
- `provider`: LLM/provider metadata object
- `synthesis`: optional local or LLM-generated synthesis object
- `investment_synthesis`: strict-schema cited Groq second opinion
- `market_overview`: regime, component signals, cross-asset benchmarks, sectors, macro values,
  `session_basis = completed_us_session`, and the ISO `completed_bar_cutoff`
- `source_catalog`: redacted evidence sources addressable by source id
- `data_health`: per-provider coverage/freshness diagnostics
- `quant_calibration_status`: `unvalidated`, `validated`, `failed`, or `insufficient`
- `calibration`: deterministic quant model metadata, including `model_version`, `status`, and
  `evaluation_scope`
- `upcoming_events`: deterministic events dated from `report_date` through the next seven calendar
  days; this list is derived from source metadata and is not controlled by the LLM `catalysts`
  field. `event_scope = macro_market` marks broad releases such as BLS PPI, not direct ticker
  signals.
- `warnings`: list of missing-data or guardrail warnings
- `tickers`: watchlist rows

Each `source_catalog` entry may additionally include `subject_symbol`, `subject_status`,
`event_date`, `future_event`, `observation_only`, and `eligible_claim_types`. These fields are
derived from existing source metadata for the LLM readiness gate; they do not create a second
persisted fact store.

Evidence-first `investment_synthesis` contains `market_view`, `market_drivers`, `watchlist_view`,
`focus_tickers`, `catalysts`, and `risk_summary`. Each focus ticker contains up to three analyst
views plus compact Bull, Bear, and Risk Chair conclusions. Supported role views cite prompt-local
evidence refs; Python derives their source ids from the evidence index before validation and
persistence. Python also derives deterministic role facts, the Risk Chair stance, and Quant/AI
alignment instead of asking the model to repeat those values. The strict provider schema requires
`risk_note` on every role view; it contains a non-numeric caveat or an empty string when no caveat
applies. `deterministic_facts` is Python-owned and is not part of the model schema. An
`insufficient_evidence` view cites no evidence and may use an empty view string.
The email summary renders these abstentions explicitly so the committee role coverage is visible
instead of implying that missing roles were never evaluated. Focus cards with no same-symbol role
support are omitted, while one-role cards are forced to `watch` and marked as weak AI evidence.
Macro-only Risk Chair evidence is not ticker-specific role support.

`synthesis` includes:

- `executive_summary`
- `key_points`
- `risk_notes`
- `coverage`: deterministic coverage metadata when fallback synthesis is used
- `provider`: provider name, model, live API status, and fallback reason

For a controlled evidence-first LLM degradation, both `synthesis` and `investment_synthesis`
contain only the same provider object with `name = local`,
`model = no-investment-synthesis`, `live_api_enabled = false`, and a non-empty diagnostic
`fallback_reason`. No committee claims from a failed response are retained or rendered.

Weekly payloads also include:

- `window_start`
- `window_end`
- `previous_stance`: prior weekly stance or null
- `stance_change`: `new`, `unchanged`, `upgraded`, `downgraded`, or `changed`

Weekly evidence-first email readiness requires at least 80% of applicable equity/ADR rows to have
`fundamental_status = valid`; ETF rows with `not_applicable` fundamentals are excluded from that
coverage gate.

Each ticker row must include:

- `symbol`
- `company_name`
- `asset_type`: `equity`, `adr`, or `etf`; ETF rows use `fundamental_status = not_applicable`
- `stance`: `buy`, `hold`, `sell`, or `watch`
- `horizon`: `swing` or `long-term`
- `confidence`: internal number between 0 and 0.95, rendered as signal quality rather than a
  probability of profit
- `rationale`
- `evidence`: list of short evidence strings
- `evidence_sources`: list of source metadata objects
- `risks`: list of risk strings
- `source_ids`: list of source ids used for the row
- `score`, `quant_stance`, `tactical_stance`, and optional strategic fields
- `signal_label`: display label for the deterministic score. When calibration is `validated`, it
  mirrors `buy`/`sell`/`watch`; when `unvalidated` or `insufficient`, it uses
  `rule_buy`/`rule_sell`/`rule_watch`; when calibration `failed`, it uses
  `strong`/`weak`/`neutral` while formal `stance` remains `watch`.
- `quality_components`: report-rendering diagnostics for overall and market coverage,
  `confirmed_event_coverage`, `fundamental_status`, fundamental validity, freshness, and
  `signal_agreement`. Confirmed event coverage is 1 only for same-symbol, non-observation evidence
  with a confirmed subject and a non-zero `event_direction`; ordinary news does not increase
  coverage or the event score.
- `market_metrics`: deterministic returns, trend, ATR, volatility, volume, range, relative strength
- `fundamentals`: aligned growth, margin, balance-sheet, cash-flow, and valuation metrics
- `fundamental_period_end`, `fundamental_period_type`, `fundamental_taxonomy`, and
  `fundamental_source_item_id`
- `fundamental_status`: `valid`, `missing`, `stale`, `invalid`, or `not_applicable`
- `fundamental_is_stale`, `fundamental_issues`, and field-level fundamental provenance. Report
  generation and email readiness recompute freshness from `report_date - fundamental_period_end`
  instead of trusting the persisted stale flag alone. Missing, stale, and invalid snapshots may
  remain as diagnostics only when `fundamentals` is empty and the corresponding source is excluded
  from ticker evidence; readiness rejects status mismatches or unquarantined metrics.
- `trigger_condition` and `invalidation_condition`

Daily email rendering separates report generation time from market and macro data as-of dates.
Every macro value displays its own observation date. Weekly context copied into a daily row
includes `latest_weekly_stance`, `latest_weekly_signal_label`,
`latest_weekly_calibration_status`, and `latest_weekly_report_date`, but only when the entire stored
weekly payload passes email readiness. Otherwise all four fields remain null and the omission is
recorded as a report warning.
Ticker trigger and invalidation fields are rendered only as research observation conditions and
must not be described as order placement, position sizing, or allocation instructions. Daily-bar
emails must disclose that they do not include premarket or intraday live quotes unless a future
intraday provider explicitly supplies that data.

Observation-condition direction follows the deterministic tactical stance:

- `buy`: observe an upside 20-day breakout; invalidate on a 50-day average or 20-day low break.
- `sell`: observe a 20-day low or 50-day average break; invalidate on reclaiming the 20-day high or
  50-day average.
- `watch`: wait for either boundary to break and then reassess.

SPY does not score or render a self-relative-strength factor. Its remaining tactical weights are
renormalized before applying the standard stance thresholds. Report tables translate internal
factor keys such as `relative_strength` into user-facing Traditional Chinese labels.

Each `evidence_sources` entry includes:

- `source_id`
- `relationship`: `direct` or `market_context`
- `score`: deterministic relevance score
- `relationship_score`: score contribution from direct vs market-context relationship
- `relevance_score`: score contribution from ticker/source text relevance
- `freshness_score`: score contribution from source publication date
- `quality_score`: score contribution from provider and source-type reliability
- `provider`
- `source_type`

Direct evidence is ticker-specific. Market context comes from broad market symbols such as
`SPY`, `QQQ`, or `TLT` and must be labeled as context, not treated as ticker-specific proof.
Only market, macro, news, research, and fixture source types can be broad market context. SEC
filings and fundamentals cannot cross ticker boundaries.
Evidence selection deduplicates sources by URL first, then provider/external id, then source id.
When duplicates exist, the highest-scoring and freshest source is retained.

## Deferred schemas

- Embeddings
- YouTube transcripts
- Broker accounts

## Quant calibration manifest

The opt-in v1 calibration manifest records the formula version, data scope, date range, sample
count, walk-forward folds, 5D/20D forward returns, rank IC, ICIR, buy/sell hit rates, and
score-bucket statistics. `price-regime-only` explicitly means that historical news and filing
features were not included. A manifest must match the active deterministic model version and its
`history_end` must be within 90 days of the report date; otherwise reports treat calibration as
`unvalidated`. A manifest never authorizes trade execution or portfolio simulation.

`deterministic-quant-v2` manifests are shadow-only calibration research artifacts. Required fields
include:

- `model_version`: `deterministic-quant-v2`
- `evaluation_scope`: `price-volume-only-shadow`
- `shadow_mode`: `true`
- `live_signal_enabled`: `false`
- `timing`: signal `close_t`, entry `next_session_open`, 5D/20D close outcomes, and both absolute
  and SPY-excess return types
- `factors`: price/volume factor names used by the fold scorer
- `folds[].feature_weights`, `folds[].weight_fit_window`, `folds[].thresholds`, and
  `folds[].thresholds_from`
- `metrics`: rank IC, score buckets, positive spread share, and 0/10/25 bps cost sensitivity
- `gates.failure_reasons`: strict validation failures that keep the model out of live reports

Scheduled report commands continue to expect `deterministic-quant-v1`; v2 manifests should be
written to a separate ignored artifact path and must not be passed as the live
`--calibration-manifest`.
