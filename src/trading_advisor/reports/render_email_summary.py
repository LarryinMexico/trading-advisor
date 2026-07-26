from __future__ import annotations

from collections import Counter
from datetime import date, datetime
from html import escape
from urllib.parse import urlparse

from trading_advisor.analytics.scoring import STRATEGIC_WEIGHTS, TACTICAL_WEIGHTS
from trading_advisor.reports.diffing import ChangeSet, diff_payloads
from trading_advisor.reports.status import run_telemetry_line

_FACTOR_LABELS = {
    "mom_12_1": "12個月動能",
    "mom_vol_adj": "風險調整動能",
    "str_reversal": "短期反轉",
    "high_52w_prox": "52週高點距離",
    "trend_dist": "趨勢乖離",
    "rel_strength_63d": "63日相對報酬差",
    "low_vol": "低波動",
    "volume_conf": "量價確認",
    "xs_rank_momentum": "同組動能排名",
    "quality_gpa": "獲利品質",
    "fcf_yield_cont": "自由現金流殖利率",
    "balance_cont": "淨現金／資產",
    "earnings_surprise_pead": "財報意外延續",
}


def render_email_summary(
    payload: dict[str, object],
    *,
    previous_payload: dict[str, object] | None = None,
) -> str:
    report_type = str(payload.get("report_type", "daily"))
    report_date = str(payload.get("report_date", "unknown-date"))
    weekly = report_type == "weekly"
    tickers = [row for row in payload.get("tickers", []) if isinstance(row, dict)]
    ranked_tickers = sorted(tickers, key=_observation_rank, reverse=True)
    synthesis = _dict(payload.get("investment_synthesis")) or _dict(payload.get("synthesis"))
    market = _dict(payload.get("market_overview"))
    sources = {
        str(source.get("id")): source
        for source in payload.get("source_catalog", [])
        if isinstance(source, dict) and source.get("id")
    }
    label = "美股晨報" if report_type == "daily" else "美股週報"
    title = f"{label} {report_date}"
    change_set = diff_payloads(payload, previous_payload)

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
        f"{_header_chip_section(payload, synthesis)}\n"
        f"{_data_scope_note(payload, market, tickers)}\n"
        f"{_changes_section(change_set)}"
        f"{_synthesis_status_note(synthesis)}"
        f"{_market_section(market)}"
        f"{_watchlist_view_section(synthesis, sources)}"
        f"{_watchlist_section(ranked_tickers, weekly=weekly)}"
        f"{_focus_section(ranked_tickers, synthesis, sources, weekly=weekly)}"
        f"{_weekly_changes_section(tickers) if weekly else ''}"
        f"{_catalyst_section(payload, synthesis, sources)}"
        f"{_calibration_section(payload)}"
        f"{_risk_section(payload, synthesis, sources, weekly=weekly)}"
        "</main>\n"
        "</body>\n"
        "</html>\n"
    )


def _header_chip_section(
    payload: dict[str, object],
    synthesis: dict[str, object],
) -> str:
    calibration = _dict(payload.get("calibration"))
    calibration_status = str(
        calibration.get("status") or payload.get("quant_calibration_status") or ""
    ).strip()
    warnings = [value for value in payload.get("warnings", []) if str(value).strip()]
    if calibration_status not in {"", "validated"}:
        chip_class, chip_text = "chip-warning", "校準未通過，訊號僅供觀察"
    elif _is_synthesis_fallback(synthesis) or warnings:
        chip_class, chip_text = "chip-warning", "資料品質警示，詳見頁尾"
    else:
        chip_class, chip_text = "chip-ok", "正常"
    report_type = str(payload.get("report_type", "daily"))
    run_label = "每日" if report_type == "daily" else "每週"
    report_date = str(payload.get("report_date", "unknown-date"))
    return (
        '<p class="status-line">'
        f'<span class="chip {chip_class}">{escape(chip_text)}</span> '
        f"{escape(run_label)}報告 · {escape(report_date)}</p>"
    )


