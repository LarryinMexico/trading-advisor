from __future__ import annotations

from collections import Counter
from html import escape
from urllib.parse import urlparse

from trading_advisor.analytics.scoring import STRATEGIC_WEIGHTS, TACTICAL_WEIGHTS


def render_email_summary(payload: dict[str, object]) -> str:
    report_type = str(payload.get("report_type", "daily"))
    report_date = str(payload.get("report_date", "unknown-date"))
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    synthesis = _dict(payload.get("investment_synthesis")) or _dict(payload.get("synthesis"))
    market = _dict(payload.get("market_overview"))
    sources = {
        str(source.get("id")): source
        for source in payload.get("source_catalog", [])
        if isinstance(source, dict) and source.get("id")
    }
    label = "美股晨報" if report_type == "daily" else "美股週報"
    title = f"{label} {report_date}"

    return (
        "<!doctype html>\n"
        '<html lang="zh-Hant">\n'
        '<head><meta charset="utf-8">'
        f"<title>{escape(title)}</title>"
        f"{_style()}"
        "</head>\n"
        "<body>\n"
        '<main class="email-page">\n'
        f"<h1>{escape(title)}</h1>\n"
        f'<p class="note">資料截至 {escape(str(payload.get("generated_at", report_date)))}；'
        "內容為研究用途，不包含下單、部位大小或資產配置建議。</p>\n"
        f"{_market_section(market, synthesis, sources)}"
        f"{_drivers_section(synthesis, sources)}"
        f"{_watchlist_view_section(synthesis, sources)}"
        f"{_focus_section(tickers, synthesis, sources)}"
        f"{_weekly_changes_section(tickers) if report_type == 'weekly' else ''}"
        f"{_watchlist_section(tickers, weekly=report_type == 'weekly')}"
        f"{_score_guide_section(weekly=report_type == 'weekly')}"
        f"{_catalyst_section(synthesis, sources)}"
        f"{_risk_section(payload, synthesis, sources)}"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_data_quality_alert(report_date: str, failures: list[str]) -> str:
    clean = [_safe_failure(value) for value in failures if str(value).strip()]
    items = "".join(f"<li>{escape(value)}</li>" for value in dict.fromkeys(clean))
    return (
        '<!doctype html><html lang="zh-Hant"><head><meta charset="utf-8">'
        f"<title>資料品質異常 {escape(report_date)}</title>{_style()}</head><body>"
        '<main class="email-page"><h1>資料品質異常</h1>'
        f'<p class="note">{escape(report_date)} 的投資結論未寄出，避免使用不完整資料。</p>'
        '<section class="panel"><h2>未通過項目</h2>'
        f"<ul>{items or '<li>報告未通過安全檢查。</li>'}</ul>"
        "<p>系統將於下一次排程重新取得資料；如持續失敗，請檢查來源健康狀態。</p>"
        "</section></main></body></html>"
    )


def _market_section(
    market: dict[str, object],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    regime = str(market.get("regime", "neutral"))
    view = _dict(synthesis.get("market_view"))
    benchmarks = _dict(market.get("benchmarks"))
    macro = _dict(market.get("macro"))
    sectors = _dict(market.get("sectors"))
    symbols = ["SPY", "QQQ", "IWM", "TLT"]
    cells = []
    for symbol in symbols:
        metrics = _dict(benchmarks.get(symbol))
        if not metrics:
            continue
        cells.append(
            "<td>"
            f"<strong>{escape(symbol)}</strong><br>"
            f"{_signed_pct(_metric(metrics, 'return_1d', 'return_1d_pct'))}<br>"
            f'<span class="muted">{_number(_metric(metrics, "close", "latest_close"))}</span>'
            "</td>"
        )
    for series_id, label in (("VIXCLS", "VIX"), ("DGS10", "10Y"), ("DGS2", "2Y")):
        values = _dict(macro.get(series_id))
        if not values:
            continue
        cells.append(
            "<td>"
            f"<strong>{label}</strong><br>{_number(values.get('value'))}<br>"
            f'<span class="muted">Δ {_number(values.get("change"))}</span>'
            "</td>"
        )
    leadership = sorted(
        (
            (symbol, float(metrics.get("return_20d", 0)))
            for symbol, metrics in sectors.items()
            if isinstance(metrics, dict)
        ),
        key=lambda item: item[1],
        reverse=True,
    )
    sector_line = ""
    if leadership:
        leaders = "、".join(f"{symbol} {value:+.1f}%" for symbol, value in leadership[:3])
        laggards = "、".join(f"{symbol} {value:+.1f}%" for symbol, value in leadership[-2:])
        sector_line = f'<p class="muted">20 日領先產業：{leaders}；落後產業：{laggards}。</p>'
    regime_change = ""
    if market.get("previous_regime"):
        regime_change = (
            f'<p class="muted">前週環境：{escape(str(market["previous_regime"]))}；'
            f"本週變化：{escape(str(market.get('regime_change', 'changed')))}。</p>"
        )
    committee = [
        ("Macro", view.get("macro_view")),
        ("Quant/Technical", view.get("technical_view")),
        ("Risk Chair", view.get("risk_chair_view")),
    ]
    committee_lines = "".join(
        f"<li><strong>{label}</strong>：{escape(str(text))}</li>"
        for label, text in committee
        if text
    )
    citations = _citation_links(view.get("source_ids"), sources)
    signal_summary = _regime_signal_summary(market)
    return (
        '<section class="panel"><h2>市場環境</h2>'
        f'<p><span class="regime regime-{escape(regime)}">{escape(regime.upper())}</span> '
        f"{signal_summary}；訊號一致性 {_percent(market.get('agreement'))}。</p>"
        '<h3 class="committee-title">市場投資委員會</h3>'
        f'<ul class="committee-list">{committee_lines or "<li>市場觀點資料不足。</li>"}</ul>'
        f"{citations}"
        + (f'<table class="market-strip"><tr>{"".join(cells)}</tr></table>' if cells else "")
        + sector_line
        + regime_change
        + "</section>"
    )


def _drivers_section(
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    drivers = [item for item in synthesis.get("market_drivers", []) if isinstance(item, dict)][:3]
    if not drivers:
        content = "<p>無法確認昨夜漲跌原因。</p>"
    else:
        lines = []
        labels = {"confirmed": "已確認", "likely": "可能", "unknown": "無法確認"}
        for item in drivers:
            causality = labels.get(str(item.get("causality")), "無法確認")
            lines.append(
                f"<li><strong>{escape(causality)}</strong>：{escape(str(item.get('claim', '')))}"
                f"{_citation_links(item.get('source_ids'), sources)}</li>"
            )
        content = f"<ol>{''.join(lines)}</ol>"
    return f'<section class="panel"><h2>昨夜漲跌與市場驅動</h2>{content}</section>'


def _watchlist_view_section(
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    view = _dict(synthesis.get("watchlist_view"))
    if not view:
        return (
            '<section class="panel"><h2>觀察清單總覽</h2>'
            "<p>目前沒有足夠證據形成整體觀察清單判斷。</p></section>"
        )
    level_labels = {"low": "低", "medium": "中", "high": "高"}
    risk_level = level_labels.get(str(view.get("risk_level")), "待確認")
    return (
        '<section class="panel"><h2>觀察清單總覽</h2>'
        f"<p><strong>整體風險：{risk_level}</strong> "
        f"{escape(str(view.get('summary', '')))}"
        f"{_citation_links(view.get('source_ids'), sources)}</p></section>"
    )


def _focus_section(
    tickers: list[dict[str, object]],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    by_symbol = {str(row.get("symbol")): row for row in tickers}
    focus = [item for item in synthesis.get("focus_tickers", []) if isinstance(item, dict)][:3]
    if not focus:
        return (
            '<section class="panel"><h2>重點標的委員會</h2>'
            "<p>目前沒有足夠證據形成重點標的。</p></section>"
        )
    cards = []
    role_labels = {
        "technical": "Technical",
        "fundamental": "Fundamental",
        "news_event": "News/Event",
    }
    for item in focus:
        symbol = str(item.get("symbol", ""))
        quant = _effective_quant_stance(by_symbol.get(symbol, {}))
        ai = str(item.get("ai_stance", "watch"))
        alignment = "一致" if quant == ai else "分歧"
        lines = []
        views_by_role = {
            str(view.get("role")): view
            for view in item.get("analyst_views", [])
            if isinstance(view, dict)
        }
        role_views = [(label, views_by_role.get(role)) for role, label in role_labels.items()]
        role_views.extend(
            (label, _dict(item.get(field)))
            for field, label in (("bull_case", "Bull"), ("bear_case", "Bear"))
        )
        supported_roles = sum(_role_is_supported(view) for _, view in role_views)
        for label, view in role_views:
            lines.append(_role_line(label, view, sources))
        chair = _dict(item.get("risk_chair"))
        chair_supported = isinstance(chair.get("source_ids"), list) and bool(chair["source_ids"])
        supported_count = supported_roles + (1 if chair_supported else 0)
        support_note = f"角色支撐 {supported_count}/6"
        if ai != "watch" and supported_count <= 1:
            support_note += "，AI 證據偏弱"
        lines.append(
            f"<li><strong>Risk Chair</strong>：{escape(str(chair.get('conclusion', '待確認')))} "
            f'<span class="muted">Quant {escape(quant)} / AI {escape(ai)}，{alignment}；'
            f"{escape(support_note)}</span>"
            f"{_citation_links(chair.get('source_ids'), sources)}</li>"
        )
        unknown = str(chair.get("unresolved_unknown", "")).strip()
        if unknown:
            lines.append(f'<li class="muted"><strong>未解問題</strong>：{escape(unknown)}</li>')
        cards.append(
            '<article class="focus-card">'
            f"<h3>{escape(symbol)}</h3><ul>{''.join(lines)}</ul>"
            "</article>"
        )
    return f'<section class="panel"><h2>重點標的委員會</h2>{"".join(cards)}</section>'


def _role_line(
    label: str,
    view: dict[str, object] | None,
    sources: dict[str, dict[str, object]],
) -> str:
    view = view or {}
    if view.get("status") == "supported":
        return (
            f"<li><strong>{escape(label)}</strong>：{escape(str(view.get('view', '')))}"
            f"{_citation_links(view.get('source_ids'), sources)}</li>"
        )
    text = str(view.get("view") or "證據不足，暫不形成此角色判斷。").strip()
    if not text:
        text = "證據不足，暫不形成此角色判斷。"
    if not text.startswith("證據不足"):
        text = f"證據不足：{text}"
    return f'<li class="muted"><strong>{escape(label)}</strong>：{escape(text)}</li>'


def _role_is_supported(view: dict[str, object] | None) -> bool:
    return (
        isinstance(view, dict)
        and view.get("status") == "supported"
        and isinstance(view.get("source_ids"), list)
        and bool(view["source_ids"])
    )


def _score_guide_section(*, weekly: bool) -> str:
    labels = {
        "trend": "趨勢",
        "relative_strength": "相對強弱",
        "momentum": "動能",
        "volume_volatility": "量價／波動",
        "events": "事件",
        "regime": "市場環境",
        "growth": "成長",
        "profitability_cashflow": "獲利／現金流",
        "balance_sheet": "資產負債表",
        "valuation": "估值",
        "catalysts": "催化劑",
        "medium_trend": "中期趨勢",
        "macro": "Macro",
    }
    weights = STRATEGIC_WEIGHTS if weekly else TACTICAL_WEIGHTS
    formula = " + ".join(f"{labels[name]} {weight:.0%}" for name, weight in weights.items())
    return (
        '<section class="panel"><h2>分數怎麼看</h2>'
        f"<p>{escape(formula)}</p>"
        '<p class="muted">分數 ≥ 25 為 Buy，≤ -25 為 Sell，其餘為 Watch；'
        "資料覆蓋率低於 75% 強制 Watch。資料／訊號品質不是勝率或上漲機率。</p>"
        "</section>"
    )


def _watchlist_section(
    tickers: list[dict[str, object]],
    *,
    weekly: bool,
) -> str:
    rows = []
    for row in tickers:
        metrics = _dict(row.get("market_metrics"))
        comparison = ""
        stance_value = escape(_effective_quant_stance(row))
        if weekly:
            comparison = (
                f"<td>{escape(str(row.get('previous_stance') or 'new'))}</td>"
                f"<td>{escape(str(row.get('stance_change', 'new')))}</td>"
            )
        else:
            strategic = escape(str(row.get("latest_weekly_stance") or "尚無週報"))
            stance_value = f"{stance_value} / {strategic}"
        score_details = _score_driver_summary(row, weekly=weekly)
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(str(row.get("symbol", "")))}</td>'
            f"<td>{stance_value}</td>"
            f"{comparison}"
            f'<td class="numeric">{_number(row.get("score"))}{score_details}</td>'
            f'<td class="numeric">{_percent(row.get("confidence"))}</td>'
            '<td class="numeric">'
            f"{_signed_pct(_metric(metrics, 'return_1d', 'return_1d_pct'))}</td>"
            '<td class="numeric">'
            f"{_signed_pct(_metric(metrics, 'return_20d', 'return_20d_pct'))}</td>"
            "</tr>"
        )
    weekly_headers = "<th>前次</th><th>變化</th>" if weekly else ""
    stance_header = "Quant" if weekly else "Tactical / Strategic"
    return (
        '<section class="panel"><h2>完整觀察清單</h2><table class="digest-table">'
        f"<thead><tr><th>標的</th><th>{stance_header}</th>{weekly_headers}"
        "<th>分數與主因</th><th>資料／訊號品質</th><th>1D</th><th>20D</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></section>"
    )


def _weekly_changes_section(tickers: list[dict[str, object]]) -> str:
    changed = [
        row
        for row in tickers
        if row.get("stance_change") not in {None, "new", "unchanged"}
        or row.get("fundamental_changes")
    ]
    if not changed:
        return (
            '<section class="panel"><h2>本週判斷與基本面變化</h2>'
            "<p>相較前週，未發現已驗證的重大變化。</p></section>"
        )
    rows = []
    for row in changed[:10]:
        changes = _dict(row.get("fundamental_changes"))
        detail = "、".join(f"{key} {float(value):+.2f}" for key, value in changes.items())
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(str(row.get("symbol", "")))}</td>'
            f"<td>{escape(str(row.get('stance_change', 'unchanged')))}</td>"
            f"<td>{_number(row.get('score_change'))}</td>"
            f"<td>{escape(detail or '無可比較的基本面變化')}</td>"
            "</tr>"
        )
    return (
        '<section class="panel"><h2>本週判斷與基本面變化</h2>'
        '<table class="digest-table"><thead><tr><th>標的</th><th>Stance</th>'
        "<th>分數變化</th><th>基本面／估值變化</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></section>"
    )


def _catalyst_section(
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    catalysts = [item for item in synthesis.get("catalysts", []) if isinstance(item, dict)]
    if not catalysts:
        return (
            '<section class="panel"><h2>今日與未來七日事件</h2>'
            "<p>目前沒有已驗證的近期事件。</p></section>"
        )
    lines = [
        f"<li><strong>{escape(str(item.get('date', '待確認')))}</strong> "
        f"{escape(str(item.get('title', '')))} "
        f"{escape(', '.join(str(symbol) for symbol in item.get('symbols', [])))}"
        f"{_citation_links(item.get('source_ids'), sources)}</li>"
        for item in catalysts
    ]
    return f'<section class="panel"><h2>今日與未來七日事件</h2><ul>{"".join(lines)}</ul></section>'


def _risk_section(
    payload: dict[str, object],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    risks = [item for item in synthesis.get("risk_summary", []) if isinstance(item, dict)]
    lines = [
        f"<li><strong>{escape(str(item.get('severity', 'medium')))}</strong>："
        f"{escape(str(item.get('risk', '')))}"
        f"{_citation_links(item.get('source_ids'), sources)}</li>"
        for item in risks
    ]
    warnings = [
        _safe_failure(str(value)) for value in payload.get("warnings", []) if str(value).strip()
    ]
    lines.extend(f"<li>{escape(value)}</li>" for value in dict.fromkeys(warnings))
    provider = _dict(synthesis.get("provider"))
    status = (
        f"Groq {escape(str(provider.get('model', 'unknown')))}；"
        f"fallback={'none' if provider.get('fallback_reason') in {None, ''} else 'blocked'}。"
    )
    return (
        '<section class="panel warnings"><h2>風險與資料品質</h2>'
        f"<ul>{''.join(lines) or '<li>未發現額外警示。</li>'}</ul>"
        f'<p class="muted">{status}</p></section>'
    )


def _citation_links(value: object, sources: dict[str, dict[str, object]]) -> str:
    if not isinstance(value, list):
        return ""
    links = []
    for source_id in value:
        source = sources.get(str(source_id))
        if source is None:
            continue
        url = str(source.get("url") or "")
        if not _safe_http_url(url):
            continue
        links.append(
            f'<a href="{escape(url, quote=True)}">{escape(str(source.get("provider", "來源")))}</a>'
        )
    return f' <span class="citations">[{" · ".join(links)}]</span>' if links else ""


def _safe_http_url(value: str) -> bool:
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _dict(value: object) -> dict[str, object]:
    return value if isinstance(value, dict) else {}


def _metric(metrics: dict[str, object], primary: str, fallback: str) -> object:
    return metrics.get(primary, metrics.get(fallback))


def _effective_quant_stance(row: dict[str, object]) -> str:
    return str(row.get("quant_stance", row.get("stance", "watch")))


def _regime_signal_summary(market: dict[str, object]) -> str:
    signals = market.get("signals")
    if not isinstance(signals, dict):
        return f"市場環境分數 {_number(market.get('score'))}"
    available = [value for value in signals.values() if isinstance(value, int | float)]
    positive = sum(value > 0 for value in available)
    negative = sum(value < 0 for value in available)
    direction = "偏多" if positive >= negative else "偏空"
    count = max(positive, negative)
    return f"{len(available)} 項中 {count} 項{direction}"


def _score_driver_summary(row: dict[str, object], *, weekly: bool) -> str:
    key = "strategic_score_dimensions" if weekly else "score_dimensions"
    dimensions = row.get(key)
    if not isinstance(dimensions, dict):
        return ""
    weights = STRATEGIC_WEIGHTS if weekly else TACTICAL_WEIGHTS
    contributions = [
        (name, float(value) * weights[name])
        for name, value in dimensions.items()
        if name in weights and isinstance(value, int | float) and value
    ]
    positive = sorted((item for item in contributions if item[1] > 0), key=lambda item: -item[1])
    negative = sorted((item for item in contributions if item[1] < 0), key=lambda item: item[1])
    parts = [
        *(f"+{name} {value:.1f}" for name, value in positive[:2]),
        *(f"{name} {value:.1f}" for name, value in negative[:2]),
    ]
    return f'<br><span class="muted">{" / ".join(parts)}</span>' if parts else ""


def _number(value: object) -> str:
    return f"{float(value):,.2f}" if isinstance(value, int | float) else "-"


def _percent(value: object) -> str:
    return f"{float(value) * 100:.0f}%" if isinstance(value, int | float) else "-"


def _signed_pct(value: object) -> str:
    return f"{float(value):+.2f}%" if isinstance(value, int | float) else "-"


def _safe_failure(value: str) -> str:
    compact = " ".join(value.split())
    blocked = ("404", "traceback", "stack trace", "http error", "exception", "provider url")
    if any(marker in compact.lower() for marker in blocked):
        return "部分資料來源暫時無法取得。"
    return compact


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
.muted {
  color: #5d6777;
  font-size: 12px;
}
.citations a {
  color: #245a9b;
  text-decoration: underline;
}
.regime {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 4px;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
}
.regime-risk-on { background: #0f7b45; }
.regime-neutral { background: #80620b; }
.regime-risk-off { background: #b42318; }
.panel {
  margin-top: 14px;
  padding: 14px 16px;
  background: #ffffff;
  border: 1px solid #d9dee7;
  border-radius: 8px;
}
.market-strip {
  width: 100%;
  border-collapse: collapse;
  table-layout: fixed;
}
.market-strip td {
  border: 1px solid #d9dee7;
  padding: 8px;
  text-align: center;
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
