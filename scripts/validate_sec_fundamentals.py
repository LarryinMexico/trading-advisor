from __future__ import annotations

import argparse
import os
from pathlib import Path

from trading_advisor.db import connect_database, load_latest_fundamental_snapshot
from trading_advisor.settings import load_symbol_config
from trading_advisor.validation.sec_crosscheck import (
    compare_metrics,
    load_edgartools_reference,
)

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cross-check stored SEC fundamentals against EdgarTools."
    )
    parser.add_argument("--database", type=Path, default=ROOT / "data/app.db")
    parser.add_argument(
        "--symbols",
        help="Comma-separated symbols; defaults to SEC-eligible config.",
    )
    parser.add_argument("--relative-tolerance", type=float, default=0.02)
    args = parser.parse_args()

    identity = os.environ.get("SEC_USER_AGENT", "").strip()
    if not identity:
        raise SystemExit("SEC_USER_AGENT is required for EdgarTools validation.")
    try:
        from edgar import set_identity
    except ImportError as exc:
        raise SystemExit(
            "EdgarTools is not installed; run `uv sync --extra validation --dev`."
        ) from exc
    set_identity(identity)

    config = load_symbol_config(ROOT / "config/symbols.yml")
    requested = [
        symbol.strip().upper() for symbol in (args.symbols or "").split(",") if symbol.strip()
    ]
    symbols = requested or sorted(
        symbol for symbol, enabled in config.sec_companyfacts_by_symbol.items() if enabled
    )
    failures = 0
    with connect_database(args.database) as conn:
        for symbol in symbols:
            snapshot = load_latest_fundamental_snapshot(conn, symbol=symbol)
            if snapshot is None:
                print(f"SKIP {symbol}: no stored fundamental snapshot")
                continue
            reference_period, reference_metrics = load_edgartools_reference(
                symbol,
                period_type=snapshot.period_type,
            )
            comparisons = compare_metrics(
                snapshot.metrics,
                reference_metrics,
                relative_tolerance=args.relative_tolerance,
            )
            mismatches = [
                name for name, result in comparisons.items() if result["status"] == "mismatch"
            ]
            period_matches = reference_period == snapshot.period_end
            if not period_matches or mismatches:
                failures += 1
                print(
                    f"FAIL {symbol}: period={snapshot.period_end} reference={reference_period} "
                    f"mismatches={','.join(mismatches) or 'none'}"
                )
            else:
                print(f"PASS {symbol}: period={snapshot.period_end}")
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
