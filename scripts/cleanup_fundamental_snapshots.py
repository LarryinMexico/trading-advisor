from __future__ import annotations

import argparse
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from trading_advisor.db import connect_database

ROOT = Path(__file__).resolve().parents[1]

# One-shot maintenance for rows written by a pre-`-asof-` version of
# collectors/sec.py. That code derived `source_item_id` from the *report* date
# rather than the row's own accounting period, so a row could claim
# `sec-jpm-companyfacts-2025-03-31` while holding `period_end` 2014-09-30. The
# id is not decoration: delivery/readiness.py cross-checks each metric's
# provenance `source_item_id` against the snapshot, and any later historical or
# calibration query joining a snapshot back to its source item inherits the lie.
# db.load_latest_fundamental_snapshot's 550-day bound keeps these rows out of a
# report, but it does not remove them.
#
# The invariant a healthy row satisfies: `source_item_id` contains the row's own
# `period_end` (current format is
# `sec-<symbol>-companyfacts-<period_end>-asof-<report_date>`).


@dataclass(frozen=True)
class SnapshotRow:
    id: str
    symbol: str
    period_end: str
    source_item_id: str | None
    created_at: str

    @property
    def is_corrupt(self) -> bool:
        return not self.source_item_id or self.period_end not in self.source_item_id


def load_rows(conn: sqlite3.Connection) -> list[SnapshotRow]:
    return [
        SnapshotRow(*row)
        for row in conn.execute(
            """
            SELECT id, symbol, period_end, source_item_id, created_at
            FROM fundamental_snapshot
            ORDER BY symbol, period_end
            """
        ).fetchall()
    ]


def report(rows: list[SnapshotRow], doomed: list[SnapshotRow]) -> str:
    if not doomed:
        return "No fundamental_snapshot rows violate the source_item_id/period_end invariant."
    doomed_ids = {row.id for row in doomed}
    survivors: dict[str, int] = {}
    for row in rows:
        if row.id not in doomed_ids:
            survivors[row.symbol] = survivors.get(row.symbol, 0) + 1
    lines = [
        f"{len(doomed)} of {len(rows)} fundamental_snapshot rows to delete "
        "(source_item_id does not carry the row's own period_end):",
        "",
        f"  {'SYMBOL':<7} {'PERIOD_END':<12} {'CREATED':<11} {'REMAINING':<9} SOURCE_ITEM_ID",
    ]
    for row in doomed:
        remaining = survivors.get(row.symbol, 0)
        flag = "  <-- symbol left with no snapshot" if remaining == 0 else ""
        lines.append(
            f"  {row.symbol:<7} {row.period_end:<12} {row.created_at[:10]:<11} "
            f"{remaining:<9} {row.source_item_id}{flag}"
        )
    orphaned = sorted({row.symbol for row in doomed if survivors.get(row.symbol, 0) == 0})
    if orphaned:
        lines += [
            "",
            "Symbols left with no snapshot at all: " + ", ".join(orphaned) + ".",
            "That is the intended outcome -- a symbol with no data must read as "
            "`missing`, not as a stale row from another period. Watchlist symbols "
            "are re-fetched on the next live daily run (or "
            "`run_weekly.py --refresh-stale-fundamentals`).",
        ]
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Delete fundamental_snapshot rows whose source_item_id does not match "
            "their own period_end (legacy pre-`-asof-` writes). Dry-run by default."
        )
    )
    parser.add_argument("--database", type=Path, default=ROOT / "data/app.db")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Actually delete. Without this flag the script only prints what it would delete.",
    )
    args = parser.parse_args()

    with connect_database(args.database) as conn:
        rows = load_rows(conn)
        doomed = [row for row in rows if row.is_corrupt]
        print(report(rows, doomed))
        if not doomed:
            return
        if not args.apply:
            print("\nDry run. Re-run with --apply to delete these rows.")
            return
        conn.executemany(
            "DELETE FROM fundamental_snapshot WHERE id = ?",
            [(row.id,) for row in doomed],
        )
        conn.commit()
        print(f"\nDeleted {len(doomed)} rows from {args.database}.")


if __name__ == "__main__":
    main()
