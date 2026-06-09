---
name: repo-maintainer
description: Use when changing repository structure, docs, config, skills, database schema, project metadata, CI, or project-wide conventions.
---

1. Keep `AGENTS.md` short and operational. Move durable detail into `docs/`.
2. Do not add OpenAI API key requirements or Codex Automation.
3. Keep README commands synchronized with actual project commands.
4. Do not commit secrets, generated databases, raw data, or report artifacts.
5. Update `docs/schemas.md` when changing database or report schema.
6. Update `docs/prompt-contracts.md` when changing LLM/report output contracts.
7. Run:
   - `uv run ruff check .`
   - `uv run ruff format --check .`
   - `uv run pytest -q`
