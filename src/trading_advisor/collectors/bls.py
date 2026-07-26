from __future__ import annotations

import os
from datetime import date, datetime
from urllib.error import URLError

from trading_advisor.models import SourceItem
from trading_advisor.net import RetryExhaustedError, RetryPolicy, http_get_text

MARKET_RELEVANT_EVENTS = (
    "consumer price index",
    "producer price index",
    "employment situation",
    "job openings and labor turnover",
    "real earnings",
)
BLS_CALENDAR_URL = "https://www.bls.gov/schedule/news_release/bls.ics?download=1"


def parse_bls_calendar(
    text: str,
    *,
    window_start: str,
    window_end: str,
    fetched_at: str | None = None,
) -> list[SourceItem]:
    start = date.fromisoformat(window_start)
    end = date.fromisoformat(window_end)
    fetched = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    items: list[SourceItem] = []
    for block in _event_blocks(text):
        fields = _fields(block)
        summary = fields.get("SUMMARY", "").strip()
        event_date = _event_date(fields.get("DTSTART", ""))
        if (
            event_date is None
            or not start <= event_date <= end
            or not any(term in summary.lower() for term in MARKET_RELEVANT_EVENTS)
        ):
            continue
        items.append(
            SourceItem(
                id=f"bls-event-{event_date.isoformat()}-{_slug(summary)}",
                source_type="event",
                provider="bls",
                external_id=f"{event_date.isoformat()}:{summary}",
                url=fields.get("URL") or "https://www.bls.gov/schedule/",
                title=summary,
                published_at=event_date.isoformat(),
                fetched_at=fetched,
                summary=f"BLS scheduled release: {summary} on {event_date.isoformat()}.",
                symbols=("SPY", "QQQ", "TLT"),
                raw={"event_type": "macro-release", "market_context": True},
            )
        )
    return items


def request_bls_calendar(*, timeout: float = 20.0) -> str:
    user_agent = (
        os.environ.get("BLS_USER_AGENT", "").strip() or os.environ.get("SEC_USER_AGENT", "").strip()
    )
    if not user_agent:
        raise OSError("BLS contact User-Agent is required")
    try:
        return http_get_text(
            BLS_CALENDAR_URL,
            headers={"User-Agent": user_agent, "Accept": "text/calendar"},
            timeout=timeout,
            policy=RetryPolicy(),
        )
    except (URLError, TimeoutError, RetryExhaustedError) as exc:
        raise OSError("BLS calendar request failed") from exc


def _event_blocks(text: str) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for raw_line in text.replace("\r\n", "\n").splitlines():
        line = raw_line.strip()
        if line == "BEGIN:VEVENT":
            current = []
        elif line == "END:VEVENT" and current is not None:
            blocks.append(current)
            current = None
        elif current is not None:
            current.append(line)
    return blocks


def _fields(lines: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in lines:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        values[key.split(";", 1)[0]] = value
    return values


def _event_date(value: str) -> date | None:
    compact = value.strip()
    if len(compact) < 8:
        return None
    try:
        return datetime.strptime(compact[:8], "%Y%m%d").date()
    except ValueError:
        return None


def _slug(value: str) -> str:
    return "-".join(value.lower().split())
