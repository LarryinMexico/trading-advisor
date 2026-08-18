# Prompt Contracts

V0 prompt contracts are represented as JSON-shaped report payloads and local guardrail tests.

## Required report constraints

- Every ticker row must include stance, horizon, signal quality, rationale, evidence, evidence
  sources, risks, and source ids. The serialized internal field remains `confidence` for backward
  compatibility.
- Stance must be one of `buy`, `hold`, `sell`, or `watch`.
- Horizon must be `swing` or `long-term`.
- Signal quality must be between 0 and 0.95 and represents coverage, freshness, and non-zero
  signal agreement. It is not a probability of profit, historical hit rate, or expected return.
- Evidence-first payloads declare `session_basis = completed_us_session` and a
  `completed_bar_cutoff` derived from timezone-aware `generated_at`; market metrics cannot use a
  later daily bar.
- Calibration status controls how deterministic scores are displayed. `validated` may display
  formal Buy/Sell/Watch; `unvalidated` and `insufficient` display rule-based labels; `failed`
  displays only bias labels (`strong`, `weak`, `neutral`) while formal stances remain `watch`.
- Rationale must cite evidence rather than inventing unsupported claims.
- Market-wide evidence must be labeled as market context and must not be described as direct
  ticker evidence.
- Evidence source score breakdown fields are diagnostic metadata; report prose must not treat
  them as prediction confidence or trading signals.
- Report prose must separate report generation time from market-data and macro-data as-of dates.
  Daily emails based on daily bars must identify close-based observations and must not imply
  premarket or real-time coverage.
- Repeated sources must not be presented as independent evidence. If duplicated data is present,
  only the best retained source should influence the ticker row.
- RSS-derived news evidence must keep link/title/publication metadata and must not infer ticker
  relevance unless the symbol or a known alias appears in the item text.
- Ticker aliases are configuration, not model inference. Update `config/symbols.yml` when RSS
  tagging misses a known company or product name.
- Weekly synthesis may discuss `previous_stance` and `stance_change`, but it must not modify the
  deterministic comparison fields.
- The email's `upcoming_events` section is deterministic. LLM `catalysts` may provide commentary
  only when no deterministic event list is present and must not remove or replace source-derived
  dated events.

## Prohibited output

Report text and LLM outputs consumed by code must not include:

- broker integration instructions
- order placement instructions
- position sizing
- portfolio allocation
- autonomous rebalancing
- OpenAI API key requirements

## Model policy

Sample and fixture reports must run without LLM API keys. Live provider calls are disabled by
default. No OpenAI API is used. Scheduled/manual evidence-first reports default to Gemini
(`config/providers.yml: default_llm_provider: gemini`, currently `gemini-3.5-flash`) so the full
watchlist gets qualitative coverage instead of Groq's single-ticker free-tier squeeze. If a Gemini
request attempt fails outright (provider error, e.g. a 404 for a retired model name, or every batch
exhausting its retry budget) and Groq is configured and enabled, `add_investment_synthesis_to_payload`
automatically retries the whole request against Groq `openai/gpt-oss-120b`, which reverts to the
original tight single-ticker prompt (see "Provider-scaled evidence budget" below) rather than
silently degrading to no synthesis at all. This only covers Gemini failing at request time --
if Gemini itself is disabled in config (`live_api_enabled: false` or its own `max_requests_per_run:
0`), the run never attempts it and does not fall back to Groq on its own; pass `--llm-provider groq`
explicitly for that case.
Push review uses Groq `openai/gpt-oss-20b`, retries one response-contract `ValueError`, and
requires non-fallback output from that exact model before sending a content-review email.

## Legacy synthesis contract

When optional LLM synthesis is enabled, the model must return only this JSON object:

```json
{
  "executive_summary": "string",
  "key_points": ["string"],
  "risk_notes": ["string"]
}
```

The synthesis layer may summarize the deterministic report, but it must not overwrite ticker
stances, confidence, evidence sources, or source ids. If the provider is disabled, missing a
model/key, unavailable, or returns invalid JSON, the pipeline must attach a local deterministic
fallback synthesis and still generate the report.

All synthesis text must pass the same project guardrails as report rows:

