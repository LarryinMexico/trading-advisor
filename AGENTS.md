# trading-advisor

## Mission
Build a local-first decision-support research system for a user-defined US stock watchlist.
The system produces daily or weekly investment research reports with evidence-backed
buy / hold / sell / watch stances.

## Hard boundaries
- Do not use OpenAI API keys or OpenAI paid API services.
- Do not use Codex Automation, recurring tasks, heartbeats, or monitors.
- Do not implement broker integration, trade execution, order placement, position sizing,
  portfolio allocation, or autonomous rebalancing.
- Do not hardcode the user's watchlist in Python code.
- Do not assume user requirements that are not documented.

## Cost policy
- Prefer free-tier or local-first providers.
- Default LLM provider may be Groq, Gemini, or Ollama depending on availability.
- All external providers must be configurable.
- Add usage guards for API calls, retries, and report generation.
- If a feature requires paid infrastructure, document it as deferred.

## Source of truth
- `AGENTS.md` defines project boundaries.
- `docs/architecture.md` defines system design.
- `docs/schemas.md` defines data contracts.
- `docs/prompt-contracts.md` defines LLM input/output contracts.
- `config/` defines watchlists, providers, prompts, and report settings.

## Agent skills and plugins
- Use or install relevant skills/plugins directly when they materially improve the work.
- Keep agent-local harness files such as `.agents/` and `.codex/` untracked unless the user explicitly changes this boundary.
- Do not install broker, trading execution, or paid OpenAI-specific integrations unless the user explicitly changes the project boundary.

## Development rules
- Use Python 3.12 and `uv`.
- Use SQLite + FTS5 for V0 retrieval.
- Use fixtures before live APIs.
- Keep LLM/provider/model names configurable.
- All report outputs consumed by code must have parser/schema tests.
- Add or update tests when changing schemas, prompts, provider normalization, retrieval, or report rendering.

## Commands
- `uv sync --all-extras --dev`
- `uv run ruff check .`
- `uv run ruff format --check .`
- `uv run pytest -q`
- `uv run python -m trading_advisor.pipelines.sample_report`

## Done means
- Local commands run.
- Tests pass.
- Report JSON, Markdown, and HTML are generated from fixtures.
- No secrets are committed.
- Docs match implemented behavior.
