from __future__ import annotations


def render_markdown(payload: dict[str, object]) -> str:
    lines = [
        f"# {str(payload['report_type']).title()} Report - {payload['report_date']}",
        "",
        "## Watchlist",
        "",
        "| Symbol | Stance | Horizon | Confidence | Rationale | Evidence | Risks |",
        "| --- | --- | --- | ---: | --- | --- | --- |",
    ]
    for row in payload["tickers"]:
        row_template = (
            "| {symbol} | {stance} | {horizon} | {confidence:.2f} | "
            "{rationale} | {evidence} | {risks} |"
        )
        lines.append(
            row_template.format(
                symbol=_cell(row["symbol"]),
                stance=_cell(row["stance"]),
                horizon=_cell(row["horizon"]),
                confidence=float(row["confidence"]),
                rationale=_cell(row["rationale"]),
                evidence=_cell("; ".join(row["evidence"])),
                risks=_cell("; ".join(row["risks"])),
            )
        )
    warnings = payload.get("warnings", [])
    if warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {_cell(warning)}" for warning in warnings)
    lines.append("")
    return "\n".join(lines)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")
