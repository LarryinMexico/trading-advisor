from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from urllib.error import URLError
from urllib.parse import urlencode

from trading_advisor.models import EarningsSurprise, SourceItem
from trading_advisor.net import RetryExhaustedError, RetryPolicy, http_get_json

FINNHUB_URL = "https://finnhub.io/api/v1"


class FinnhubError(RuntimeError):
    """Raised when Finnhub cannot return usable research data."""


def parse_company_news(
    symbol: str,
    payload: object,
    *,
    aliases: tuple[str, ...] = (),
    max_items: int = 5,
    fetched_at: str | None = None,
) -> list[SourceItem]:
    normalized = symbol.strip().upper()
    return _parse_news(
        payload,
        symbols=(normalized,),
        fetched_at=fetched_at,
        required_terms=(normalized, *aliases),
        subject_symbol=normalized,
        max_items=max_items,
    )


def parse_market_news(
    payload: object,
    *,
    fetched_at: str | None = None,
) -> list[SourceItem]:
    return _parse_news(
        payload,
        symbols=("SPY", "QQQ", "TLT"),
        fetched_at=fetched_at,
        market_context=True,
    )


def parse_earnings_calendar(
    payload: object,
    *,
    watchlist: list[str],
    fetched_at: str | None = None,
) -> list[SourceItem]:
    if not isinstance(payload, dict):
        return []
    entries = payload.get("earningsCalendar")
    if not isinstance(entries, list):
        return []
    allowed = {symbol.strip().upper() for symbol in watchlist}
    fetched = fetched_at or _now_iso()
    items: list[SourceItem] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        symbol = str(entry.get("symbol", "")).strip().upper()
        event_date = str(entry.get("date", "")).strip()
        if symbol not in allowed or not event_date:
            continue
        hour = str(entry.get("hour", "")).strip().lower() or "unknown"
        items.append(
            SourceItem(
                id=f"finnhub-earnings-{symbol.lower()}-{event_date}",
                source_type="event",
                provider="finnhub",
                external_id=f"earnings:{symbol}:{event_date}",
                url=None,
                title=f"{symbol} earnings scheduled",
                published_at=event_date,
                fetched_at=fetched,
                summary=f"{symbol} earnings are scheduled for {event_date} ({hour}).",
                symbols=(symbol,),
                raw={
                    **entry,
                    "event_type": "earnings",
                    "event_date": event_date,
                    "subject_symbol": symbol,
                    "subject_status": "confirmed",
                    "observation_only": False,
                },
            )
        )
    return items


def parse_earnings_surprises(
    symbol: str,
    payload: object,
) -> list[EarningsSurprise]:
    """Parse Finnhub `/stock/earnings` (actual vs. estimate EPS surprise history).

    Feeds analytics/factors.py::compute_factor_snapshot's `earnings_events`
    parameter for the earnings_surprise_pead factor. Not currently wired
    into live collection (collectors/live_data.py) -- see that module's
    docstring notes -- so this parser exists and is tested on its own, and
    the factor honestly reports no coverage until it is wired in.
    """
    if not isinstance(payload, list):
        return []
    normalized_symbol = symbol.strip().upper()
    results: list[EarningsSurprise] = []
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        report_date = str(entry.get("period", "")).strip()
        surprise_percent = entry.get("surprisePercent")
        if not report_date or not isinstance(surprise_percent, int | float):
            continue
        results.append(
            EarningsSurprise(
                symbol=normalized_symbol,
                report_date=report_date,
                surprise_pct=float(surprise_percent),
            )
        )
    return sorted(results, key=lambda surprise: surprise.report_date)


def parse_company_profile(
    symbol: str,
    payload: object,
    *,
    fetched_at: str | None = None,
) -> SourceItem | None:
    if not isinstance(payload, dict):
        return None
    market_cap = payload.get("marketCapitalization")
    if not isinstance(market_cap, int | float) or market_cap <= 0:
        return None
    normalized = symbol.strip().upper()
    fetched = fetched_at or _now_iso()
    return SourceItem(
        id=f"finnhub-profile-{normalized.lower()}-{fetched[:10]}",
        source_type="fundamentals",
        provider="finnhub",
        external_id=f"profile:{normalized}",
        url=payload.get("weburl") if isinstance(payload.get("weburl"), str) else None,
        title=f"{normalized} company profile",
        published_at=fetched[:10],
        fetched_at=fetched,
        summary=f"{normalized} market capitalization is ${float(market_cap):.2f}M.",
        symbols=(normalized,),
        raw={**payload, "market_cap_millions": float(market_cap)},
    )


