from __future__ import annotations

STANCE_RANK = {
    "sell": 0,
    "watch": 1,
    "hold": 2,
    "buy": 3,
}


def add_weekly_comparison(
    payload: dict[str, object],
    *,
    previous_payload: dict[str, object] | None,
) -> None:
    previous_by_symbol = _stances_by_symbol(previous_payload)
    rows = payload.get("tickers", [])
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", ""))
        current_stance = str(row.get("stance", ""))
        previous_stance = previous_by_symbol.get(symbol)
        row["previous_stance"] = previous_stance
        row["stance_change"] = _stance_change(previous_stance, current_stance)


def _stances_by_symbol(payload: dict[str, object] | None) -> dict[str, str]:
    if payload is None:
        return {}
    rows = payload.get("tickers", [])
    if not isinstance(rows, list):
        return {}
    return {
        str(row["symbol"]): str(row["stance"])
        for row in rows
        if isinstance(row, dict) and "symbol" in row and "stance" in row
    }


def _stance_change(previous: str | None, current: str) -> str:
    if previous is None:
        return "new"
    if previous == current:
        return "unchanged"
    previous_rank = STANCE_RANK.get(previous)
    current_rank = STANCE_RANK.get(current)
    if previous_rank is None or current_rank is None:
        return "changed"
    return "upgraded" if current_rank > previous_rank else "downgraded"
