from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

from trading_advisor.analytics.calibration import evaluate_walk_forward, evaluate_walk_forward_v2
from trading_advisor.collectors.twelve_data import collect_twelve_data_bars
from trading_advisor.db import (
    connect_database,
    initialize_database,
    load_market_bars,
    upsert_market_bars,
)
from trading_advisor.settings import (
    load_env_file,
    load_market_universe_config,
    load_watchlist,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Run point-in-time walk-forward diagnostics for deterministic quant models."
    )
    parser.add_argument("--database", type=Path, default=ROOT / "data/app.db")
    parser.add_argument("--fetch-live", action="store_true")
    parser.add_argument("--outputsize", type=int, default=1300)
    parser.add_argument("--train-days", type=int, default=252)
    parser.add_argument("--test-days", type=int, default=63)
    parser.add_argument(
        "--model-version",
        choices=("deterministic-quant-v1", "deterministic-quant-v2"),
        default="deterministic-quant-v1",
        help=(
            "v1 writes the live report calibration manifest; "
            "v2 writes a shadow-only price/volume manifest."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
    )
    args = parser.parse_args()
    output_path = args.output or _default_output_for_model(args.model_version)

    load_env_file(ROOT / ".env")
    watchlist = load_watchlist(ROOT / "config/watchlist.yml")
    universe = load_market_universe_config(ROOT / "config/market_universe.yml")
    symbols = list(dict.fromkeys([*watchlist.tickers, *universe.all_symbols]))
    with connect_database(args.database) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        if args.fetch_live:
            bars = collect_twelve_data_bars(
                symbols,
                api_key=os.environ.get("TWELVE_DATA_API_KEY", ""),
                max_credits=int(os.environ.get("MAX_TWELVE_DATA_CREDITS_PER_RUN", "50")),
                outputsize=args.outputsize,
            )
            upsert_market_bars(conn, [bar for values in bars.values() for bar in values])
        bars_by_symbol = {symbol: load_market_bars(conn, symbol=symbol) for symbol in symbols}

    spy = bars_by_symbol.get("SPY", [])
    if len(spy) < 756:
        raise SystemExit(
            "At least 756 SPY sessions are required; "
            "rerun with --fetch-live and sufficient history."
        )
    if args.model_version == "deterministic-quant-v2":
        manifest = evaluate_walk_forward_v2(
            bars_by_symbol,
            watchlist=watchlist.tickers,
            train_days=args.train_days,
            test_days=args.test_days,
        )
    else:
        manifest = evaluate_walk_forward(
            bars_by_symbol,
            watchlist=watchlist.tickers,
            core_symbols=universe.core_symbols,
            sector_symbols=universe.sector_symbols,
            train_days=args.train_days,
            test_days=args.test_days,
        )
    manifest["generated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    if args.model_version == "deterministic-quant-v1":
        manifest["predictive_value_status"] = _predictive_value_status(manifest)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
    print(f"Calibration manifest: {output_path}")
    print(f"Predictive value: {manifest['predictive_value_status']}")


def _default_output_for_model(model_version: str) -> Path:
    if model_version == "deterministic-quant-v2":
        return ROOT / "data/artifacts/quant-calibration-v2-shadow.json"
    return ROOT / "data/artifacts/quant-calibration-latest.json"


def _predictive_value_status(manifest: dict[str, object]) -> str:
    if int(manifest.get("sample_count", 0)) < 200:
        return "insufficient"
    metrics = manifest.get("metrics")
    if not isinstance(metrics, dict):
        return "failed"
    required = [metrics.get("5d"), metrics.get("20d")]
    if not all(isinstance(value, dict) for value in required):
        return "failed"
    passed = all(
        float(value.get("rank_ic") or 0) > 0
        and float(value.get("buy_hit_rate") or 0) >= 0.5
        and float(value.get("sell_hit_rate") or 0) >= 0.5
        for value in required
        if isinstance(value, dict)
    )
    return "validated" if passed else "failed"


if __name__ == "__main__":
    main()
