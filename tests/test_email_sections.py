"""Section-level tests for the email renderer's scannability additions.

These exercise the new section functions directly (not through a full
render_email_summary() call) so a change to one section's fixture doesn't
force touching the large combined fixture in test_reports.py.
"""

from __future__ import annotations

from trading_advisor.reports.diffing import (
    ChangeSet,
    EvidenceChange,
    ScoreMove,
    StanceChange,
    UpcomingEarnings,
)
from trading_advisor.reports.render_email_summary import (
    _changes_section,
    _focus_section,
    _header_chip_section,
    _quality_tier,
    _risk_section,
    _score_bar_html,
    _watchlist_section,
)


def test_header_chip_is_ok_when_calibration_validated_and_no_warnings() -> None:
    payload = {
        "report_type": "daily",
        "report_date": "2026-07-10",
        "calibration": {"status": "validated"},
        "warnings": [],
    }

    html = _header_chip_section(payload, {"provider": {"fallback_reason": None}})

    assert "chip-ok" in html
    assert "chip-warning" not in html
    assert "每日報告" in html
    assert "2026-07-10" in html


def test_header_chip_warns_on_failed_calibration() -> None:
    payload = {
        "report_type": "weekly",
        "report_date": "2026-07-10",
        "calibration": {"status": "failed"},
        "warnings": [],
    }

    html = _header_chip_section(payload, {"provider": {"fallback_reason": None}})

    assert "chip-warning" in html
    assert "校準未通過" in html
    assert "每週報告" in html


def test_header_chip_warns_on_synthesis_fallback() -> None:
    payload = {"report_type": "daily", "report_date": "2026-07-10", "warnings": []}
    synthesis = {"provider": {"fallback_reason": "contract failure"}}

    html = _header_chip_section(payload, synthesis)

    assert "chip-warning" in html
    assert "資料品質警示" in html


def test_header_chip_warns_on_non_empty_warnings() -> None:
    payload = {
        "report_type": "daily",
        "report_date": "2026-07-10",
        "warnings": ["某來源逾時"],
    }

    html = _header_chip_section(payload, {"provider": {"fallback_reason": None}})

    assert "chip-warning" in html


def test_changes_section_first_report_has_no_comparison() -> None:
    html = _changes_section(ChangeSet(is_first_report=True))

    assert "首次報告" in html
    assert "<ul>" not in html


def test_changes_section_quiet_day_is_a_single_line() -> None:
    html = _changes_section(ChangeSet(is_first_report=False))

    assert "今日無重大變化" in html
    assert "<ul>" not in html


def test_changes_section_lists_stance_changes_with_anchor_link() -> None:
    change_set = ChangeSet(
        is_first_report=False,
        stance_changes=[StanceChange(symbol="AAPL", previous_stance="watch", current_stance="buy")],
    )

    html = _changes_section(change_set)

    assert 'href="#ticker-AAPL"' in html
    assert "watch → buy" in html


def test_changes_section_lists_score_moves() -> None:
    change_set = ChangeSet(
        is_first_report=False,
        score_moves=[ScoreMove(symbol="MSFT", previous_score=10.0, current_score=40.0, delta=30.0)],
    )

    html = _changes_section(change_set)

    assert "MSFT" in html
    assert "10 → 40" in html
    assert "+30" in html


def test_changes_section_lists_evidence_changes() -> None:
    change_set = ChangeSet(
        is_first_report=False,
        evidence_changes=[
            EvidenceChange(
                symbol="NVDA",
                previous_status="insufficient_evidence",
                current_status="supported",
            )
        ],
    )

    html = _changes_section(change_set)

    assert "NVDA" in html
    assert "新增可用證據" in html


def test_changes_section_lists_new_earnings() -> None:
    change_set = ChangeSet(
        is_first_report=False,
        new_earnings=[
            UpcomingEarnings(symbol="AAPL", event_date="2026-07-12", title="AAPL Q3 earnings")
        ],
    )

    html = _changes_section(change_set)

    assert "AAPL" in html
    assert "2026-07-12" in html
    assert "AAPL Q3 earnings" in html


def test_score_bar_grows_right_for_positive_and_left_for_negative() -> None:
    positive = _score_bar_html(80, 0.9)
    negative = _score_bar_html(-40, 0.9)
    missing = _score_bar_html(None, 0.9)

    # Positive: empty-left cell is a flat 50%, colored cell sits to its right.
    assert '<td style="width:50%;"></td><td style="width:40%;background:#0f7b45;">' in positive
    # Negative: colored cell sits to the left of a flat 50% empty-right cell.
    assert '<td style="width:20%;background:#b42318;"></td><td style="width:50%;"></td>' in negative
    assert missing == ""


def test_score_bar_color_reflects_quality_tier_at_the_same_direction() -> None:
    high_quality = _score_bar_html(50, 0.9)
    medium_quality = _score_bar_html(50, 0.6)
    low_quality = _score_bar_html(50, 0.1)

    assert "#0f7b45" in high_quality
    assert "#4f9a6c" in medium_quality
    assert "#a9cdb8" in low_quality


