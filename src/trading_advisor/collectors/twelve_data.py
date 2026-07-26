from __future__ import annotations

import json
import time
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal, InvalidOperation
from urllib.error import URLError
from urllib.parse import urlencode

from trading_advisor.models import MarketBar
from trading_advisor.net import RetryExhaustedError, RetryPolicy, http_get_json

TWELVE_DATA_URL = "https://api.twelvedata.com/time_series"


class ProviderBudgetError(ValueError):
    """Raised when a configured free-tier budget would be exceeded."""


class TwelveDataError(RuntimeError):
    """Raised when Twelve Data cannot return usable market data."""


def parse_twelve_data_time_series(
    symbol: str,
    payload: dict[str, object],
    *,
    fetched_at: str | None = None,
) -> list[MarketBar]:
    if payload.get("status") == "error" or payload.get("code"):
        raise TwelveDataError("Twelve Data returned an error response")
    values = payload.get("values")
    if not isinstance(values, list):
        raise TwelveDataError(f"Twelve Data returned no time series for {symbol.upper()}")
    normalized_symbol = symbol.strip().upper()
    fetched = fetched_at or datetime.now().astimezone().isoformat(timespec="seconds")
    bars: list[MarketBar] = []
    for value in values:
        if not isinstance(value, dict):
            continue
        try:
            bars.append(
                MarketBar(
                    symbol=normalized_symbol,
                    date=str(value["datetime"])[:10],
                    open=_number(value["open"]),
                    high=_number(value["high"]),
                    low=_number(value["low"]),
                    close=_number(value["close"]),
                    volume=int(_number(value.get("volume", 0))),
                    provider="twelve-data",
                    fetched_at=fetched,
                )
            )
        except (KeyError, ValueError, TypeError):
            continue
    if not bars:
        raise TwelveDataError(f"Twelve Data returned no valid bars for {normalized_symbol}")
    return sorted(bars, key=lambda bar: bar.date)


def collect_twelve_data_bars(
    symbols: list[str],
    *,
    api_key: str,
    max_credits: int = 50,
    credits_per_minute: int = 8,
    request_batch: Callable[..., dict[str, object]] | None = None,
    sleep: Callable[[float], object] = time.sleep,
    timeout: float = 20.0,
    outputsize: int = 120,
) -> dict[str, list[MarketBar]]:
    normalized = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols if symbol.strip()))
    if not api_key.strip():
        raise TwelveDataError("TWELVE_DATA_API_KEY is required")
    if len(normalized) > max_credits:
        raise ProviderBudgetError("Twelve Data credits would exceed the per-run budget")
    if credits_per_minute <= 0:
        raise ProviderBudgetError("Twelve Data credits_per_minute must be positive")
    if not 1 <= outputsize <= 5000:
        raise ValueError("Twelve Data outputsize must be between 1 and 5000")
    requester = request_batch or _request_batch
    collected: dict[str, list[MarketBar]] = {}
    batches = [
        normalized[index : index + credits_per_minute]
        for index in range(0, len(normalized), credits_per_minute)
    ]
    for index, batch in enumerate(batches):
        if index:
            sleep(60.0)
        payload = requester(
            batch,
            api_key=api_key,
            timeout=timeout,
            outputsize=outputsize,
        )
        if len(batch) == 1 and "values" in payload:
            payload_by_symbol = {batch[0]: payload}
        else:
            payload_by_symbol = payload
        for symbol in batch:
            symbol_payload = payload_by_symbol.get(symbol)
            if not isinstance(symbol_payload, dict):
                continue
            try:
                collected[symbol] = parse_twelve_data_time_series(symbol, symbol_payload)
            except TwelveDataError:
                continue
    return collected


def _request_batch(
    symbols: list[str],
    *,
    api_key: str,
    timeout: float,
    outputsize: int,
) -> dict[str, object]:
    query = urlencode(
        {
            "symbol": ",".join(symbols),
            "interval": "1day",
            "outputsize": str(outputsize),
            "order": "ASC",
            "timezone": "Exchange",
            "adjust": "all",
        }
    )
    try:
        payload = http_get_json(
            f"{TWELVE_DATA_URL}?{query}",
            headers={"Authorization": f"apikey {api_key}", "Accept": "application/json"},
            timeout=timeout,
            policy=RetryPolicy(),
        )
    except (URLError, TimeoutError, json.JSONDecodeError, RetryExhaustedError) as exc:
        raise TwelveDataError("Twelve Data request failed") from exc
    if not isinstance(payload, dict):
        raise TwelveDataError("Twelve Data response must be an object")
    return payload


def _number(value: object) -> float:
    try:
        return float(Decimal(str(value)))
    except (InvalidOperation, TypeError) as exc:
        raise ValueError("market value must be numeric") from exc
