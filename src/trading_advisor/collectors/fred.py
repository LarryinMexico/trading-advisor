from __future__ import annotations

import json
from datetime import datetime
from urllib.error import URLError
from urllib.parse import urlencode

from trading_advisor.models import SourceItem
from trading_advisor.net import RetryExhaustedError, RetryPolicy, http_get_json

FRED_URL = "https://api.stlouisfed.org/fred/series/observations"


class FredError(RuntimeError):
    """Raised when FRED cannot return usable macro data."""


def parse_fred_observations(
    series_id: str,
    series_name: str,
    payload: object,
    *,
    fetched_at: str | None = None,
) -> SourceItem:
    if not isinstance(payload, dict) or not isinstance(payload.get("observations"), list):
        raise FredError("FRED response does not contain observations")
    valid: list[tuple[str, float]] = []
    for observation in payload["observations"]:
        if not isinstance(observation, dict):
            continue
        try:
            value = float(observation.get("value", "."))
        except (TypeError, ValueError):
            continue
        valid.append((str(observation.get("date", "")), value))
    if not valid:
        raise FredError(f"FRED returned no observations for {series_id}")
    valid.sort(key=lambda item: item[0], reverse=True)
    latest_date, latest_value = valid[0]
    previous_value = valid[1][1] if len(valid) > 1 else latest_value
    change = round(latest_value - previous_value, 6)
    fetched = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    return SourceItem(
        id=f"fred-{series_id.lower()}-{latest_date}-asof-{fetched[:10]}",
        source_type="macro",
        provider="fred",
        external_id=series_id,
        url=f"https://fred.stlouisfed.org/series/{series_id}",
        title=series_name,
        published_at=latest_date,
        fetched_at=fetched,
        summary=f"{series_name} is {latest_value:g}, change {change:+g} from prior observation.",
        symbols=("SPY", "QQQ", "TLT"),
        raw={
            "series_id": series_id,
            "latest_value": latest_value,
            "previous_value": previous_value,
            "change": change,
            "observations": valid,
            "market_context": True,
            "observed_at": fetched,
        },
    )


def request_fred_observations(
    series_id: str,
    *,
    api_key: str,
    limit: int = 24,
    timeout: float = 20.0,
) -> dict[str, object]:
    if not api_key.strip():
        raise FredError("FRED_API_KEY is required")
    query = urlencode(
        {
            "series_id": series_id,
            "api_key": api_key,
            "file_type": "json",
            "sort_order": "desc",
            "limit": str(limit),
        }
    )
    try:
        payload = http_get_json(
            f"{FRED_URL}?{query}",
            headers={"Accept": "application/json"},
            timeout=timeout,
            policy=RetryPolicy(),
        )
    except (URLError, TimeoutError, json.JSONDecodeError, RetryExhaustedError) as exc:
        raise FredError("FRED request failed") from exc
    if not isinstance(payload, dict):
        raise FredError("FRED response must be an object")
    return payload
