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
    previous_by_symbol = _rows_by_symbol(previous_payload)
    rows = payload.get("tickers", [])
    if not isinstance(rows, list):
        return
    for row in rows:
        if not isinstance(row, dict):
            continue
        symbol = str(row.get("symbol", ""))
        current_stance = str(row.get("stance", ""))
        previous_row = previous_by_symbol.get(symbol, {})
        previous_stance = str(previous_row.get("stance")) if previous_row else None
        row["previous_stance"] = previous_stance
        row["stance_change"] = _stance_change(previous_stance, current_stance)
        row["previous_score"] = previous_row.get("score")
        row["score_change"] = _numeric_change(row.get("score"), previous_row.get("score"))
        row["fundamental_changes"] = _fundamental_changes(
            row.get("fundamentals"),
            previous_row.get("fundamentals"),
        )

    market = payload.get("market_overview")
    previous_market = previous_payload.get("market_overview") if previous_payload else None
    if isinstance(market, dict):
        previous_regime = (
            str(previous_market.get("regime")) if isinstance(previous_market, dict) else None
        )
        market["previous_regime"] = previous_regime
        market["regime_change"] = (
            "new"
            if previous_regime is None
            else "unchanged"
            if previous_regime == market.get("regime")
            else "changed"
        )


def _rows_by_symbol(payload: dict[str, object] | None) -> dict[str, dict[str, object]]:
    if payload is None:
        return {}
    rows = payload.get("tickers", [])
    if not isinstance(rows, list):
        return {}
    return {str(row["symbol"]): row for row in rows if isinstance(row, dict) and "symbol" in row}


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


def _numeric_change(current: object, previous: object) -> float | None:
    if not isinstance(current, int | float) or not isinstance(previous, int | float):
        return None
    return round(float(current) - float(previous), 4)


def _fundamental_changes(current: object, previous: object) -> dict[str, float]:
    if not isinstance(current, dict) or not isinstance(previous, dict):
        return {}
    tracked = (
        "revenue_yoy_pct",
        "eps_yoy_pct",
        "gross_margin_pct",
        "operating_margin_pct",
        "price_to_sales",
        "price_to_earnings",
        "free_cash_flow_yield_pct",
    )
    return {
        key: change
        for key in tracked
        if (change := _numeric_change(current.get(key), previous.get(key))) is not None
        and change != 0
    }
