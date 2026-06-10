from __future__ import annotations

from html import escape


def render_html(payload: dict[str, object]) -> str:
    rows = []
    for row in payload["tickers"]:
        stance = str(row["stance"])
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(str(row["symbol"]))}</td>'
            f'<td><span class="stance stance-{escape(stance)}">{escape(stance)}</span></td>'
            f"<td>{escape(str(row['horizon']))}</td>"
            f'<td class="numeric">{float(row["confidence"]):.2f}</td>'
            f"<td>{escape(str(row['rationale']))}</td>"
            f"<td>{escape('; '.join(row['evidence']))}</td>"
            f"<td>{escape('; '.join(row['risks']))}</td>"
            "</tr>"
        )
    warnings = "".join(
        f"<li>{escape(str(warning))}</li>" for warning in payload.get("warnings", [])
    )
    synthesis = _render_synthesis(payload.get("synthesis"))
    source_summary = _render_source_summary(payload)
    title = escape(str(payload["report_type"]).title())
    report_date = escape(str(payload["report_date"]))
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        '<head><meta charset="utf-8"><title>'
        f"{title} Report"
        "</title>"
        f"{_style()}"
        "</head>\n"
        "<body>\n"
        '<main class="page">\n'
        f"<h1>{title} Report - {report_date}</h1>\n"
        '<div class="table-wrap">\n'
        '<table class="watchlist-table">\n'
        "<thead><tr><th>Symbol</th><th>Stance</th><th>Horizon</th><th>Confidence</th>"
        "<th>Rationale</th><th>Evidence</th><th>Risks</th></tr></thead>\n"
        f"<tbody>{''.join(rows)}</tbody>\n"
        "</table>\n"
        "</div>\n"
        f"{source_summary}"
        f"{synthesis}"
        f'<section class="panel"><h2>Warnings</h2><ul>{warnings}</ul></section>\n'
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _render_synthesis(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    executive_summary = escape(str(value.get("executive_summary", "")))
    key_points = _render_list(value.get("key_points"))
    risk_notes = _render_list(value.get("risk_notes"))
    provider_status = _render_provider_status(value.get("provider"))
    return (
        '<section class="panel synthesis">\n'
        "<h2>Synthesis</h2>\n"
        f"{provider_status}"
        f"<p>{executive_summary}</p>\n"
        "<h3>Key Points</h3>\n"
        f"<ul>{key_points}</ul>\n"
        "<h3>Risk Notes</h3>\n"
        f"<ul>{risk_notes}</ul>\n"
        "</section>\n"
    )


def _render_source_summary(payload: dict[str, object]) -> str:
    providers: set[str] = set()
    for row in payload.get("tickers", []):
        if not isinstance(row, dict):
            continue
        for source in row.get("evidence_sources", []):
            if isinstance(source, dict):
                provider = str(source.get("provider", "")).strip()
                if provider:
                    providers.add(_provider_family(provider))
    if not providers:
        return ""
    return (
        '<section class="panel source-summary">'
        f"<h2>Sources</h2><p>Sources: {escape(', '.join(sorted(providers)))}</p>"
        "</section>\n"
    )


def _provider_family(provider: str) -> str:
    if provider.startswith("rss:"):
        return "rss"
    if provider == "local-fixture":
        return "fixture"
    return provider


def _render_list(value: object) -> str:
    if not isinstance(value, list):
        return ""
    return "".join(f"<li>{escape(str(item))}</li>" for item in value)


def _render_provider_status(value: object) -> str:
    if not isinstance(value, dict):
        return ""
    name = escape(str(value.get("name", "unknown")))
    model = escape(str(value.get("model", "unknown")))
    fallback = value.get("fallback_reason")
    fallback_text = "none" if fallback in {None, ""} else str(fallback)
    return (
        '<div class="provider-status">'
        f"<span>provider: {name}</span>"
        f"<span>model: {model}</span>"
        f"<span>fallback: {escape(fallback_text)}</span>"
        "</div>\n"
    )


def _style() -> str:
    return """
<style>
:root {
  color-scheme: light;
  --bg: #f6f7f9;
  --panel: #ffffff;
  --text: #18212f;
  --muted: #5d6777;
  --line: #d9dee7;
  --head: #eef2f6;
  --buy: #0f7b45;
  --hold: #80620b;
  --sell: #b42318;
  --watch: #365f91;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  font-size: 14px;
  line-height: 1.45;
}
.page {
  width: min(1440px, calc(100vw - 48px));
  margin: 28px auto 40px;
}
h1 {
  margin: 0 0 18px;
  font-size: 26px;
  font-weight: 700;
}
h2 {
  margin: 0 0 12px;
  font-size: 18px;
}
h3 {
  margin: 16px 0 8px;
  font-size: 14px;
  color: var(--muted);
  text-transform: uppercase;
}
.table-wrap {
  overflow-x: auto;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.watchlist-table {
  width: 100%;
  min-width: 1100px;
  border-collapse: collapse;
}
.watchlist-table th {
  background: var(--head);
  color: var(--muted);
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0;
  text-align: left;
  text-transform: uppercase;
}
.watchlist-table th,
.watchlist-table td {
  border-bottom: 1px solid var(--line);
  padding: 10px 12px;
  vertical-align: top;
}
.watchlist-table tbody tr:nth-child(even) {
  background: #fafbfc;
}
.watchlist-table tbody tr:hover {
  background: #f1f5f9;
}
.symbol {
  font-weight: 700;
  white-space: nowrap;
}
.numeric {
  font-variant-numeric: tabular-nums;
  text-align: right;
  white-space: nowrap;
}
.stance {
  display: inline-block;
  min-width: 54px;
  border-radius: 999px;
  padding: 2px 8px;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  text-align: center;
  text-transform: uppercase;
}
.stance-buy { background: var(--buy); }
.stance-hold { background: var(--hold); }
.stance-sell { background: var(--sell); }
.stance-watch { background: var(--watch); }
.panel {
  margin-top: 18px;
  padding: 16px 18px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 8px;
}
.panel p {
  margin: 0;
}
.panel ul {
  margin: 0;
  padding-left: 20px;
}
.panel li + li {
  margin-top: 6px;
}
.provider-status {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-bottom: 12px;
}
.provider-status span {
  display: inline-flex;
  align-items: center;
  min-height: 24px;
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 2px 10px;
  background: #f8fafc;
  color: var(--muted);
  font-size: 12px;
  font-weight: 600;
}
@media (max-width: 760px) {
  .page {
    width: min(100vw - 24px, 1440px);
    margin-top: 18px;
  }
  h1 {
    font-size: 21px;
  }
}
</style>
"""