def _changes_section(change_set: ChangeSet) -> str:
    if change_set.is_first_report:
        return (
            '<section class="panel"><h2>今日變化</h2>'
            "<p>首次報告，尚無前次資料可比較。</p></section>"
        )
    if not change_set.has_changes:
        return '<section class="panel"><h2>今日變化</h2><p>今日無重大變化。</p></section>'
    lines = []
    for change in change_set.stance_changes:
        lines.append(
            f'<li><a href="#ticker-{escape(change.symbol, quote=True)}">'
            f"{escape(change.symbol)}</a>：Stance "
            f"{escape(change.previous_stance)} → {escape(change.current_stance)}</li>"
        )
    for move in change_set.score_moves:
        lines.append(
            f'<li><a href="#ticker-{escape(move.symbol, quote=True)}">{escape(move.symbol)}</a>：'
            f"分數 {move.previous_score:.0f} → {move.current_score:.0f}"
            f"（{move.delta:+.0f}）</li>"
        )
    for change in change_set.evidence_changes:
        detail = "新增可用證據" if change.current_status == "supported" else "證據不再充分"
        lines.append(
            f'<li><a href="#ticker-{escape(change.symbol, quote=True)}">'
            f"{escape(change.symbol)}</a>：{detail}</li>"
        )
    for earnings in change_set.new_earnings:
        symbol_text = f"{escape(earnings.symbol)}：" if earnings.symbol else ""
        lines.append(
            f"<li>{symbol_text}{escape(earnings.event_date)} 財報 - {escape(earnings.title)}</li>"
        )
    return f'<section class="panel"><h2>今日變化</h2><ul>{"".join(lines)}</ul></section>'


