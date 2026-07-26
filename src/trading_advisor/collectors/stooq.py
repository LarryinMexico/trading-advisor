from __future__ import annotations

import csv
from datetime import datetime
from decimal import Decimal, InvalidOperation
from io import StringIO
from pathlib import Path
from urllib.parse import urlencode

from trading_advisor.models import MarketBar, SourceItem
from trading_advisor.net import RetryPolicy, http_get_text

STOOQ_DAILY_BASE_URL = "https://stooq.com/q/d/l/"


def stooq_symbol(symbol: str) -> str:
    return f"{symbol.strip().lower()}.us"


def build_stooq_daily_url(symbol: str) -> str:
    return f"{STOOQ_DAILY_BASE_URL}?{urlencode({'s': stooq_symbol(symbol), 'i': 'd'})}"


def parse_stooq_daily_csv(
    symbol: str,
    csv_text: str,
    *,
    fetched_at: str | None = None,
) -> SourceItem:
    rows = [row for row in csv.DictReader(StringIO(csv_text)) if _is_price_row(row)]
    if not rows:
        raise ValueError(f"Stooq CSV for {symbol} does not contain price rows")

    latest = rows[-1]
    previous = rows[-2] if len(rows) > 1 else None
    normalized_symbol = symbol.strip().upper()
    date_value = str(latest["Date"])
    close = _decimal(latest["Close"])
    high = _decimal(latest["High"])
    low = _decimal(latest["Low"])
    volume = int(_decimal(latest["Volume"]))
    pct_change = _pct_change(close, _decimal(previous["Close"]) if previous else None)
    direction = "flat"
    if pct_change > 0:
        direction = "up"
    elif pct_change < 0:
        direction = "down"

    summary = (
        f"{normalized_symbol} closed at {close:.2f} on {date_value}, "
        f"{direction} {abs(pct_change):.2f}% from the prior close. "
        f"Daily range: {low:.2f}-{high:.2f}; volume {volume}."
    )
    raw = {
        "symbol": normalized_symbol,
        "stooq_symbol": stooq_symbol(symbol),
        "latest": dict(latest),
        "previous": dict(previous) if previous else None,
        "pct_change": float(pct_change),
    }
    return SourceItem(
        id=f"stooq-{normalized_symbol.lower()}-{date_value}",
        source_type="market",
        provider="stooq",
        external_id=stooq_symbol(symbol),
        url=build_stooq_daily_url(symbol),
        title=f"{normalized_symbol} daily market data from Stooq",
        published_at=date_value,
        fetched_at=fetched_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        summary=summary,
        symbols=(normalized_symbol,),
        raw=raw,
    )


def parse_stooq_daily_history(
    symbol: str,
    csv_text: str,
    *,
    fetched_at: str | None = None,
    provider: str = "stooq-backfill",
) -> list[MarketBar]:
    """Parse every usable daily bar in a Stooq CSV (calibration backfill).

    Unlike `parse_stooq_daily_csv`, which only looks at the latest two rows
    to build a single live SourceItem, this keeps the full history the Stooq
    endpoint already returns. Rows with a missing/`N/D` OHLC value are
    dropped (a bar with no price is unusable); a missing/`N/D` volume is
    tolerated and recorded as 0 rather than dropping the whole bar, since
    volume-less rows are common in older Stooq history and the close price
    is still usable for return-based factors.
    """
    normalized_symbol = symbol.strip().upper()
    fetched = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    bars: list[MarketBar] = []
    for row in csv.DictReader(StringIO(csv_text)):
        if not _has_valid_ohlc(row):
            continue
        try:
            bars.append(
                MarketBar(
                    symbol=normalized_symbol,
                    date=str(row["Date"]),
                    open=float(_decimal(row["Open"])),
                    high=float(_decimal(row["High"])),
                    low=float(_decimal(row["Low"])),
                    close=float(_decimal(row["Close"])),
                    volume=_volume(row.get("Volume")),
                    provider=provider,
                    fetched_at=fetched,
                )
            )
        except ValueError:
            continue
    return sorted(bars, key=lambda bar: bar.date)


def load_stooq_csv_dir_items(
    watchlist: list[str],
    csv_dir: Path,
    *,
    fetched_at: str | None = None,
) -> list[SourceItem]:
    items: list[SourceItem] = []
    for symbol in watchlist:
        path = _find_stooq_csv_path(symbol, csv_dir)
        if path is None:
            continue
        items.append(parse_stooq_daily_csv(symbol, path.read_text(), fetched_at=fetched_at))
    return items


def collect_stooq_daily_item(symbol: str, *, timeout: float = 10.0) -> SourceItem:
    csv_text = http_get_text(
        build_stooq_daily_url(symbol),
        headers={"User-Agent": "trading-advisor/0.1 local research"},
        timeout=timeout,
        policy=RetryPolicy(),
    )
    return parse_stooq_daily_csv(symbol, csv_text)


def collect_stooq_daily_history(
    symbol: str,
    *,
    timeout: float = 30.0,
    provider: str = "stooq-backfill",
) -> list[MarketBar]:
    csv_text = http_get_text(
        build_stooq_daily_url(symbol),
        headers={"User-Agent": "trading-advisor/0.1 local research"},
        timeout=timeout,
        policy=RetryPolicy(),
    )
    return parse_stooq_daily_history(symbol, csv_text, provider=provider)


def _find_stooq_csv_path(symbol: str, csv_dir: Path) -> Path | None:
    candidates = [
        csv_dir / f"{symbol.upper()}.csv",
        csv_dir / f"{symbol.lower()}.csv",
        csv_dir / f"{stooq_symbol(symbol)}.csv",
    ]
    return next((path for path in candidates if path.exists()), None)


def _is_price_row(row: dict[str, str]) -> bool:
    required = ["Date", "Open", "High", "Low", "Close", "Volume"]
    return all(row.get(field) and row[field] != "N/D" for field in required)


def _has_valid_ohlc(row: dict[str, str]) -> bool:
    required = ["Date", "Open", "High", "Low", "Close"]
    return all(row.get(field) and row[field] != "N/D" for field in required)


def _volume(value: str | None) -> int:
    if not value or value == "N/D":
        return 0
    try:
        return int(_decimal(value))
    except ValueError:
        return 0


def _decimal(value: str) -> Decimal:
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise ValueError(f"invalid decimal value: {value!r}") from exc


def _pct_change(close: Decimal, previous_close: Decimal | None) -> Decimal:
    if previous_close is None or previous_close == 0:
        return Decimal("0")
    return ((close - previous_close) / previous_close) * Decimal("100")
