"""Pure diff between the current report payload and the prior one of the same type.

Drives the email's "today's changes" section: on most days almost nothing here is
new, and burying that fact under a full re-statement of the whole watchlist is
exactly the "too cluttered" complaint this module exists to fix. `diff_payloads`
takes two already-loaded report payload dicts and returns a `ChangeSet`; it does
not touch SQLite or any other I/O itself.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

_EARNINGS_LOOKOUT_DAYS = 3


@dataclass(frozen=True)
class StanceChange:
    symbol: str
    previous_stance: str
    current_stance: str


@dataclass(frozen=True)
class ScoreMove:
    symbol: str
    previous_score: float
    current_score: float
    delta: float


@dataclass(frozen=True)
class EvidenceChange:
    symbol: str
    previous_status: str
    current_status: str


@dataclass(frozen=True)
class UpcomingEarnings:
    symbol: str
    event_date: str
    title: str


@dataclass(frozen=True)
class ChangeSet:
    is_first_report: bool
    stance_changes: list[StanceChange] = field(default_factory=list)
    score_moves: list[ScoreMove] = field(default_factory=list)
    evidence_changes: list[EvidenceChange] = field(default_factory=list)
    new_earnings: list[UpcomingEarnings] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        return bool(
            self.stance_changes or self.score_moves or self.evidence_changes or self.new_earnings
        )


def diff_payloads(
    current: dict[str, object],
    previous: dict[str, object] | None,
    *,
    score_move_threshold: float = 15.0,
) -> ChangeSet:
    if previous is None:
        return ChangeSet(is_first_report=True)
    return ChangeSet(
        is_first_report=False,
        stance_changes=_stance_changes(current, previous),
        score_moves=_score_moves(current, previous, threshold=score_move_threshold),
        evidence_changes=_evidence_changes(current, previous),
        new_earnings=_new_earnings(current, previous),
    )


def _tickers_by_symbol(payload: dict[str, object]) -> dict[str, dict[str, object]]:
    rows = payload.get("tickers")
    if not isinstance(rows, list):
        return {}
    result: dict[str, dict[str, object]] = {}
    for row in rows:
        if isinstance(row, dict) and row.get("symbol"):
            result[str(row["symbol"]).upper()] = row
    return result


def _quant_stance(row: dict[str, object]) -> str:
    return str(row.get("quant_stance", row.get("stance", "watch")))


def _stance_changes(
    current: dict[str, object],
    previous: dict[str, object],
) -> list[StanceChange]:
    current_rows = _tickers_by_symbol(current)
    previous_rows = _tickers_by_symbol(previous)
    changes = []
    for symbol, row in current_rows.items():
        previous_row = previous_rows.get(symbol)
        if previous_row is None:
            continue
        current_stance = _quant_stance(row)
        previous_stance = _quant_stance(previous_row)
        if current_stance != previous_stance:
            changes.append(
                StanceChange(
                    symbol=symbol,
                    previous_stance=previous_stance,
                    current_stance=current_stance,
                )
            )
    return sorted(changes, key=lambda change: change.symbol)


def _score_moves(
    current: dict[str, object],
    previous: dict[str, object],
    *,
    threshold: float,
) -> list[ScoreMove]:
    current_rows = _tickers_by_symbol(current)
    previous_rows = _tickers_by_symbol(previous)
    moves = []
    for symbol, row in current_rows.items():
        previous_row = previous_rows.get(symbol)
        if previous_row is None:
            continue
        current_score = row.get("score")
        previous_score = previous_row.get("score")
        if not isinstance(current_score, int | float) or not isinstance(
            previous_score, int | float
        ):
            continue
        delta = float(current_score) - float(previous_score)
        if abs(delta) >= threshold:
            moves.append(
                ScoreMove(
                    symbol=symbol,
                    previous_score=float(previous_score),
                    current_score=float(current_score),
                    delta=delta,
                )
            )
    return sorted(moves, key=lambda move: abs(move.delta), reverse=True)


def _synthesis(payload: dict[str, object]) -> dict[str, object]:
    synthesis = payload.get("investment_synthesis")
    if not isinstance(synthesis, dict):
        synthesis = payload.get("synthesis")
    return synthesis if isinstance(synthesis, dict) else {}


def _per_ticker_status(payload: dict[str, object]) -> dict[str, str]:
    per_ticker = _synthesis(payload).get("per_ticker")
    if not isinstance(per_ticker, list):
        return {}
    result: dict[str, str] = {}
    for item in per_ticker:
        if isinstance(item, dict) and item.get("symbol"):
            result[str(item["symbol"]).upper()] = str(item.get("status", ""))
    return result


def _evidence_changes(
    current: dict[str, object],
    previous: dict[str, object],
) -> list[EvidenceChange]:
    current_status = _per_ticker_status(current)
    previous_status = _per_ticker_status(previous)
    changes = []
    for symbol, status in current_status.items():
        previous_symbol_status = previous_status.get(symbol)
        if previous_symbol_status is not None and previous_symbol_status != status:
            changes.append(
                EvidenceChange(
                    symbol=symbol,
                    previous_status=previous_symbol_status,
                    current_status=status,
                )
            )
    return sorted(changes, key=lambda change: change.symbol)


def _upcoming_earnings_within(
    payload: dict[str, object],
    *,
    days: int,
) -> dict[str, dict[str, object]]:
    try:
        start = date.fromisoformat(str(payload.get("report_date")))
    except ValueError:
        return {}
    end = start + timedelta(days=days)
    events = payload.get("upcoming_events")
    if not isinstance(events, list):
        return {}
    result: dict[str, dict[str, object]] = {}
    for item in events:
        if not isinstance(item, dict) or item.get("event_type") != "earnings":
            continue
        try:
            event_date = date.fromisoformat(str(item.get("date")))
        except ValueError:
            continue
        if not start <= event_date <= end:
            continue
        result[str(item.get("id") or item.get("date"))] = item
    return result


def _known_event_ids(payload: dict[str, object]) -> set[str]:
    events = payload.get("upcoming_events")
    if not isinstance(events, list):
        return set()
    return {str(item.get("id")) for item in events if isinstance(item, dict) and item.get("id")}


def _new_earnings(
    current: dict[str, object],
    previous: dict[str, object],
) -> list[UpcomingEarnings]:
    current_earnings = _upcoming_earnings_within(current, days=_EARNINGS_LOOKOUT_DAYS)
    previously_known_ids = _known_event_ids(previous)
    results = []
    for event_id, item in current_earnings.items():
        if event_id in previously_known_ids:
            continue
        symbols = item.get("symbols")
        symbol = str(symbols[0]).upper() if isinstance(symbols, list) and symbols else ""
        results.append(
            UpcomingEarnings(
                symbol=symbol,
                event_date=str(item.get("date", "")),
                title=str(item.get("title", "")),
            )
        )
    return sorted(results, key=lambda earnings: (earnings.event_date, earnings.symbol))
