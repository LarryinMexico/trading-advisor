---
name: market-report
description: Use when implementing or modifying daily, weekly, or sample investment-report payloads, prompt contracts, recommendation schema, retrieval context, or report rendering.
---

1. Read `AGENTS.md`, `docs/architecture.md`, and `docs/prompt-contracts.md`.
2. Preserve the hard boundaries: no OpenAI API keys, no Codex Automation, no broker APIs, no trade execution, no sizing, no allocation, and no autonomous rebalancing.
3. Any report output consumed by code must be JSON-shaped and parser-tested.
4. Keep provider and model names configurable.
5. After changes, run:
   - `uv run ruff check .`
   - `uv run pytest -q tests/test_reports.py tests/test_prompts.py`