- no broker integration instructions
- no order placement instructions
- no position sizing
- no portfolio allocation
- no autonomous rebalancing
- no OpenAI API key requirements

## Evidence-first synthesis contract

Live daily/weekly reports use a strict-shape JSON Schema (Gemini's `responseSchema`, converted from
the same canonical schema Groq's `json_schema` mode uses via `gemini_response_schema()`, which
resolves `$ref`/`$defs` and drops keywords Gemini's OpenAPI-3.0 subset does not support). The
response contains exactly:

- `market_view`: regime plus separate Macro, Quant/Technical, and Risk Chair views
- `market_drivers`: at most two cited claims with `confirmed`, `likely`, or `unknown`
- `watchlist_view`: overall risk view for the configured research watchlist
- `per_ticker`: one qualitative write-up per ticker in scope for the request. Each item has
  `symbol`, `status` (`supported` or `insufficient_evidence`), `qualitative_view` (`constructive`,
  `neutral`, or `cautious` — deliberately not `buy`/`sell`, since quantitative stance stays
  Python-owned), `thesis` (≤30 sentence, ≤120 Traditional Chinese characters), `bull_points`
  and `bear_points` (≤2 short strings each), `catalysts` (≤2 `{date, title}` objects, no
  independent evidence — they ride on the item's own citations), `risk_flags` (≤2 short
  strings), and `evidence_refs` (Python derives `source_ids` from these, never the reverse)
- Every free-text field must be Traditional Chinese, `catalysts[].title` included, even when the
  underlying source headline is English. This is stated explicitly in the prompt rather than left
  to the general Chinese-output instruction because it is not a cosmetic requirement: a
  non-Chinese `title` fails `_validate_per_ticker_catalysts` and discards the **entire**
  `per_ticker` item, thesis and points included (unlike top-level `catalysts`, where
  `_drop_invalid_catalysts` drops only the offending entry). Observed live on 2026-08-11 with
  `openai/gpt-oss-120b`, which copied `CRWV earnings scheduled` verbatim and lost an otherwise
  valid write-up.
- `catalysts`: at most two dated cited events (top-level, market-wide)
- `risk_summary`: at most two cited risks

There is no `focus_tickers`/`analyst_views`/`bull_case`/`bear_case`/`risk_chair` structure and no
`ai_stance`/`quant_alignment` fields. The old three-role "investment committee" per ticker (with its
own second-opinion stance compared against the quant stance) has been retired: schema field names
alone now guarantee the model can never emit a directional trading call, since `qualitative_view`'s
enum has no buy/sell option and there is nowhere in the schema to put one.

`market_view.macro_view`/`technical_view`/`risk_chair_view` are validated (evidence-eligibility,
length, causality) but never rendered in the email -- `render_email_summary.py::_market_section`
shows only the deterministic regime badge and the numeric `market-strip` table, since the AI prose
was found to be a near-duplicate narration of those same numbers. The prompt still asks for these
three fields because the evidence-eligibility contract validates them regardless of what the email
renders, and dropping them from the schema would be a bigger contract change than this round's
scope.

The prompt asks the model to prefer two `bull_points` and two `bear_points` (each from a distinct
angle -- e.g. one technical, one fundamental or news-driven -- never two rewordings of the same
fact) rather than defaulting to one when evidence supports it, so the email's per-ticker cards have
more to show; the same distinct-angle instruction applies to `risk_flags`. The model still falls
back to fewer items when the evidence genuinely doesn't support a second distinct point, and the
existing ≤2-items/≤80-chars cap is unchanged.

### Provider-scaled evidence budget

`_select_prompt_sources`/`_compact_source` scale by how many tickers are in a single request's
scope (`ticker_symbols`) and by provider:

- Gemini requests are split into one or more batches by `llm/budget.py::plan_batches`, which
  estimates prompt tokens (CJK chars ≈ 1 token, ASCII ≈ 4 chars/token) against
  `config/providers.yml`'s `tokens_per_minute_budget` and `requests_per_minute`, inserting
  `sleep_between_batches` delays between requests. Every batch gets a proportionally larger source
  budget (`max(6, 6 * len(ticker_symbols))`) and full-length source text (2,000 characters) instead
  of Groq's 50-character squeeze, since Gemini's free tier has real context headroom. Only the
  first batch's `market_view`/`market_drivers`/`watchlist_view`/`catalysts`/`risk_summary` are kept;
  later batches contribute `per_ticker` entries only, which are merged by symbol. Batch size is
  capped at `GEMINI_BATCH_SIZE_TARGET` (2, the only value confirmed live to work -- maxItems=3
  still 400'd in a 2026-07-26 production run) rather than `plan_batches`' own default of 8:
  Gemini's structured-output schema validator was found to reject a `per_ticker` array sized for
  a bigger batch with a bare 400 `INVALID_ARGUMENT` -- independent of prompt token count, so
  `plan_batches`' token accounting alone can't catch it.
  `build_investment_schema` always scopes the request schema's `per_ticker.maxItems` to the
  batch's own symbol count for this reason (never the full `PER_TICKER_MAX_ITEMS` ceiling, which
  only bounds the *response* validators).
- The Groq fallback path (used when Gemini's provider definition has no `tokens_per_minute_budget`
  configured, or after Gemini's retry budget is exhausted) keeps the original tight single-request
  behavior: only the single top-ranked ticker with at least two same-symbol evidence categories
  (`GROQ_FOCUS_TICKER_LIMIT = 1`) gets real evidence; the rest of the watchlist is backfilled as
  `insufficient_evidence` placeholders by the repair layer described below, so the report still
  names every ticker even in degraded mode.

### Full-watchlist coverage guarantee

Whatever the model returns (or fails to return) for a given request, `_repair_per_ticker_items`
guarantees the final `per_ticker` array has exactly one entry per symbol in scope: entries for
symbols the model omitted, or symbols whose entry failed repair, are synthesized as
`insufficient_evidence` placeholders with empty `bull_points`/`bear_points`/`catalysts`/
`risk_flags`/`evidence_refs`. A ticker is never silently dropped from the qualitative section the
way the old `focus_tickers` design would drop a ticker with zero same-symbol role support.

The final normalized `market_view.regime` is Python-owned because it duplicates the deterministic
market-regime calculation. The live-provider transport schema omits this one field so a weaker
model cannot fail server-side validation by leaving a redundant enum blank; Python restores
`neutral` before final contract validation.

Supported judgments require prompt-local evidence refs. Python derives their source ids from the
evidence index, rejects any supplied mismatch, and then validates the ids against the deterministic
`source_catalog`. Missing, invented, cross-symbol, stale, or ineligible references reject the
report. A `per_ticker` item with `status = insufficient_evidence` is an explicit abstention and
therefore must have empty `evidence_refs`/`source_ids`, `qualitative_view = neutral`, and empty
`bull_points`/`bear_points`. All narrative fields contain Traditional Chinese, while tickers, source
names, and finance abbreviations may remain English.
Supported `thesis`/`bull_points`/`bear_points` text must not restate numeric direction, spreads, or
above/below comparisons; the model cites `evidence_refs` and Python renders `deterministic_facts`
(e.g. 20-day return or relative-return spread) instead. `deterministic_facts` is Python-owned and
must not be emitted by the model. Evidence that is only `observation_only` (an unconfirmed or
forward-looking source) cannot be the sole support for a `per_ticker` item's `qualitative_view`, the
same rule that applies to `market_view`.

Eligibility is enforced after generation:

- `market`, `macro`, and `policy` claims require market/macro/policy/news/event sources; company
  filings are not broad policy context.
- Per-ticker (`claim_type = "mixed"`) claims accept same-symbol market, fundamentals, news, event,
  filing, or research sources — the flat schema no longer separates technical/fundamental/news-event
  roles, so eligibility is enforced by requiring every cited source to name the ticker's own symbol,
  not by a role tag.
- `news_event` evidence requires a confirmed same-symbol event subject. Endpoint tagging,
  summary-only mentions, ambiguous subjects, and competitor events remain observation-only and
  cannot be a per-ticker item's only citation.
- Broad `risk` claims cannot use a company filing or fundamental. Same-symbol company evidence is
  available only inside a typed ticker claim.
- A source id that exists but does not semantically support the claim is invalid.

`market_view.technical_view` requires a technical-eligible ref, and every ticker named in the prose
requires a cited technical ref for that ticker. Macro refs cannot support return, trend, momentum,
or relative-strength statements. Invalid live text is replaced with an explicit technical-evidence
abstention before rendering.

The live-provider transport schema relaxes enums, string lengths, and `bull_points`/`bear_points`/
`risk_flags` array caps (widened from 2 to 4 items) so a weaker model cannot fail server-side schema
validation on cosmetic overflow. Python then repairs each `per_ticker` item back to the canonical
contract: normalizing `qualitative_view`/`status`, trimming oversized lists, and downgrading the
whole item to `insufficient_evidence` if its thesis lacks same-symbol evidence, cites evidence
ineligible for its claimed symbol, or uses unsupported valuation/growth language without a
fundamental comparator. Models never emit raw `source_ids`: every AI section, including
`per_ticker`, `watchlist_view`, and `risk_summary`, cites `evidence_refs`, and Python derives,
deduplicates, and trims the underlying source ids before claim validation. Before any evidence
derivation, Python deduplicates and caps evidence refs at five, then enforces the canonical output
limits of two `bull_points`/`bear_points`/`risk_flags`/`catalysts` per ticker and two drivers,
top-level catalysts, and risks.

Unverified statements are omitted or downgraded to observations. Only a source with
`event_date >= report_date` may be called a catalyst, and deterministic `upcoming_events` remain
the source of truth for the next-seven-day event section. VIX level and direction are separate
evidence refs; VIX directional wording requires `macro:VIXCLS:change`, and yield or curve
directional wording requires the matching change ref. Yield or curve changes cannot imply risk-on
without supporting growth and inflation evidence, and a positive 2Y or 10Y change cannot be
described as improving risk appetite. Relative strength is a 20-day return spread
against the benchmark, not a ratio; SPY should use return or trend wording instead. Valuation,
dividend, and growth adjectives require numeric fundamental evidence and a comparator.

The scheduled live parser treats unsupported market-direction prose as repairable model drift: it
replaces the affected Macro or Risk Chair sentence with a neutral evidence-insufficient statement
before the final validator. It never adds an uncited change ref. The non-repair parser remains
strict and rejects the same unsupported wording for diagnostics and tests.

If every batch of a scheduled/manual request falls back (Gemini and, if attempted, Groq both
fail), the evidence-first report may be emailed without any AI qualitative content only after every
deterministic readiness gate passes. Push review never treats fallback as model acceptance; it
sends a data-quality alert and exits nonzero. The fallback object contains provider metadata only;
no failed or stale AI prose is rendered, and the email must state that its remaining market, quant,
event, and observation content is deterministic.

The compact source packet exposes causal eligibility as `causal=true`. When no visible source has
that flag, the prompt forbids `confirmed`, and the live parser downgrades unsupported
`confirmed` claims before the final validator. The non-repair parser retains the same rule as a
strict validation layer.

The model cannot modify prices, financial values, deterministic quant scores, quant stances,
signal quality, deterministic facts, or evidence attribution. It returns concise conclusions, not
chain-of-thought. Python derives `source_ids` and `deterministic_facts` instead of asking the model
to repeat deterministic values. Schema field and array limits control email length without cutting
sentences. Every `per_ticker` item without same-symbol supported evidence is downgraded to
`insufficient_evidence` rather than removed, so the report keeps naming every watchlist ticker even
under degraded evidence (see "Full-watchlist coverage guarantee" above).

The Groq fallback request uses `reasoning_effort=low`, a 3,000-token completion ceiling, and at most
6 compact sources scoped to its single selected ticker, keeping the complete strict-schema response
below Groq's free-tier TPM guard. Gemini requests scale both figures with batch size (see
"Provider-scaled evidence budget" above). All configured watchlist tickers (`config/watchlist.yml`)
keep a compact quant summary (`s`/`q`/`v`/`c`: symbol, quant stance, score, signal quality) in every
request regardless of which tickers are in that request's `per_ticker` scope. Detailed market and
fundamental values are sent once through the prompt-local evidence index rather than duplicated in
ticker rows.
