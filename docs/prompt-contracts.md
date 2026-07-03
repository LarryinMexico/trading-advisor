# Prompt Contracts

V0 prompt contracts are represented as JSON-shaped report payloads and local guardrail tests.

## Required report constraints

- Every ticker row must include stance, horizon, confidence, rationale, evidence, evidence sources, risks, and source ids.
- Stance must be one of `buy`, `hold`, `sell`, or `watch`.
- Horizon must be `swing` or `long-term`.
- Confidence must be between 0 and 1.
- Rationale must cite evidence rather than inventing unsupported claims.
- Market-wide evidence must be labeled as market context and must not be described as direct
  ticker evidence.
- Evidence source score breakdown fields are diagnostic metadata; report prose must not treat
  them as prediction confidence or trading signals.
- Repeated sources must not be presented as independent evidence. If duplicated data is present,
  only the best retained source should influence the ticker row.
- RSS-derived news evidence must keep link/title/publication metadata and must not infer ticker
  relevance unless the symbol or a known alias appears in the item text.
- Ticker aliases are configuration, not model inference. Update `config/symbols.yml` when RSS
  tagging misses a known company or product name.
- Weekly synthesis may discuss `previous_stance` and `stance_change`, but it must not modify the
  deterministic comparison fields.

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
default. The scheduled report uses one Groq `openai/gpt-oss-120b` request and no OpenAI API.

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

Live daily/weekly reports use Groq strict JSON Schema. The response contains exactly:

- `market_view`: regime, concise Traditional Chinese view, source ids
- `market_drivers`: at most three cited claims with `confirmed`, `likely`, or `unknown`
- `watchlist_view`: overall risk view for the configured research watchlist
- `focus_tickers`: at most five independent AI stances, thesis, catalyst, risk, trigger, invalidation
- `quant_ai_disagreements`: explicit differences from deterministic quant stances
- `catalysts`: dated cited events
- `risk_summary`: at most five cited risks

Every judgment requires source ids present in the deterministic `source_catalog`. `confirmed`
causality additionally requires a source explicitly marked as making that causal link. Missing,
invented, or fixture source ids reject the report. All narrative fields must contain Traditional
Chinese, while tickers, source names, and finance abbreviations may remain English.

The compact source packet exposes this eligibility as `causal=true`. When no visible source has
that flag, the request schema removes `confirmed` from the allowed causality values and the model
must use `likely` or `unknown`. The parser retains the same rule as a second validation layer.

The model cannot modify prices, financial values, deterministic quant scores, quant stances,
confidence, or evidence attribution. The compact decision packet is bounded to approximately
6,000 input tokens, and schema field/array limits control email length without cutting sentences.
The Groq GPT-OSS request uses `reasoning_effort=low`, a 2,100-token completion ceiling, and at most
8 compact sources so the single strict-schema request keeps margin below the free 8,000 TPM guard.
All 20 tickers keep a compact quant summary; only the three highest-priority rows include detailed
fundamentals and trigger data.
