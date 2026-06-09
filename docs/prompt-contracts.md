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
future configurable providers, but external model calls are disabled by default.