def _data_scope_note(
    payload: dict[str, object],
    market: dict[str, object],
    tickers: list[dict[str, object]],
) -> str:
    generated_at = str(payload.get("generated_at", payload.get("report_date", "unknown-date")))
    market_as_of = _latest_market_date(market, tickers)
    macro_as_of = _latest_macro_date(market)
    items = [
        f"報告生成 {escape(generated_at)}",
        f"行情截至 {escape(market_as_of or '待確認')}（已完成交易日收盤，不含盤前盤中即時報價）",
        f"宏觀資料截至 {escape(macro_as_of or '待確認')}",
        "研究用途，不包含下單、部位大小或資產配置建議",
    ]
    lines = "".join(f"<li>{item}</li>" for item in items)
    return f'<ul class="note-list">{lines}</ul>'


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
    explainer = "這裡顯示量化分數背後的權重公式，是否已用歷史資料驗證過真的具備穩定預測力。"
    return (
        f'<section class="panel calibration calibration-{escape(status)}">'
        "<h2>信號校準</h2>"
        f'<p class="muted">{explainer}</p>'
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


def _market_section(market: dict[str, object]) -> str:
    regime = str(market.get("regime", "neutral"))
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
    signal_summary = _regime_signal_summary(market)
    component_detail = _regime_component_detail(market)
    uneven_line = _uneven_risk_line(market)
    return (
        '<section class="panel"><h2>市場環境</h2>'
        f'<p><span class="regime regime-{escape(regime)}">{escape(regime.upper())}</span> '
        f"{signal_summary}；訊號一致性 {_percent(market.get('agreement'))}。</p>"
        + (f'<p class="muted">{escape(component_detail)}</p>' if component_detail else "")
        + (f'<p class="muted">{escape(uneven_line)}</p>' if uneven_line else "")
        + (f'<table class="market-strip"><tr>{"".join(cells)}</tr></table>' if cells else "")
        + sector_line
        + regime_change
        + "</section>"
    )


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


_QUALITATIVE_VIEW_LABELS = {"constructive": "偏多", "neutral": "中性", "cautious": "偏空"}
_QUALITATIVE_VIEW_BLOCK_CLASS = {
    "constructive": "card-block-bull",
    "cautious": "card-block-bear",
    "neutral": "card-block-view",
}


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
        symbol = str(row.get("symbol", ""))
        detail_link = (
            f'<a class="detail-link" href="#ticker-{escape(symbol, quote=True)}">詳情 ↓</a>'
        )
        score = row.get("score")
        rows.append(
            "<tr>"
            f'<td class="symbol">{escape(symbol)}</td>'
            f"<td>{stance_value}</td>"
            f"{comparison}"
            f'<td class="numeric"><span class="muted">{_number(score)}</span>'
            f"{_score_bar_html(score, row.get('confidence'))}</td>"
            '<td class="numeric">'
            f"{_signed_pct_html(_metric(metrics, 'return_1d', 'return_1d_pct'))}</td>"
            '<td class="numeric">'
            f"{_signed_pct_html(_metric(metrics, 'return_20d', 'return_20d_pct'))}</td>"
            f"<td>{detail_link}</td>"
            "</tr>"
        )
    weekly_headers = "<th>前次</th><th>變化</th>" if weekly else ""
    stance_header = "Quant" if weekly else "Tactical / Strategic"
    return (
        '<section class="panel"><h2>觀察清單總表</h2><table class="digest-table">'
        f"<thead><tr><th>標的</th><th>{stance_header}</th>{weekly_headers}"
        "<th>分數與方向</th><th>1D</th><th>20D</th><th></th></tr></thead>"
        f"<tbody>{''.join(rows)}</tbody></table></section>"
    )


_DIRECTION_QUALITY_COLORS = {
    ("positive", "high"): "#0f7b45",
    ("positive", "medium"): "#4f9a6c",
    ("positive", "low"): "#a9cdb8",
    ("negative", "high"): "#b42318",
    ("negative", "medium"): "#c56b60",
    ("negative", "low"): "#e3b6ae",
}
_NEUTRAL_BAR_COLOR = "#c7cdd6"


def _quality_tier(value: object) -> str:
    if not isinstance(value, int | float):
        return "low"
    quality = float(value)
    if quality >= 0.75:
        return "high"
    if quality >= 0.5:
        return "medium"
    return "low"


def _score_bar_html(score: object, quality: object) -> str:
    if not isinstance(score, int | float):
        return ""
    value = float(score)
    tier = _quality_tier(quality)
    if value > 0:
        color = _DIRECTION_QUALITY_COLORS[("positive", tier)]
    elif value < 0:
        color = _DIRECTION_QUALITY_COLORS[("negative", tier)]
    else:
        color = _NEUTRAL_BAR_COLOR
    # Diverging bar anchored at a shared center: positive scores grow the
    # colored segment to the right of center, negative scores grow it to the
    # left. The shape itself (which side grows) carries direction, so reading
    # it doesn't depend on correctly distinguishing two similar bar colors.
    half_width = min(50.0, abs(value) / 2)
    if value >= 0:
        cells = (
            '<td style="width:50%;"></td>'
            f'<td style="width:{half_width:.0f}%;background:{color};"></td>'
            f'<td style="width:{50 - half_width:.0f}%;"></td>'
        )
    else:
        cells = (
            f'<td style="width:{50 - half_width:.0f}%;"></td>'
            f'<td style="width:{half_width:.0f}%;background:{color};"></td>'
            '<td style="width:50%;"></td>'
        )
    return (
        '<table class="score-bar" cellpadding="0" cellspacing="0" role="presentation"><tr>'
        f"{cells}"
        "</tr></table>"
    )


def _focus_section(
    tickers: list[dict[str, object]],
    synthesis: dict[str, object],
    sources: dict[str, dict[str, object]],
    *,
    weekly: bool,
) -> str:
    if not tickers:
        return ""
    per_ticker_by_symbol = {
        str(item.get("symbol")): item
        for item in synthesis.get("per_ticker", [])
        if isinstance(item, dict)
    }
    fallback = _is_synthesis_fallback(synthesis)
    cards = []
    for row in tickers:
        symbol = str(row.get("symbol", ""))
        anchor_id = f'id="ticker-{escape(symbol, quote=True)}"'
        blocks = []
        item = per_ticker_by_symbol.get(symbol)
        if item is not None and item.get("status") == "supported":
            view_label = _QUALITATIVE_VIEW_LABELS.get(str(item.get("qualitative_view")), "中性")
            view_class = _QUALITATIVE_VIEW_BLOCK_CLASS.get(
                str(item.get("qualitative_view")), "card-block-view"
            )
            facts = _deterministic_facts_text(item)
            thesis = facts or escape(str(item.get("thesis", "")))
            blocks.append(
                f'<div class="card-block {view_class}">'
                f'<span class="card-block-label">觀點：{escape(view_label)}</span>'
                f"{thesis}{_citation_links(item.get('source_ids'), sources)}</div>"
            )
            bull_points = [str(p) for p in item.get("bull_points", []) if str(p).strip()]
            if bull_points:
                blocks.append(_card_block("多方論點", bull_points, "card-block-bull"))
            bear_points = [str(p) for p in item.get("bear_points", []) if str(p).strip()]
            if bear_points:
                blocks.append(_card_block("空方論點", bear_points, "card-block-bear"))
            risk_flags = [str(f) for f in item.get("risk_flags", []) if str(f).strip()]
            if risk_flags:
                blocks.append(_card_block("風險提示", risk_flags, "card-block-risk"))
            catalysts = [c for c in item.get("catalysts", []) if isinstance(c, dict)]
            if catalysts:
                catalyst_lines = [
                    f"{escape(str(c.get('date', '')))} {escape(str(c.get('title', '')))}"
                    for c in catalysts
                ]
                blocks.append(
                    _card_block("催化劑", catalyst_lines, "card-block-catalyst", escape_items=False)
                )
        elif fallback:
            blocks.append(
                '<div class="card-block card-block-neutral">'
                "AI 委員會本次不可用，僅呈現以下確定性資料。</div>"
            )
        else:
            blocks.append(
                '<div class="card-block card-block-neutral">AI 證據不足，暫不形成質化判斷。</div>'
            )
        score_details = _score_driver_summary(row, weekly=weekly)
        if score_details:
            blocks.append(
                '<div class="card-block card-block-neutral">'
                f'<span class="card-block-label">分數組成</span>{escape(score_details)}</div>'
            )
        trigger = str(row.get("trigger_condition") or "").strip()
        invalidation = str(row.get("invalidation_condition") or "").strip()
        if trigger:
            blocks.append(
                '<div class="card-block card-block-neutral">'
                f'<span class="card-block-label">觸發條件</span>{escape(trigger)}</div>'
            )
        if invalidation:
            blocks.append(
                '<div class="card-block card-block-neutral">'
                f'<span class="card-block-label">失效條件</span>{escape(invalidation)}</div>'
            )
        cards.append(
            f'<article class="focus-card" {anchor_id}>'
            f"<h3>{escape(symbol)}</h3>{''.join(blocks)}"
            "</article>"
        )
    return f'<section class="panel"><h2>個股質化觀點</h2>{"".join(cards)}</section>'


def _card_block(
    label: str,
    items: list[str],
    css_class: str,
    *,
    escape_items: bool = True,
) -> str:
    rendered = [escape(item) if escape_items else item for item in items]
    body = "".join(f"<div>{item}</div>" for item in rendered)
    return (
        f'<div class="card-block {css_class}">'
        f'<span class="card-block-label">{escape(label)}</span>{body}</div>'
    )


def _deterministic_facts_text(view: dict[str, object]) -> str:
    facts = view.get("deterministic_facts")
    if not isinstance(facts, list):
        return ""
    clean = [str(fact).strip() for fact in facts if str(fact).strip()]
    return escape(" ".join(clean[:3]))


def _score_guide_text(*, weekly: bool) -> str:
    weights = STRATEGIC_WEIGHTS if weekly else TACTICAL_WEIGHTS
    formula = " + ".join(
        f"{_FACTOR_LABELS.get(name, name)} {weight:.0%}"
        for name, weight in weights.items()
        if weight > 0
    )
    return (
        f"分數怎麼看（僅供參考）：{formula}。分數 ≥ 25 為 Buy，≤ -25 為 Sell，其餘為 Watch；"
        "資料覆蓋率低於 75% 強制 Watch。資料／訊號品質不是勝率或上漲機率。"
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
    *,
    weekly: bool,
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
        provider_name = escape(str(provider.get("name", "unknown")).capitalize())
        model_name = escape(str(provider.get("model", "unknown")))
        status = f"{provider_name} {model_name}；fallback=none。"
    else:
        status = "AI 委員會未使用；本信僅包含通過 readiness 的確定性研究內容。"
    telemetry = escape(run_telemetry_line(payload, synthesis=synthesis))
    score_guide = escape(_score_guide_text(weekly=weekly))
    return (
        '<section class="panel warnings"><h2>風險與資料品質</h2>'
        f"<ul>{''.join(lines) or '<li>未發現額外警示。</li>'}</ul>"
        f'<p class="muted">{status}</p>'
        f'<p class="muted">{telemetry}</p>'
        f'<p class="muted">{score_guide}</p></section>'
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
    labels = _FACTOR_LABELS
    symbol = str(row.get("symbol", "")).upper()
    active_names = [
        name
        for name in weights
        if weights[name] > 0 and not (not weekly and symbol == "SPY" and name == "rel_strength_63d")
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
    return " / ".join(parts)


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


def _signal_label_text(label: object, fallback: str) -> str:
    normalized = str(label or "").removeprefix("rule_")
    return {
        "buy": "Buy",
        "sell": "Sell",
        "watch": "Watch",
        "strong": "偏強",
        "weak": "偏弱",
        "neutral": "中性",
    }.get(normalized, fallback.title())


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
    normalized = label.removeprefix("rule_")
    labels = {
        "buy": "Buy",
        "sell": "Sell",
        "watch": "Watch",
        "strong": "偏強",
        "weak": "偏弱",
        "neutral": "中性",
    }
    if normalized in {"buy", "strong"}:
        class_name = "signal-positive"
    elif normalized in {"sell", "weak"}:
        class_name = "signal-negative"
    else:
        class_name = "signal-neutral"
    return f'<span class="signal {class_name}">{escape(labels.get(normalized, normalized))}</span>'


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
.note-list {
  margin: 0 0 14px;
  padding-left: 18px;
  color: #5d6777;
  font-size: 12px;
}
.note-list li + li {
  margin-top: 2px;
}
.muted {
  color: #5d6777;
  font-size: 12px;
}
.citations a {
  color: #245a9b;
  text-decoration: underline;
}
.status-line {
  margin: 0 0 10px;
}
.chip {
  display: inline-block;
  padding: 2px 10px;
  border-radius: 999px;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
}
.chip-ok { background: #0f7b45; }
.chip-warning { background: #b45309; }
.score-bar {
  width: 80px;
  height: 8px;
  margin-top: 3px;
  background: #eef2f6;
  border-collapse: collapse;
}
.score-bar td {
  height: 8px;
  padding: 0;
}
.detail-link {
  color: #245a9b;
  font-size: 12px;
  text-decoration: none;
  white-space: nowrap;
}
.focus-card {
  scroll-margin-top: 12px;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px solid #eef2f6;
}
.focus-card:first-child {
  margin-top: 0;
  padding-top: 0;
  border-top: none;
}
.card-block {
  margin-top: 6px;
  padding: 6px 10px;
  border-radius: 6px;
  font-size: 13px;
}
.card-block-label {
  display: block;
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  margin-bottom: 2px;
}
.card-block-view { background: #eef2f6; color: #18212f; }
.card-block-bull { background: #e8f5ee; color: #0f7b45; }
.card-block-bear { background: #fdecea; color: #b42318; }
.card-block-risk { background: #fff4d6; color: #80620b; }
.card-block-catalyst { background: #eef2f6; color: #245a9b; }
.card-block-neutral { background: #f8fafc; color: #5d6777; }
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
