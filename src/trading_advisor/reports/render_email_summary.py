from __future__ import annotations

from collections import Counter
from datetime import date, datetime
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
        f"{_data_scope_note(payload, market, tickers)}\n"
        f"{_synthesis_status_note(synthesis)}"
        f"{_calibration_section(payload)}"
        f"{_market_section(market, synthesis, sources)}"
        f"{_drivers_section(synthesis, sources)}"
        f"{_watchlist_view_section(synthesis, sources)}"
        f"{_focus_section(tickers, synthesis, sources)}"
        f"{_key_observations_section(tickers, weekly=report_type == 'weekly')}"
        f"{_weekly_changes_section(tickers) if report_type == 'weekly' else ''}"
        f"{_watchlist_section(tickers, weekly=report_type == 'weekly')}"
        f"{_score_guide_section(weekly=report_type == 'weekly')}"
        f"{_catalyst_section(payload, synthesis, sources)}"
        f"{_risk_section(payload, synthesis, sources)}"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _data_scope_note(
    payload: dict[str, object],
    market: dict[str, object],
    tickers: list[dict[str, object]],
) -> str:
    generated_at = str(payload.get("generated_at", payload.get("report_date", "unknown-date")))
    market_as_of = _latest_market_date(market, tickers)
    macro_as_of = _latest_macro_date(market)
    return (
        '<p class="note">'
        f"報告生成 {escape(generated_at)}；"
        f"行情截至 {escape(market_as_of or '待確認')} 已完成交易日收盤；"
        f"宏觀最新資料至 {escape(macro_as_of or '待確認')}；"
        "不含盤前與盤中即時報價；"
        "內容為研究用途，不包含下單、部位大小或資產配置建議。</p>"
    )


def _calibration_section(payload: dict[str, object]) -> str:
    calibration = _dict(payload.get("calibration"))
    status = str(calibration.get("status") or payload.get("quant_calibration_status") or "").strip()
    if not status:
        return ""
    model = str(calibration.get("model_version") or "deterministic-quant-v1")
    labels = {
        "validated": "校準通過",
        "failed": "校準失敗",
        "insufficient": "樣本不足",
        "unvalidated": "尚未校準",
    }
    label = labels.get(status, status)
    if status == "validated":
        note = "Buy/Sell/Watch 可依目前校準狀態正常顯示。"
    elif status == "failed":
        note = "歷史樣本尚未證明穩定預測力，正式 stance 保持 Watch；分數只作偏強、偏弱或中性觀察。"
    elif status == "insufficient":
        note = "歷史樣本不足，Buy/Sell 僅作規則訊號，不代表已驗證預測力。"
    else:
        note = "尚未載入有效校準 manifest，Buy/Sell 僅作規則訊號，不代表已驗證預測力。"
    return (
        f'<section class="panel calibration calibration-{escape(status)}">'
        "<h2>信號校準</h2>"
        f"<p><strong>{escape(label)}</strong>：{escape(model)}。{escape(note)}</p>"
        "</section>"
    )