def request_finnhub_json(
    endpoint: str,
    *,
    api_key: str,
    params: dict[str, str],
    timeout: float = 20.0,
) -> object:
    if not api_key.strip():
        raise FinnhubError("FINNHUB_API_KEY is required")
    query = urlencode(params)
    try:
        return http_get_json(
            f"{FINNHUB_URL}/{endpoint}?{query}",
            headers={"X-Finnhub-Token": api_key, "Accept": "application/json"},
            timeout=timeout,
            policy=RetryPolicy(),
        )
    except (URLError, TimeoutError, json.JSONDecodeError, RetryExhaustedError) as exc:
        raise FinnhubError("Finnhub request failed") from exc


def _parse_news(
    payload: object,
    *,
    symbols: tuple[str, ...],
    fetched_at: str | None,
    market_context: bool = False,
    required_terms: tuple[str, ...] = (),
    subject_symbol: str | None = None,
    max_items: int | None = None,
) -> list[SourceItem]:
    if not isinstance(payload, list):
        return []
    fetched = fetched_at or _now_iso()
    candidates: list[SourceItem] = []
    seen: set[str] = set()
    for entry in payload:
        if not isinstance(entry, dict):
            continue
        headline = str(entry.get("headline", "")).strip()
        url = str(entry.get("url", "")).strip() or None
        external_id = str(entry.get("id", "")).strip() or headline
        dedupe_key = url or external_id
        if not headline or dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        timestamp = entry.get("datetime")
        published_at = _timestamp(timestamp)
        summary = str(entry.get("summary", "")).strip()
        combined = f"{headline} {summary}"
        if required_terms and not any(_contains_term(combined, term) for term in required_terms):
            continue
        subject_confirmed = bool(
            subject_symbol
            and any(_contains_term(_headline_subject(headline), term) for term in required_terms)
        )
        candidates.append(
            SourceItem(
                id=f"finnhub-news-{external_id}",
                source_type="news",
                provider="finnhub",
                external_id=external_id,
                url=url,
                title=headline,
                published_at=published_at,
                fetched_at=fetched,
                summary=f"{headline}. {summary}" if summary else headline,
                symbols=symbols,
                raw={
                    **entry,
                    "market_context": market_context,
                    "entity_match": bool(required_terms),
                    "event_direction": 0,
                    "subject_symbol": subject_symbol if subject_confirmed else None,
                    "subject_status": (
                        "market"
                        if market_context
                        else "confirmed"
                        if subject_confirmed
                        else "ambiguous"
                    ),
                    "observation_only": not market_context and not subject_confirmed,
                },
            )
        )
    ranked = sorted(candidates, key=_news_rank, reverse=True)
    items: list[SourceItem] = []
    normalized_titles: list[str] = []
    for item in ranked:
        normalized_title = _normalized_title(item.title)
        if any(
            normalized_title == existing
            or SequenceMatcher(None, normalized_title, existing).ratio() >= 0.98
            for existing in normalized_titles
        ):
            continue
        items.append(item)
        normalized_titles.append(normalized_title)
        if max_items is not None and len(items) >= max_items:
            break
    return items


def _headline_subject(headline: str) -> str:
    return re.split(r":|\s[-–—|]\s", headline, maxsplit=1)[0]


def _contains_term(text: str, term: str) -> bool:
    normalized = term.strip()
    if not normalized:
        return False
    return bool(
        re.search(
            rf"(?<![A-Za-z0-9]){re.escape(normalized)}(?![A-Za-z0-9])",
            text,
            flags=re.IGNORECASE,
        )
    )


def _normalized_title(value: str) -> str:
    words = re.findall(r"[a-z0-9]+", value.lower())
    return " ".join(word for word in words if word not in {"a", "an", "the"})


def _news_rank(item: SourceItem) -> tuple[int, int, str]:
    source = str(item.raw.get("source", "")).lower()
    source_quality = 2 if source in {"reuters", "associated press", "cnbc"} else 1
    headline_match = 1 if item.raw.get("entity_match") else 0
    return headline_match, source_quality, item.published_at or ""


def _timestamp(value: object) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC).isoformat(timespec="seconds")
    except (TypeError, ValueError, OSError):
        return None


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")
