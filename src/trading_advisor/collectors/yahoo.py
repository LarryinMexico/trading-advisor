from __future__ import annotations

import json
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from urllib.parse import quote
from urllib.request import Request, urlopen

from trading_advisor.models import MarketBar, SourceItem

YAHOO_CHART_BASE_URL = "https://query1.finance.yahoo.com/v8/finance/chart"


def build_yahoo_chart_url(symbol: str) -> str:
    normalized = quote(symbol.strip().upper())
    return f"{YAHOO_CHART_BASE_URL}/{normalized}?range=6mo&interval=1d"


def parse_yahoo_chart_bars(
    symbol: str,
    json_text: str,
    *,
    fetched_at: str | None = None,
) -> list[MarketBar]:
    normalized_symbol = symbol.strip().upper()
    rows = _chart_rows(normalized_symbol, json_text)
    fetched = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    return [
        MarketBar(
            symbol=normalized_symbol,
            date=str(row["date"]),
            open=float(_decimal(row["open"])),
            high=float(_decimal(row["high"])),
            low=float(_decimal(row["low"])),
            close=float(_decimal(row["close"])),
            volume=int(_decimal(row["volume"])),
            provider="yahoo",
            fetched_at=fetched,
        )
        for row in rows
    ]


def parse_yahoo_chart_json(
    symbol: str,
    json_text: str,
    *,
    fetched_at: str | None = None,
) -> SourceItem:
    data = json.loads(json_text)
    chart = data.get("chart", {})
    if not isinstance(chart, dict):
        raise ValueError("Yahoo chart payload must contain chart object")
    error = chart.get("error")
    if error:
        raise ValueError(f"Yahoo chart returned error: {error}")
    results = chart.get("result", [])
    if not isinstance(results, list) or not results:
        raise ValueError("Yahoo chart payload does not contain results")
    result = results[0]
    if not isinstance(result, dict):
        raise ValueError("Yahoo chart result must be an object")

    timestamps = result.get("timestamp", [])
    indicators = result.get("indicators", {})
    if not isinstance(timestamps, list) or not isinstance(indicators, dict):
        raise ValueError("Yahoo chart payload is missing timestamp or indicators")
    quote_items = indicators.get("quote", [])
    if not isinstance(quote_items, list) or not quote_items or not isinstance(quote_items[0], dict):
        raise ValueError("Yahoo chart payload is missing quote data")
    quotes = quote_items[0]

    rows = _price_rows(timestamps, quotes)
    if not rows:
        raise ValueError(f"Yahoo chart for {symbol} does not contain price rows")

    latest = rows[-1]
    previous = rows[-2] if len(rows) > 1 else None
    normalized_symbol = symbol.strip().upper()
    close = _decimal(latest["close"])
    high = _decimal(latest["high"])
    low = _decimal(latest["low"])
    volume = int(_decimal(latest["volume"]))
    pct_change = _pct_change(close, _decimal(previous["close"]) if previous else None)
    direction = "flat"
    if pct_change > 0:
        direction = "up"
    elif pct_change < 0:
        direction = "down"

    summary = (
        f"{normalized_symbol} closed at {close:.2f} on {latest['date']}, "
        f"{direction} {abs(pct_change):.2f}% from the prior close. "
        f"Daily range: {low:.2f}-{high:.2f}; volume {volume}. "
        "Source: Yahoo chart fallback."
    )
    return SourceItem(
        id=f"yahoo-{normalized_symbol.lower()}-{latest['date']}",
        source_type="market",
        provider="yahoo",
        external_id=normalized_symbol,
        url=build_yahoo_chart_url(symbol),
        title=f"{normalized_symbol} daily market data from Yahoo chart",
        published_at=str(latest["date"]),
        fetched_at=fetched_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        summary=summary,
        symbols=(normalized_symbol,),
        raw={
            "symbol": normalized_symbol,
            "latest": latest,
            "previous": previous,
            "pct_change": float(pct_change),
        },
    )


def collect_yahoo_daily_item(symbol: str, *, timeout: float = 10.0) -> SourceItem:
    request = Request(
        build_yahoo_chart_url(symbol),
        headers={"User-Agent": "trading-advisor/0.1 local research"},
    )
    with urlopen(request, timeout=timeout) as response:
        json_text = response.read().decode("utf-8")
    return parse_yahoo_chart_json(symbol, json_text)


def collect_yahoo_bars(symbol: str, *, timeout: float = 10.0) -> list[MarketBar]:
    request = Request(
        build_yahoo_chart_url(symbol),
        headers={"User-Agent": "trading-advisor/0.1 local research"},
    )
    with urlopen(request, timeout=timeout) as response:
        json_text = response.read().decode("utf-8")
    return parse_yahoo_chart_bars(symbol, json_text)


def _chart_rows(symbol: str, json_text: str) -> list[dict[str, object]]:
    data = json.loads(json_text)
    chart = data.get("chart", {})
    if not isinstance(chart, dict) or chart.get("error"):
        raise ValueError(f"Yahoo chart returned an error for {symbol}")
    results = chart.get("result", [])
    if not isinstance(results, list) or not results or not isinstance(results[0], dict):
        raise ValueError("Yahoo chart payload does not contain results")
    result = results[0]
    timestamps = result.get("timestamp", [])
    indicators = result.get("indicators", {})
    if not isinstance(timestamps, list) or not isinstance(indicators, dict):
        raise ValueError("Yahoo chart payload is missing timestamp or indicators")
    quote_items = indicators.get("quote", [])
    if not isinstance(quote_items, list) or not quote_items or not isinstance(quote_items[0], dict):
        raise ValueError("Yahoo chart payload is missing quote data")
    rows = _price_rows(timestamps, quote_items[0])
    if not rows:
        raise ValueError(f"Yahoo chart for {symbol} does not contain price rows")
    return rows


def _price_rows(timestamps: list[object], quotes: dict[str, object]) -> list[dict[str, object]]:
    open_values = _list(quotes.get("open"))
    high_values = _list(quotes.get("high"))
    low_values = _list(quotes.get("low"))
    close_values = _list(quotes.get("close"))
    volume_values = _list(quotes.get("volume"))

    rows: list[dict[str, object]] = []
    for index, timestamp in enumerate(timestamps):
        row = {
            "date": _date_from_timestamp(timestamp),
            "open": _at(open_values, index),
            "high": _at(high_values, index),
            "low": _at(low_values, index),
            "close": _at(close_values, index),
            "volume": _at(volume_values, index),
        }
        if all(
            row[field] is not None for field in ["date", "open", "high", "low", "close", "volume"]
        ):
            rows.append(row)
    return rows


def _date_from_timestamp(value: object) -> str | None:
    try:
        return datetime.fromtimestamp(int(value), tz=UTC).date().isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _list(value: object) -> list[object]:
    return value if isinstance(value, list) else []


def _at(values: list[object], index: int) -> object | None:
    return values[index] if index < len(values) else None


def _decimal(value: object) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError(f"invalid decimal value: {value!r}") from exc


def _pct_change(close: Decimal, previous_close: Decimal | None) -> Decimal:
    if previous_close is None or previous_close == 0:
        return Decimal("0")
    return ((close - previous_close) / previous_close) * Decimal("100")
