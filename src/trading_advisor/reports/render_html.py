from __future__ import annotations

from html import escape


def render_html(payload: dict[str, object]) -> str:
    rows = []
    for row in payload["tickers"]:
        rows.append(
            "<tr>"
            f"<td>{escape(str(row['symbol']))}</td>"
            f"<td>{escape(str(row['stance']))}</td>"
            f"<td>{escape(str(row['horizon']))}</td>"
            f"<td>{float(row['confidence']):.2f}</td>"
            f"<td>{escape(str(row['rationale']))}</td>"
            f"<td>{escape('; '.join(row['evidence']))}</td>"
            f"<td>{escape('; '.join(row['risks']))}</td>"
            "</tr>"
        )
    warnings = "".join(
        f"<li>{escape(str(warning))}</li>" for warning in payload.get("warnings", [])
    )
    synthesis = _render_synthesis(payload.get("synthesis"))
    title = escape(str(payload["report_type"]).title())
    report_date = escape(str(payload["report_date"]))
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        '<head><meta charset="utf-8"><title>'
        f"{title} Report"
        "</title></head>\n"
        "<body>\n"
        f"<h1>{title} Report - {report_date}</h1>\n"
        "<table>\n"
        "<thead><tr><th>Symbol</th><th>Stance</th><th>Horizon</th><th>Confidence</th>"
        "<th>Rationale</th><th>Evidence</th><th>Risks</th></tr></thead>\n"
        f"<tbody>{''.join(rows)}</tbody>\n"
        "</table>\n"
        f"{synthesis}"
        f"<h2>Warnings</h2><ul>{warnings}</ul>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_synthesis(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    executive_summary = escape(str(value.get("executive_summary", "")))
    key_points = _render_list(value.get("key_points"))
    risk_notes = _render_list(value.get("risk_notes"))
    return (
        "<h2>Synthesis</h2>\n"
        f"<p>{executive_summary}</p>\n"
        "<h3>Key Points</h3>\n"
        f"<ul>{key_points}</ul>\n"
        "<h3>Risk Notes</h3>\n"
        f"<ul>{risk_notes}</ul>\n"
    )


def _render_list(value: object) -> str:
    if not isinstance(value, list):
        return ""
    return "".join(f"<li>{escape(str(item))}</li>" for item in value)
