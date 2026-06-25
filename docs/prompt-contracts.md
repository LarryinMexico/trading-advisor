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

## V0 model policy

V0 sample reports must run without LLM API keys. Groq, Gemini, and Ollama are allowed as
configurable providers, but external model calls are disabled by default.

## Optional synthesis contract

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