def _synthesis_status_note(synthesis: dict[str, object]) -> str:
    provider = _dict(synthesis.get("provider"))
    if provider.get("fallback_reason") in {None, ""}:
        return ""
    return (
        '<section class="panel synthesis-degraded"><h2>AI 委員會本次不可用</h2>'
        "<p>本次模型輸出未通過證據檢核；以下僅呈現已驗證資料、確定性市場摘要、"
        "量化分數與研究觀察條件，不包含 AI 二階觀點。</p></section>"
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
            f"{_signed_pct_html(_metric(metrics, 'return_1d', 'return_1d_pct'))}<br>"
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
            f'<span class="muted">Δ {_number(values.get("change"))}<br>'
            f"{escape(str(values.get('date') or '日期待確認'))}</span>"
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
    fallback = _is_synthesis_fallback(synthesis)
    committee = _deterministic_market_committee(market, view, fallback=fallback)
    committee_lines = "".join(
        f"<li><strong>{label}</strong>：{escape(str(text))}</li>"
        for label, text in committee
        if text
    )
    citations = _citation_links(view.get("source_ids"), sources)
    signal_summary = _regime_signal_summary(market)
    component_detail = _regime_component_detail(market)
    uneven_line = _uneven_risk_line(market)
    return (
        '<section class="panel"><h2>市場環境</h2>'
        f'<p><span class="regime regime-{escape(regime)}">{escape(regime.upper())}</span> '
        f"{signal_summary}；訊號一致性 {_percent(market.get('agreement'))}。</p>"
        + (f'<p class="muted">{escape(component_detail)}</p>' if component_detail else "")
        + (f'<p class="muted">{escape(uneven_line)}</p>' if uneven_line else "")
        + (
            '<p class="muted">本段使用已完成交易日日線收盤與宏觀資料，不含盤前與盤中即時報價。</p>'
            if regime != "unknown"
            else ""
        )
        + (
            '<h3 class="committee-title">確定性市場摘要</h3>'
            if fallback
            else '<h3 class="committee-title">市場投資委員會</h3>'
        )
        + f'<ul class="committee-list">{committee_lines or "<li>市場觀點資料不足。</li>"}</ul>'
        f"{citations}"
        + (f'<table class="market-strip"><tr>{"".join(cells)}</tr></table>' if cells else "")
        + sector_line
        + regime_change
        + "</section>"
    )


def _deterministic_market_committee(
    market: dict[str, object],
    view: dict[str, object],
    *,
    fallback: bool,
) -> list[tuple[str, str]]:
    macro = _dict(market.get("macro"))
    benchmarks = _dict(market.get("benchmarks"))
    macro_parts = []
    for series_id, label in (("DGS10", "10Y"), ("DGS2", "2Y"), ("VIXCLS", "VIX")):
        values = _dict(macro.get(series_id))
        if values.get("value") is None:
            continue
        part = f"{label} {_number(values.get('value'))}（{values.get('date') or '日期待確認'}）"
        if values.get("change") is not None:
            part += f"（Δ {_signed_number(values.get('change'))}）"
        macro_parts.append(part)
    technical_parts = []
    for symbol in ("SPY", "QQQ"):
        metrics = _dict(benchmarks.get(symbol))
        value = _metric(metrics, "return_20d", "return_20d_pct")
        if isinstance(value, int | float):
            technical_parts.append(f"{symbol} 20日報酬 {_signed_pct(value)}")
    risk_parts = []
    component_detail = _regime_component_detail(market).rstrip("。")
    if component_detail:
        risk_parts.append(component_detail)
    if view.get("regime"):
        risk_parts.append(f"AI 二階觀點環境標記 {view.get('regime')}")
    return [
        ("Macro", "；".join(macro_parts) if macro_parts else "宏觀數值資料不足。"),
        (
            "Quant/Technical",
            "；".join(technical_parts) if technical_parts else "技術數值資料不足。",
        ),
        (
            "風險摘要" if fallback else "Risk Chair",
            "；".join(risk_parts) if risk_parts else "風險結論依上方市場訊號與資料品質判讀。",
        ),
    ]


def _drivers_section(
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    drivers = [item for item in synthesis.get("market_drivers", []) if isinstance(item, dict)][:3]
    if not drivers:
        content = "<p>無法確認上一交易日主要驅動。</p>"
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
    return f'<section class="panel"><h2>上一交易日與市場驅動</h2>{content}</section>'


def _watchlist_view_section(
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    view = _dict(synthesis.get("watchlist_view"))
    if not view:
        if _is_synthesis_fallback(synthesis):
            return (
                '<section class="panel"><h2>觀察清單總覽</h2>'
                "<p>AI 本次未產生觀察清單總覽；請僅參考下方確定性量化資料。</p></section>"
            )
        return (
            '<section class="panel"><h2>觀察清單總覽</h2>'
            "<p>目前沒有足夠證據形成整體觀察清單判斷。</p></section>"
        )
    level_labels = {"low": "低", "medium": "中", "high": "高"}
    risk_level = level_labels.get(str(view.get("risk_level")), "待確認")
    limited = _watchlist_view_is_evidence_limited(view, sources)
    label = "中（證據有限）" if limited else risk_level
    citations = "" if limited else _citation_links(view.get("source_ids"), sources)
    return (
        '<section class="panel"><h2>觀察清單總覽</h2>'
        f"<p><strong>整體風險：{label}</strong> "
        f"{escape(str(view.get('summary', '')))}"
        f"{citations}</p></section>"
    )


def _focus_section(
    tickers: list[dict[str, object]],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    by_symbol = {str(row.get("symbol")): row for row in tickers}
    focus = [item for item in synthesis.get("focus_tickers", []) if isinstance(item, dict)][:3]
    if not focus:
        if _is_synthesis_fallback(synthesis):
            return (
                '<section class="panel"><h2>重點標的委員會</h2>'
                "<p>AI 本次未產生重點標的二階觀點。</p></section>"
            )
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
        chair_supported = _source_ids_support_symbol(
            chair.get("source_ids"),
            sources=sources,
            symbol=symbol,
        )
        supported_count = supported_roles + (1 if chair_supported else 0)
        if supported_count == 0:
            continue
        support_note = f"角色支撐 {supported_count}/6"
        if supported_count <= 1:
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
    if not cards:
        return (
            '<section class="panel"><h2>重點標的委員會</h2>'
            "<p>目前沒有足夠證據形成重點標的。</p></section>"
        )
    return f'<section class="panel"><h2>重點標的委員會</h2>{"".join(cards)}</section>'


def _role_line(
    label: str,
    view: dict[str, object] | None,
    sources: dict[str, dict[str, object]],
) -> str:
    view = view or {}
    if view.get("status") == "supported":
        facts = _deterministic_facts_text(view)
        if facts:
            risk_note = str(view.get("risk_note", "")).strip()
            suffix = f" {escape(risk_note)}" if risk_note else ""
            return (
                f"<li><strong>{escape(label)}</strong>：{facts}{suffix}"
                f"{_citation_links(view.get('source_ids'), sources)}</li>"
            )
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


def _deterministic_facts_text(view: dict[str, object]) -> str:
    facts = view.get("deterministic_facts")
    if not isinstance(facts, list):
        return ""
    clean = [str(fact).strip() for fact in facts if str(fact).strip()]
    return escape(" ".join(clean[:3]))


def _role_is_supported(view: dict[str, object] | None) -> bool:
    return (
        isinstance(view, dict)
        and view.get("status") == "supported"
        and isinstance(view.get("source_ids"), list)
        and bool(view["source_ids"])
    )


def _source_ids_support_symbol(
    source_ids: object,
    *,
    sources: dict[str, dict[str, object]],
    symbol: str,
) -> bool:
    if not isinstance(source_ids, list):
        return False
    normalized_symbol = symbol.upper()
    for source_id in source_ids:
        source = sources.get(str(source_id))
        if not source:
            continue
        symbols = {str(value).upper() for value in source.get("symbols", [])}
        subject_symbol = str(source.get("subject_symbol", "")).upper()
        if normalized_symbol in symbols or subject_symbol == normalized_symbol:
            return True
    return False


def _score_guide_section(*, weekly: bool) -> str:
    labels = {
        "trend": "趨勢",
        "relative_strength": "20日相對報酬差",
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


def _key_observations_section(
    tickers: list[dict[str, object]],
    *,
    weekly: bool,
) -> str:
    if weekly:
        return ""
    ranked = sorted(tickers, key=_observation_rank, reverse=True)
    actionable = [
        row
        for row in ranked
        if abs(_float(row.get("score"))) >= 25
        or _has_tactical_strategic_divergence(row)
        or _float(row.get("confidence")) >= 0.75
    ][:5]
    if len(actionable) < 3:
        actionable = ranked[: min(3, len(ranked))]
    if not actionable:
        return (
            '<section class="panel"><h2>關鍵分歧與觀察條件</h2>'
            "<p>目前沒有足夠資料形成優先觀察條件。</p></section>"
        )
    rows = []
    for row in actionable:
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(str(row.get("symbol", "")))}</td>'
            f"<td>{escape(_divergence_label(row))}</td>"
            f'<td class="numeric">{_score_html(row.get("score"))}<br>'
            f"{_quality_html(row.get('confidence'), row.get('quality_components'))}</td>"
            f"<td>{escape(str(row.get('trigger_condition') or '觀察條件不足。'))}</td>"
            f"<td>{escape(str(row.get('invalidation_condition') or '失效觀察不足。'))}</td>"
            "</tr>"
        )
    return (
        '<section class="panel"><h2>關鍵分歧與觀察條件</h2>'
        '<p class="muted">以下為研究用觀察條件，不含盤前與盤中即時報價，'
        "不代表下單、部位大小或資產配置建議。</p>"
        '<table class="digest-table"><thead><tr><th>標的</th><th>分歧</th>'
        "<th>分數／品質</th><th>觀察條件</th><th>失效觀察</th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></section>"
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
        stance_value = _signal_label_html(row)
        if weekly:
            comparison = (
                f"<td>{escape(str(row.get('previous_stance') or 'new'))}</td>"
                f"<td>{escape(str(row.get('stance_change', 'new')))}</td>"
            )
        else:
            strategic = escape(_strategic_label(row))
            stance_value = f"{stance_value} / {strategic}"
        score_details = _score_driver_summary(row, weekly=weekly)
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(str(row.get("symbol", "")))}</td>'
            f"<td>{stance_value}</td>"
            f"{comparison}"
            f'<td class="numeric">{_score_html(row.get("score"))}{score_details}</td>'
            '<td class="numeric">'
            f"{_quality_html(row.get('confidence'), row.get('quality_components'))}</td>"
            '<td class="numeric">'
            f"{_signed_pct_html(_metric(metrics, 'return_1d', 'return_1d_pct'))}</td>"
            '<td class="numeric">'
            f"{_signed_pct_html(_metric(metrics, 'return_20d', 'return_20d_pct'))}</td>"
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
    payload: dict[str, object],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> str:
    catalysts = [item for item in payload.get("upcoming_events", []) if isinstance(item, dict)] or [
        item for item in synthesis.get("catalysts", []) if isinstance(item, dict)
    ]
    if not catalysts:
        return (
            '<section class="panel"><h2>今日與未來七日事件</h2>'
            "<p>目前沒有已驗證的近期事件。</p></section>"
        )
    lines = []
    for item in catalysts:
        macro_market = item.get("event_scope") == "macro_market"
        scope = "宏觀市場事件：" if macro_market else ""
        direction_note = "；公布前不具方向性" if macro_market else ""
        symbols = "" if macro_market else _event_symbols_text(item.get("symbols"))
        lines.append(
            f"<li><strong>{escape(str(item.get('date', '待確認')))}</strong> "
            f"{scope}{escape(str(item.get('title', '')))}"
            f"{symbols}{escape(direction_note)}"
            f"{_event_status_text(item.get('verification_status'))}"
            f"{_citation_links(item.get('source_ids'), sources)}</li>"
        )
    return f'<section class="panel"><h2>今日與未來七日事件</h2><ul>{"".join(lines)}</ul></section>'


def _event_symbols_text(value: object) -> str:
    if not isinstance(value, list) or not value:
        return ""
    return " " + escape(", ".join(str(symbol) for symbol in value))


def _event_status_text(value: object) -> str:
    if not value:
        return ""
    labels = {"confirmed": "已確認", "candidate": "待確認"}
    return f' <span class="muted">{escape(labels.get(str(value), str(value)))}</span>'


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
    if provider.get("fallback_reason") in {None, ""}:
        status = f"Groq {escape(str(provider.get('model', 'unknown')))}；fallback=none。"
    else:
        status = "AI 委員會未使用；本信僅包含通過 readiness 的確定性研究內容。"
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


def _regime_component_detail(market: dict[str, object]) -> str:
    signals = market.get("signals")
    if not isinstance(signals, dict):
        return ""
    labels = {
        "trend": "趨勢",
        "breadth": "廣度",
        "credit": "信用",
        "rates": "利率",
        "volatility": "波動",
        "sectors": "產業",
    }
    positive = [
        labels.get(str(name), str(name))
        for name, value in signals.items()
        if isinstance(value, int | float) and value > 0
    ]
    pressure = [
        labels.get(str(name), str(name))
        for name, value in signals.items()
        if isinstance(value, int | float) and value <= 0
    ]
    parts = []
    if positive:
        parts.append("偏多來源：" + "、".join(positive))
    if pressure:
        parts.append("中性／壓力來源：" + "、".join(pressure))
    return "；".join(parts) + "。" if parts else ""


def _uneven_risk_line(market: dict[str, object]) -> str:
    if str(market.get("regime")) != "risk-on":
        return ""
    benchmarks = _dict(market.get("benchmarks"))
    sectors = _dict(market.get("sectors"))
    spy = _dict(benchmarks.get("SPY"))
    qqq = _dict(benchmarks.get("QQQ"))
    spy_20d = _metric(spy, "return_20d", "return_20d_pct")
    qqq_20d = _metric(qqq, "return_20d", "return_20d_pct")
    if isinstance(spy_20d, int | float) and isinstance(qqq_20d, int | float):
        if float(qqq_20d) < float(spy_20d) - 1:
            return "風險偏好不均：QQQ 20日報酬落後 SPY，成長／科技動能仍需確認。"
    xlk = _dict(sectors.get("XLK"))
    xlk_20d = _metric(xlk, "return_20d", "return_20d_pct")
    if isinstance(xlk_20d, int | float) and float(xlk_20d) < 0:
        return "風險偏好不均：XLK 20日報酬為負，科技動能偏弱。"
    return ""


def _score_driver_summary(row: dict[str, object], *, weekly: bool) -> str:
    key = "strategic_score_dimensions" if weekly else "score_dimensions"
    dimensions = row.get(key)
    if not isinstance(dimensions, dict):
        return ""
    weights = STRATEGIC_WEIGHTS if weekly else TACTICAL_WEIGHTS
    labels = {
        "trend": "趨勢",
        "relative_strength": "20日相對報酬差",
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
        "macro": "宏觀",
    }
    symbol = str(row.get("symbol", "")).upper()
    active_names = [
        name
        for name in weights
        if not (not weekly and symbol == "SPY" and name == "relative_strength")
    ]
    active_weight = sum(weights[name] for name in active_names)
    contributions = [
        (name, round(float(dimensions.get(name, 0)) * weights[name] / active_weight, 2))
        for name in active_names
        if isinstance(dimensions.get(name), int | float) and dimensions.get(name)
    ]
    if contributions and isinstance(row.get("score"), int | float):
        difference = round(_float(row.get("score")) - sum(value for _, value in contributions), 2)
        name, value = contributions[-1]
        contributions[-1] = (name, round(value + difference, 2))
    parts = [
        f"{'+' if value > 0 else ''}{labels.get(name, name)} {value:.2f}"
        for name, value in contributions
    ]
    return f'<br><span class="muted">{" / ".join(parts)}</span>' if parts else ""


def _observation_rank(row: dict[str, object]) -> float:
    score = abs(_float(row.get("score")))
    quality = _float(row.get("confidence"))
    metrics = _dict(row.get("market_metrics"))
    return_20d = abs(_float(_metric(metrics, "return_20d", "return_20d_pct")))
    divergence = 15.0 if _has_tactical_strategic_divergence(row) else 0.0
    return score * (0.5 + quality) + return_20d + divergence


def _has_tactical_strategic_divergence(row: dict[str, object]) -> bool:
    tactical = _effective_quant_stance(row)
    strategic = str(row.get("latest_weekly_stance") or "").strip()
    return bool(strategic and strategic not in {"尚無週報", "new"} and strategic != tactical)


def _divergence_label(row: dict[str, object]) -> str:
    tactical = _signal_label_text(row.get("signal_label"), _effective_quant_stance(row))
    strategic = _strategic_label(row)
    if strategic != "Strategic 尚無週報":
        return f"Tactical {tactical} / {strategic}"
    return f"Tactical {tactical}"


def _float(value: object) -> float:
    return float(value) if isinstance(value, int | float) else 0.0


def _latest_market_date(
    market: dict[str, object],
    tickers: list[dict[str, object]],
) -> str:
    values: list[str] = []
    benchmarks = _dict(market.get("benchmarks"))
    sectors = _dict(market.get("sectors"))
    for group in (benchmarks, sectors):
        for metrics in group.values():
            if isinstance(metrics, dict):
                candidate = str(metrics.get("latest_date") or metrics.get("date") or "")
                if _valid_date(candidate):
                    values.append(candidate)
    for row in tickers:
        metrics = _dict(row.get("market_metrics"))
        candidate = str(metrics.get("latest_date") or metrics.get("date") or "")
        if _valid_date(candidate):
            values.append(candidate)
    return max(values) if values else ""


def _latest_macro_date(market: dict[str, object]) -> str:
    macro = _dict(market.get("macro"))
    values = [
        str(item.get("date"))
        for item in macro.values()
        if isinstance(item, dict) and _valid_date(str(item.get("date")))
    ]
    return max(values) if values else ""


def _date_part(value: str) -> str:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return value[:10] if _valid_date(value[:10]) else ""
    return parsed.date().isoformat()


def _valid_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _watchlist_view_is_evidence_limited(
    view: dict[str, object],
    sources: dict[str, dict[str, object]],
) -> bool:
    summary = str(view.get("summary", ""))
    source_ids = view.get("source_ids")
    if "證據有限" in summary:
        return True
    if not isinstance(source_ids, list) or not source_ids:
        return True
    cited = [sources.get(str(source_id)) for source_id in source_ids]
    return not any(source for source in cited if source and source.get("source_type"))


def _number(value: object) -> str:
    return f"{float(value):,.2f}" if isinstance(value, int | float) else "-"


def _signed_number(value: object) -> str:
    return f"{float(value):+.2f}" if isinstance(value, int | float) else "-"


def _score_html(value: object) -> str:
    if not isinstance(value, int | float):
        return '<span class="score score-neutral">-</span>'
    score = float(value)
    if score >= 25:
        class_name = "score-positive"
    elif score <= -25:
        class_name = "score-negative"
    else:
        class_name = "score-neutral"
    return f'<span class="score {class_name}">{score:,.2f}</span>'


def _quality_html(value: object, components: object = None) -> str:
    if not isinstance(value, int | float):
        return '<span class="quality quality-low">資料／訊號 -</span>'
    quality = float(value)
    if quality >= 0.75:
        class_name = "quality-high"
    elif quality >= 0.5:
        class_name = "quality-medium"
    else:
        class_name = "quality-low"
    detail = ""
    values = _dict(components)
    if values:
        coverage = values.get("coverage")
        if not isinstance(coverage, int | float):
            coverage_parts = [
                _float(values.get("market_coverage")),
                _float(values.get("confirmed_event_coverage", values.get("event_coverage"))),
                1.0 if values.get("fundamental_valid") is True else 0.0,
            ]
            coverage = sum(coverage_parts) / len(coverage_parts)
        fundamental_status = str(values.get("fundamental_status", ""))
        fundamental_label = {
            "valid": "有效",
            "not_applicable": "不適用",
        }.get(fundamental_status, "缺少或無效")
        event_coverage = values.get("confirmed_event_coverage", values.get("event_coverage"))
        event_label = "有效" if _float(event_coverage) > 0 else "無方向證據"
        detail = (
            f'<br><span class="muted">資料完整 {_percent(coverage)} / '
            f"新鮮 {_percent(values.get('freshness'))} / "
            f"因子一致 {_percent(values.get('signal_agreement'))}<br>"
            f"基本面 {fundamental_label} / 事件 {event_label}</span>"
        )
    return f'<span class="quality {class_name}">資料／訊號 {_percent(value)}</span>{detail}'


def _signal_label_text(label: object, fallback: str) -> str:
    return {
        "buy": "Buy",
        "sell": "Sell",
        "watch": "Watch",
        "rule_buy": "規則 Buy",
        "rule_sell": "規則 Sell",
        "rule_watch": "規則 Watch",
        "strong": "偏強",
        "weak": "偏弱",
        "neutral": "中性",
    }.get(str(label or ""), fallback.title())


def _strategic_label(row: dict[str, object]) -> str:
    stance = str(row.get("latest_weekly_stance") or "").strip()
    if not stance or stance == "new":
        return "Strategic 尚無週報"
    signal_label = row.get("latest_weekly_signal_label")
    calibration = str(row.get("latest_weekly_calibration_status") or "")
    if not signal_label and calibration in {"unvalidated", "insufficient"}:
        signal_label = f"rule_{stance}"
    label = _signal_label_text(signal_label, stance)
    report_date = str(row.get("latest_weekly_report_date") or "").strip()
    suffix = f"（截至 {report_date}）" if report_date else ""
    return f"Strategic {label}{suffix}"


def _is_synthesis_fallback(synthesis: dict[str, object]) -> bool:
    provider = _dict(synthesis.get("provider"))
    return provider.get("fallback_reason") not in {None, ""}


def _percent(value: object) -> str:
    return f"{float(value) * 100:.0f}%" if isinstance(value, int | float) else "-"


def _signed_pct(value: object) -> str:
    return f"{float(value):+.2f}%" if isinstance(value, int | float) else "-"


def _signed_pct_html(value: object) -> str:
    if not isinstance(value, int | float):
        return '<span class="return return-neutral">-</span>'
    number = float(value)
    if number > 0:
        class_name = "return-positive"
    elif number < 0:
        class_name = "return-negative"
    else:
        class_name = "return-neutral"
    return f'<span class="return {class_name}">{_signed_pct(value)}</span>'


def _signal_label_html(row: dict[str, object]) -> str:
    label = str(row.get("signal_label") or "").strip()
    if not label:
        return escape(_effective_quant_stance(row))
    labels = {
        "buy": "Buy",
        "sell": "Sell",
        "watch": "Watch",
        "rule_buy": "規則 Buy",
        "rule_sell": "規則 Sell",
        "rule_watch": "規則 Watch",
        "strong": "偏強",
        "weak": "偏弱",
        "neutral": "中性",
    }
    if label in {"buy", "rule_buy", "strong"}:
        class_name = "signal-positive"
    elif label in {"sell", "rule_sell", "weak"}:
        class_name = "signal-negative"
    else:
        class_name = "signal-neutral"
    return f'<span class="signal {class_name}">{escape(labels.get(label, label))}</span>'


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
.score,
.quality,
.return,
.signal {
  display: inline-block;
  border-radius: 999px;
  padding: 1px 7px;
  font-size: 12px;
  font-weight: 700;
}
.score-positive,
.return-positive,
.signal-positive {
  background: #e8f5ee;
  color: #0f7b45;
}
.score-negative,
.return-negative,
.signal-negative {
  background: #fdecea;
  color: #b42318;
}
.score-neutral,
.return-neutral,
.signal-neutral {
  background: #eef2f6;
  color: #365f91;
}
.quality-high {
  background: #e8f5ee;
  color: #0f7b45;
}
.quality-medium {
  background: #fff4d6;
  color: #80620b;
}
.quality-low {
  background: #eef2f6;
  color: #5d6777;
}
.calibration-failed {
  border-color: #f2b8b5;
}
.calibration-validated {
  border-color: #a6d8bd;
}
.calibration-insufficient,
.calibration-unvalidated {
  border-color: #e9d08a;
}
.synthesis-degraded {
  border-color: #e9d08a;
  background: #fffaf0;
}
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
