from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from trading_advisor.models import SourceItem


def load_fixture_source_items(path: Path) -> list[SourceItem]:
    raw_items = json.loads(path.read_text())
    if not isinstance(raw_items, list):
        raise ValueError("fixture source items must be a JSON list")
    return [normalize_source_item(raw_item) for raw_item in raw_items]


def normalize_source_item(raw: dict[str, Any]) -> SourceItem:
    symbols = raw.get("symbols", [])
    if not isinstance(symbols, list) or not all(isinstance(symbol, str) for symbol in symbols):
        raise ValueError("source item symbols must be a list of strings")

    required = ["id", "source_type", "provider", "title", "fetched_at", "summary"]
    for field in required:
        if not isinstance(raw.get(field), str) or not raw[field].strip():
            raise ValueError(f"source item missing required string field: {field}")

    return SourceItem(
        id=str(raw["id"]),
        source_type=str(raw["source_type"]),
        provider=str(raw["provider"]),
        external_id=_optional_str(raw.get("external_id")),
        url=_optional_str(raw.get("url")),
        title=str(raw["title"]),
        published_at=_optional_str(raw.get("published_at")),
        fetched_at=str(raw["fetched_at"]),
        summary=str(raw["summary"]),
        symbols=tuple(symbol.strip().upper() for symbol in symbols if symbol.strip()),
        raw=dict(raw),
    )


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    return str(value)
