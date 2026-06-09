---
name: data-ingest
description: Use when implementing or modifying source collection, normalization, dedupe, chunking, SQLite storage, FTS5 retrieval, or provider adapters.
---

1. Read `AGENTS.md`, `docs/architecture.md`, and `docs/schemas.md`.
2. V0 must work from fixtures before live APIs.
3. Preserve source metadata: id, provider, source type, URL, title, published time, fetched time, summary, and symbols.
4. Store chunks in SQLite and index them with FTS5.
5. Keep live providers disabled by default and configurable.
6. After changes, run:
   - `uv run ruff check .`
   - `uv run pytest -q tests/test_collectors.py tests/test_retrieval.py`
