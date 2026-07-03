from __future__ import annotations


def render_markdown(payload: dict[str, object]) -> str:
    lines = [
        f"# {str(payload['report_type']).title()} Report - {payload['report_date']}",
        "",
        "## Watchlist",
        "",
        "| Symbol | Stance | Horizon | Signal Quality | Rationale | Evidence | Risks |",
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
    synthesis = payload.get("synthesis")
    if isinstance(synthesis, dict):
        lines.extend(["", "## Synthesis", ""])
        lines.append(_cell(synthesis.get("executive_summary", "")))
        key_points = synthesis.get("key_points", [])
        if isinstance(key_points, list) and key_points:
            lines.extend(["", "### Key Points", ""])
            lines.extend(f"- {_cell(point)}" for point in key_points)
        risk_notes = synthesis.get("risk_notes", [])
        if isinstance(risk_notes, list) and risk_notes:
            lines.extend(["", "### Risk Notes", ""])
            lines.extend(f"- {_cell(note)}" for note in risk_notes)
    warnings = payload.get("warnings", [])
    if warnings:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {_cell(warning)}" for warning in warnings)
    lines.append("")
    return "\n".join(lines)


def _cell(value: object) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")