def test_score_bar_neutral_score_uses_neutral_color() -> None:
    html = _score_bar_html(0, 0.9)

    assert "#c7cdd6" in html


def test_score_bar_clamps_extreme_values() -> None:
    html = _score_bar_html(250, 0.9)

    assert "width:50%;background:#0f7b45" in html


def test_quality_tier_thresholds() -> None:
    assert _quality_tier(0.9) == "high"
    assert _quality_tier(0.6) == "medium"
    assert _quality_tier(0.2) == "low"
    assert _quality_tier(None) == "low"


def test_watchlist_section_rows_link_to_ticker_anchor_and_omit_rule_prefix() -> None:
    tickers = [
        {
            "symbol": "AAPL",
            "stance": "buy",
            "quant_stance": "buy",
            "score": 40,
            "confidence": 0.8,
            "signal_label": "rule_buy",
            "market_metrics": {"return_1d_pct": 1.0, "return_20d_pct": 5.0},
        }
    ]

    html = _watchlist_section(tickers, weekly=False)

    assert 'href="#ticker-AAPL"' in html
    assert "詳情" in html
    assert "觀察清單總表" in html
    assert ">Buy<" in html
    assert "規則" not in html
    assert "信號品質" not in html


def test_focus_section_every_ticker_gets_a_card_even_without_ai_content() -> None:
    tickers = [
        {"symbol": "AAPL", "score": 10},
        {"symbol": "MSFT", "score": -5},
    ]
    synthesis = {"per_ticker": []}

    html = _focus_section(tickers, synthesis, sources={}, weekly=False)

    assert 'id="ticker-AAPL"' in html
    assert 'id="ticker-MSFT"' in html
    assert "AI 證據不足" in html


def test_focus_section_supported_item_shows_color_blocks_and_trigger_condition() -> None:
    tickers = [
        {
            "symbol": "AAPL",
            "score": 10,
            "trigger_condition": "站穩 20 日均線。",
            "invalidation_condition": "跌破 50 日均線。",
        }
    ]
    synthesis = {
        "per_ticker": [
            {
                "symbol": "AAPL",
                "status": "supported",
                "qualitative_view": "constructive",
                "thesis": "動能穩健。",
                "bull_points": ["技術面轉強"],
                "bear_points": ["估值偏高"],
                "catalysts": [],
                "risk_flags": ["波動放大"],
                "source_ids": [],
            }
        ]
    }

    html = _focus_section(tickers, synthesis, sources={}, weekly=False)

    assert 'id="ticker-AAPL"' in html
    assert "card-block-bull" in html
    assert "card-block-bear" in html
    assert "card-block-risk" in html
    assert "技術面轉強" in html
    assert "估值偏高" in html
    assert "波動放大" in html
    assert "站穩 20 日均線" in html
    assert "跌破 50 日均線" in html


def test_focus_section_score_breakdown_moved_from_table_into_card() -> None:
    tickers = [
        {
            "symbol": "AAPL",
            "score": 10.0,
            "score_dimensions": {"mom_12_1": 2.0},
        }
    ]
    synthesis = {"per_ticker": []}

    table_html = _watchlist_section(tickers, weekly=False)
    card_html = _focus_section(tickers, synthesis, sources={}, weekly=False)

    assert "動能" not in table_html
    assert "分數組成" in card_html


def test_focus_section_returns_empty_string_for_no_tickers() -> None:
    assert _focus_section([], {"per_ticker": []}, sources={}, weekly=False) == ""


def test_risk_section_names_the_actual_provider_not_hardcoded_groq() -> None:
    payload = {"warnings": [], "data_health": []}
    synthesis = {
        "risk_summary": [],
        "provider": {
            "name": "gemini",
            "model": "gemini-3.5-flash",
            "fallback_reason": None,
        },
    }

    html = _risk_section(payload, synthesis, sources={}, weekly=False)

    assert "Gemini gemini-3.5-flash" in html
    assert "Groq" not in html


def test_risk_section_includes_run_telemetry_line() -> None:
    payload = {
        "warnings": [],
        "data_health": [{"provider": "finnhub", "requests_used": 2, "succeeded_count": 5}],
    }
    synthesis = {
        "risk_summary": [],
        "repair_count": 1,
        "requests_used": 2,
        "provider": {"name": "groq", "model": "openai/gpt-oss-120b", "fallback_reason": None},
    }

    html = _risk_section(payload, synthesis, sources={}, weekly=False)

    assert "Run telemetry" in html
    assert "repairs=1" in html
    assert "finnhub(req=2,cache=3)" in html


def test_risk_section_includes_score_guide_as_a_muted_reference_line() -> None:
    html = _risk_section({"warnings": []}, {"risk_summary": []}, sources={}, weekly=False)

    assert "分數怎麼看" in html
    assert "僅供參考" in html
    # It must not be its own panel anymore -- only one panel section here.
    assert html.count("<section") == 1
