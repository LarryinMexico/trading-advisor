from __future__ import annotations

from collections import Counter
from html import escape


def render_email_summary(payload: dict[str, object]) -> str:
    report_type = str(payload.get("report_type", "report")).title()
    report_date = str(payload.get("report_date", "unknown-date"))
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    synthesis = payload.get("synthesis") if isinstance(payload.get("synthesis"), dict) else {}
    provider = synthesis.get("provider", {}) if isinstance(synthesis, dict) else {}

    title = f"{report_type} Report - {report_date}"
    stance_counts = Counter(str(row.get("stance", "unknown")) for row in tickers)
    providers = _source_families(tickers)
    warnings = [str(warning) for warning in payload.get("warnings", []) if str(warning).strip()]

    comparison_header = ""
    if payload.get("report_type") == "weekly":
        comparison_header = "<th>Prev</th><th>Change</th>"
    rows_html = "".join(_ticker_row(row, include_weekly=bool(comparison_header)) for row in tickers)
    warnings_html = _limited_list(warnings, limit=5)

    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        '<head><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        f"{_style()}"
        "</head>\n"
        "<body>\n"
        '<main class="email-page">\n'
        f"<h1>{escape(title)}</h1>\n"
        '<p class="note">Concise email digest. Full evidence is attached as HTML and JSON.</p>\n'
        '<section class="panel">\n'
        "<h2>Snapshot</h2>\n"
        f"<p>{_snapshot_line(tickers, stance_counts, providers, provider)}</p>\n"
        "</section>\n"
        f"{_synthesis_block(synthesis)}"
        '<section class="panel">\n'
        "<h2>Watchlist</h2>\n"
        '<table class="digest-table">\n'
        f"<thead><tr><th>Symbol</th><th>Stance</th>{comparison_header}"
        "<th>Conf.</th><th>Short Rationale</th></tr></thead>\n"
        f"<tbody>{rows_html}</tbody>\n"
        "</table>\n"
        "</section>\n"
        '<section class="panel warnings">\n'
        "<h2>Warnings</h2>\n"
        f"{warnings_html}"
        "</section>\n"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _ticker_row(row: dict[str, object], *, include_weekly: bool) -> str:
    stance = str(row.get("stance", "watch"))
    comparison = ""
    if include_weekly:
        comparison = (
            f"<td>{escape(str(row.get('previous_stance') or '-'))}</td>"
            f"<td>{escape(str(row.get('stance_change', 'new')))}</td>"
        )
    rationale = _truncate(str(row.get("rationale", "")), limit=170)
    confidence = _format_confidence(row.get("confidence"))
    return (
        "<tr>"
        f'<td class="symbol">{escape(str(row.get("symbol", "")))}</td>'
        f'<td><span class="stance stance-{escape(stance)}">{escape(stance)}</span></td>'
        f"{comparison}"
        f'<td class="numeric">{confidence}</td>'
        f"<td>{escape(rationale)}</td>"
        "</tr>\n"
    )


def _synthesis_block(synthesis: object) -> str:
    if not isinstance(synthesis, dict):
        return ""
    summary = _truncate(str(synthesis.get("executive_summary", "")), limit=700)
    key_points = _limited_list([str(item) for item in synthesis.get("key_points", [])], limit=4)
    risk_notes = _limited_list([str(item) for item in synthesis.get("risk_notes", [])], limit=3)
    return (
        '<section class="panel">\n'
        "<h2>Synthesis</h2>\n"
        f"<p>{escape(summary)}</p>\n"
        '<div class="columns">\n'
        f"<div><h3>Key Points</h3>{key_points}</div>\n"
        f"<div><h3>Risks</h3>{risk_notes}</div>\n"
        "</div>\n"
        "</section>\n"
    )


def _limited_list(items: list[str], *, limit: int) -> str:
    clean = [item for item in items if item.strip()]
    if not clean:
        return "<p>None.</p>"
    visible = clean[:limit]
    lines = "".join(f"<li>{escape(_truncate(item, limit=180))}</li>" for item in visible)
    remaining = len(clean) - len(visible)
    if remaining > 0:
        lines += f"<li>{remaining} more item(s) in the attached full report.</li>"
    return f"<ul>{lines}</ul>"


def _snapshot_line(
    tickers: list[dict[str, object]],
    stance_counts: Counter[str],
    providers: list[str],
    provider: object,
) -> str:
    provider_text = ""
    if isinstance(provider, dict):
        fallback = provider.get("fallback_reason")
        fallback_text = "none" if fallback in {None, ""} else str(fallback)
        provider_text = (
            f"LLM: {provider.get('name', 'unknown')} / "
            f"{provider.get('model', 'unknown')} / fallback={fallback_text}"
        )
    stance_text = ", ".join(f"{stance}: {count}" for stance, count in sorted(stance_counts.items()))
    source_text = ", ".join(providers) if providers else "none"
    return escape(
        f"Rows: {len(tickers)} | Stances: {stance_text} | Sources: {source_text} | {provider_text}"
    )


def _source_families(tickers: list[dict[str, object]]) -> list[str]:
    providers: set[str] = set()
    for row in tickers:
        for source in row.get("evidence_sources", []):
            if not isinstance(source, dict):
                continue
            provider = str(source.get("provider", "")).strip()
            if provider:
                providers.add(_provider_family(provider))
    return sorted(providers)


def _provider_family(provider: str) -> str:
    if provider.startswith("rss:"):
        return "rss"
    if provider == "local-fixture":
        return "fixture"
    return provider


def _format_confidence(value: object) -> str:
    if isinstance(value, int | float):
        return f"{float(value):.2f}"
    return "-"


def _truncate(value: str, *, limit: int) -> str:
    compact = " ".join(value.split())
    if len(compact) <= limit:
        return compact
    return compact[: limit - 1].rstrip() + "..."


def _style() -> str:
    return """
<style>
body {
  margin: 0;
  background: #f6f7f9;
  color: #18212f;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
  font-size: 14px;
  line-height: 1.45;
}
.email-page {
  max-width: 960px;
  margin: 24px auto;
  padding: 0 16px;
}
h1 {
  margin: 0 0 6px;
  font-size: 24px;
}
h2 {
  margin: 0 0 10px;
  font-size: 17px;
}
h3 {
  margin: 10px 0 6px;
  color: #5d6777;
  font-size: 12px;
  text-transform: uppercase;
}
.note {
  margin: 0 0 14px;
  color: #5d6777;
}
.panel {
  margin-top: 14px;
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #d9dee7;
  border-radius: 8px;
}
.columns {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.digest-table {
  width: 100%;
  border-collapse: collapse;
}
.digest-table th,
.digest-table td {
  border-bottom: 1px solid #d9dee7;
  padding: 8px 10px;
  text-align: left;
  vertical-align: top;
}
.digest-table th {
  background: #eef2f6;
  color: #5d6777;
  font-size: 12px;
  text-transform: uppercase;
}
.symbol {
  font-weight: 700;
  white-space: nowrap;
}
.numeric {
  text-align: right;
  white-space: nowrap;
}
.stance {
  display: inline-block;
  min-width: 52px;
  border-radius: 999px;
  padding: 2px 8px;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  text-align: center;
  text-transform: uppercase;
}
.stance-buy { background: #0f7b45; }
.stance-hold { background: #80620b; }
.stance-sell { background: #b42318; }
.stance-watch { background: #365f91; }
ul {
  margin: 0;
  padding-left: 20px;
}
li + li {
  margin-top: 4px;
}
@media (max-width: 720px) {
  .columns {
    grid-template-columns: 1fr;
  }
}
</style>
"""
