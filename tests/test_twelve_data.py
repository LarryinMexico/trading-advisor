import json
from pathlib import Path

import pytest

from trading_advisor.collectors.twelve_data import (
    ProviderBudgetError,
    collect_twelve_data_bars,
    parse_twelve_data_time_series,
)

ROOT = Path(__file__).resolve().parents[1]


def test_parse_twelve_data_time_series_returns_chronological_bars() -> None:
    payload = json.loads((ROOT / "tests/fixtures/twelve_data/spy_daily.json").read_text())

    bars = parse_twelve_data_time_series("spy", payload, fetched_at="2026-07-01T08:00:00+08:00")

    assert [bar.date for bar in bars] == ["2026-06-27", "2026-06-30"]
    assert bars[-1].symbol == "SPY"
    assert bars[-1].close == 746.77
    assert bars[-1].provider == "twelve-data"


def test_twelve_data_collection_batches_eight_credits_per_minute() -> None:
    payload = json.loads((ROOT / "tests/fixtures/twelve_data/spy_daily.json").read_text())
    calls: list[list[str]] = []
    sleeps: list[float] = []

    def fake_request(
        symbols: list[str],
        *,
        api_key: str,
        timeout: float,
        outputsize: int,
    ) -> dict[str, object]:
        assert outputsize == 120
        calls.append(symbols)
        return {symbol: payload for symbol in symbols}

    result = collect_twelve_data_bars(
        [f"S{index}" for index in range(10)],
        api_key="secret-key",
        max_credits=10,
        request_batch=fake_request,
        sleep=sleeps.append,
    )

    assert [len(call) for call in calls] == [8, 2]
    assert sleeps == [60.0]
    assert len(result) == 10


def test_twelve_data_collection_rejects_budget_overrun() -> None:
    with pytest.raises(ProviderBudgetError, match="credits"):
        collect_twelve_data_bars(
            ["SPY", "QQQ"],
            api_key="secret-key",
            max_credits=1,
            request_batch=lambda *_args, **_kwargs: {},
            sleep=lambda _seconds: None,
        )


def test_twelve_data_history_request_uses_explicit_output_size() -> None:
    payload = json.loads((ROOT / "tests/fixtures/twelve_data/spy_daily.json").read_text())
    captured: dict[str, object] = {}

    def fake_request(
        symbols: list[str],
        *,
        api_key: str,
        timeout: float,
        outputsize: int,
    ) -> dict[str, object]:
        captured["symbols"] = symbols
        captured["outputsize"] = outputsize
        return payload

    collect_twelve_data_bars(
        ["SPY"],
        api_key="secret-key",
        outputsize=5000,
        request_batch=fake_request,
        sleep=lambda _seconds: None,
    )

    assert captured == {"symbols": ["SPY"], "outputsize": 5000}
