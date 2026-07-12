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
default. Scheduled/manual reports use one Groq `openai/gpt-oss-120b` request and no OpenAI API.
Push review uses `openai/gpt-oss-20b`, retries one response-contract `ValueError`, and requires
non-fallback Groq output from that exact model before sending a content-review email.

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

Live daily/weekly reports use a Groq strict-shape JSON Schema. The response contains exactly:

- `market_view`: regime plus separate Macro, Quant/Technical, and Risk Chair views
- `market_drivers`: at most two cited claims with `confirmed`, `likely`, or `unknown`
- `watchlist_view`: overall risk view for the configured research watchlist
- `focus_tickers`: schema maximum of three AI second opinions with Technical, Fundamental,
  News/Event, Bull, Bear, and Risk Chair views; the free-tier prompt currently selects at most one
  ticker with at least two same-symbol support categories
- `catalysts`: at most two dated cited events
- `risk_summary`: at most two cited risks

The final normalized `market_view.regime` is Python-owned because it duplicates the deterministic
market-regime calculation. The live-provider transport schema omits this one field so a weaker
model cannot fail server-side validation by leaving a redundant enum blank; Python restores
`neutral` before final contract validation.

Supported judgments require prompt-local evidence refs. Python derives their source ids from the
evidence index, rejects any supplied mismatch, and then validates the ids against the deterministic
`source_catalog`. Missing, invented, cross-symbol, stale, or role-ineligible references reject the
report. An `insufficient_evidence` role is an explicit abstention and therefore uses an empty
evidence array. All narrative fields contain Traditional Chinese, while tickers, source names, and
finance abbreviations may remain English.
Supported role `view` text must not restate numeric direction, spreads, or above/below comparisons;
the model cites evidence refs and Python renders deterministic facts such as 20-day return or
relative-return spread. The required `risk_note` key may contain non-numeric uncertainty or
caveats; the model emits an empty string when no caveat applies. `deterministic_facts` is
Python-owned and must not be emitted by the model.

Eligibility is enforced after generation:

- `market`, `macro`, and `policy` claims require market/macro/policy/news/event sources; company
  filings are not broad policy context.
- `technical` claims require same-symbol market bars.
- `fundamental` claims require same-symbol, period-valid fundamental sources.
- `news_event` claims require a confirmed same-symbol event subject. Endpoint tagging,
  summary-only mentions, ambiguous subjects, and competitor events remain observation-only.
- Broad `risk` claims cannot use a company filing or fundamental. Same-symbol company evidence is
  available only inside a typed ticker claim.
- A source id that exists but does not semantically support the claim is invalid.

The six-source free-tier packet reserves same-symbol market, period-valid fundamental, and
confirmed news/event slots for the selected focus ticker before adding SPY, VIX, and one
yield/curve source. Prompt evidence includes compact role hints, but Python's evidence index remains
the authority for role eligibility. The selected source ids also bound the compact market packet,
evidence index, and live parser; catalog-only sources are not citeable by the model. Technical can
use only same-symbol technical refs;
Fundamental can use only same-symbol fundamental refs; News/Event can use only confirmed,
non-observation refs whose confirmed subject matches the symbol; Bull and Bear may combine those
same-symbol categories.

`market_view.technical_view` follows the same evidence boundary: it requires a technical-eligible
ref, and every ticker named in the prose requires a cited technical ref for that ticker. Macro refs
cannot support return, trend, momentum, or relative-strength statements. Invalid live text is
replaced with an explicit technical-evidence abstention before rendering.

The live-provider transport schema may accept up to six repairable `analyst_views` so a weaker
model cannot fail at Groq's server-side schema gate merely by repeating committee roles. Python
then normalizes aliases, removes unsupported or duplicate roles, and enforces the canonical maximum
of three (`technical`, `fundamental`, `news_event`) before readiness. Models never emit raw
`source_ids`: every AI section, including watchlist and risk summaries, cites `evidence_refs`, and
Python derives, deduplicates, and trims the underlying source ids before claim validation.
Other repairable transport arrays allow bounded overflow as well. Before any evidence derivation,
Python deduplicates and caps evidence refs at five, then enforces the canonical output limits of
three focus tickers and two drivers, catalysts, and risks.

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

If a scheduled/manual free-tier request falls back, the evidence-first report may be emailed
without the AI committee only after every deterministic readiness gate passes. Push review never
treats fallback as model acceptance; it sends a data-quality alert and exits nonzero. The
fallback object contains provider metadata only; no failed or stale AI prose is rendered, and the
email must state that its remaining market, quant, event, and observation content is deterministic.

The compact source packet exposes this eligibility as `causal=true`. When no visible source has
that flag, the prompt forbids `confirmed`, and the live parser downgrades unsupported
`confirmed` claims before the final validator. The non-repair parser retains the same rule as a
strict validation layer.

The model cannot modify prices, financial values, deterministic quant scores, quant stances,
signal quality, deterministic facts, or evidence attribution. Within one request it returns concise
role conclusions, not chain-of-thought. Python derives role source ids, deterministic role facts,
the Risk Chair stance, and Quant/AI disagreement instead of asking the model to repeat deterministic
values. Schema field and array limits control email length without cutting sentences.
Focus output with no same-symbol supported role is removed. A focus ticker with only one
same-symbol supported role is forced to `watch`; macro-only Risk Chair evidence does not increase
ticker-specific role support.
The Groq GPT-OSS request uses `reasoning_effort=low`, a 3,000-token completion ceiling, and at most
6 compact sources. Focus output is capped by schema at three tickers and currently selects one in
the free-tier prompt; drivers, events, and risks are capped at two each so the complete
strict-schema response remains below the free 8,000 TPM guard. All 20 tickers keep a compact quant
summary. Detailed market and fundamental values are sent once through the prompt-local evidence
index rather than duplicated in ticker rows.
