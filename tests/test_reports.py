from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.reports.builder import build_sample_report_payload, validate_report_payload
from trading_advisor.reports.render_email_summary import (
    _effective_quant_stance,
    _score_driver_summary,
    render_email_summary,
)
from trading_advisor.reports.render_html import render_html
from trading_advisor.reports.render_json import render_json
from trading_advisor.reports.render_markdown import render_markdown
from trading_advisor.reports.status import synthesis_status_line

ROOT = Path(__file__).resolve().parents[1]


def test_report_payload_and_renderers_cover_required_outputs() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")
    payload = build_sample_report_payload(items, report_date="2026-06-08")
    payload["synthesis"] = {
        "executive_summary": "Groq synthesis.",
        "key_points": ["Point one."],
        "risk_notes": ["Risk one."],
        "provider": {
            "name": "groq",
            "model": "openai/gpt-oss-120b",
            "fallback_reason": None,
        },
    }

    validate_report_payload(payload)
    markdown = render_markdown(payload)
    html = render_html(payload)
    json_text = render_json(payload)

    assert payload["report_type"] == "sample"
    assert {row["symbol"] for row in payload["tickers"]} == {"MSFT", "TSLA", "SPY"}
    assert (
        "| Symbol | Stance | Horizon | Signal Quality | Rationale | Evidence | Risks |" in markdown
    )
    assert 'class="watchlist-table"' in html
    assert "Signal Quality" in html
    assert ">Confidence<" not in html
    assert "<style>" in html
    assert "groq" in html
    assert "openai/gpt-oss-120b" in html
    assert "fallback: none" in html
    assert (
        synthesis_status_line(payload)
        == "Synthesis provider=groq model=openai/gpt-oss-120b fallback=none"
    )
    assert '"report_type": "sample"' in json_text
    assert all(row["source_ids"] for row in payload["tickers"])
    assert all(row["evidence_sources"] for row in payload["tickers"])


def test_email_summary_is_chinese_evidence_first_and_self_contained() -> None:
    payload = {
        "report_type": "daily",
        "report_date": "2026-07-06",
        "generated_at": "2026-07-06T17:36:57+08:00",
        "market_overview": {
            "regime": "risk-on",
            "score": 4.0,
            "coverage": 1.0,
            "agreement": 0.667,
            "signals": {
                "trend": 1,
                "breadth": 1,
                "credit": 1,
                "rates": 0,
                "volatility": 0,
                "sectors": 1,
            },
            "benchmarks": {
                "SPY": {
                    "return_1d_pct": 1.2,
                    "return_20d": 2.0,
                    "latest_close": 610.0,
                    "latest_date": "2026-07-02",
                },
                "QQQ": {
                    "return_1d_pct": 1.8,
                    "return_20d": -1.5,
                    "latest_close": 550.0,
                    "latest_date": "2026-07-02",
                },
                "IWM": {
                    "return_1d_pct": 0.4,
                    "latest_close": 220.0,
                    "latest_date": "2026-07-02",
                },
                "TLT": {
                    "return_1d_pct": -0.5,
                    "latest_close": 90.0,
                    "latest_date": "2026-07-02",
                },
            },
            "macro": {
                "VIXCLS": {
                    "value": 16.0,
                    "change": 0.2,
                    "date": "2026-07-01",
                    "source_id": "fred-vix",
                }
            },
        },
        "tickers": [
            {
                "symbol": "MSFT",
                "quant_stance": "buy",
                "tactical_stance": "buy",
                "score": 36.0,
                "confidence": 0.82,
                "market_metrics": {
                    "return_1d_pct": 2.1,
                    "return_20d": 6.0,
                    "latest_close": 500.0,
                    "latest_date": "2026-07-02",
                },
                "trigger_condition": "站穩 20 日均線。",
                "invalidation_condition": "跌破 50 日均線。",
                "score_dimensions": {
                    "trend": 100.0,
                    "relative_strength": 50.0,
                    "regime": 100.0,
                },
                "source_ids": ["market-msft"],
            }
        ],
        "source_catalog": [
            {
                "id": "market-msft",
                "provider": "twelve-data",
                "source_type": "market",
                "symbols": ["MSFT"],
                "title": "MSFT market data",
                "summary": "MSFT 上漲 2.1%。",
                "url": "https://example.com/msft",
            }
        ],
        "investment_synthesis": {
            "market_view": {
                "regime": "risk-on",
                "macro_view": "利率風險仍需追蹤。",
                "technical_view": "大型科技股動能改善。",
                "risk_chair_view": "市場偏多但保留利率風險。",
                "evidence_refs": ["technical:MSFT:return_20d"],
                "source_ids": ["market-msft"],
            },
            "market_drivers": [
                {
                    "claim": "科技股動能改善。",
                    "causality": "likely",
                    "evidence_refs": ["technical:MSFT:return_20d"],
                    "source_ids": ["market-msft"],
                }
            ],
            "watchlist_view": {
                "summary": "觀察清單風險集中於大型科技股。",
                "risk_level": "medium",
                "source_ids": ["market-msft"],
            },
            "focus_tickers": [
                {
                    "symbol": "MSFT",
                    "ai_stance": "buy",
                    "analyst_views": [
                        {
                            "role": "technical",
                            "status": "supported",
                            "view": "趨勢與相對強弱同步改善。",
                            "evidence_refs": ["technical:MSFT:return_20d"],
                            "source_ids": ["market-msft"],
                        },
                        {
                            "role": "fundamental",
                            "status": "insufficient_evidence",
                            "view": "基本面證據不足。",
                            "evidence_refs": [],
                            "source_ids": [],
                        },
                    ],
                    "bull_case": {
                        "role": "bull",
                        "status": "supported",
                        "view": "趨勢延續可支持偏多觀點。",
                        "evidence_refs": ["technical:MSFT:return_20d"],
                        "source_ids": ["market-msft"],
                    },
                    "bear_case": {
                        "role": "bear",
                        "status": "supported",
                        "view": "利率上行仍可能壓縮估值。",
                        "evidence_refs": ["technical:MSFT:return_20d"],
                        "source_ids": ["market-msft"],
                    },
                    "risk_chair": {
                        "ai_stance": "buy",
                        "quant_alignment": "aligned",
                        "conclusion": "Quant 與 AI 一致偏多。",
                        "unresolved_unknown": "後續基本面仍待確認。",
                        "evidence_refs": ["technical:MSFT:return_20d"],
                        "source_ids": ["market-msft"],
                    },
                }
            ],
            "catalysts": [],
            "risk_summary": [
                {
                    "risk": "長端利率快速上升。",
                    "severity": "high",
                    "source_ids": ["market-msft"],
                }
            ],
            "provider": {
                "name": "groq",
                "model": "openai/gpt-oss-120b",
                "fallback_reason": None,
                "live_api_enabled": True,
            },
        },
        "warnings": [],
    }
    html = render_email_summary(payload)

    assert "市場環境" in html
    assert "報告生成 2026-07-06T17:36:57+08:00" in html
    assert "行情截至 2026-07-02" in html
    assert "宏觀截至 2026-07-01" in html
    assert "上一交易日收盤資料" in html
    assert "不含盤前報價" in html
    assert "上一交易日與市場驅動" in html
    assert "昨夜" not in html
    assert "觀察清單總覽" in html
    assert "風險偏好不均" in html
    assert "持股損益" not in html
    assert "總成本" not in html
    assert "市場投資委員會" in html
    assert "Macro" in html
    assert "Quant/Technical" in html
    assert "Risk Chair" in html
    assert "Technical" in html
    assert "Fundamental" in html
    assert "News/Event" in html
    assert "Bull" in html
    assert "Bear" in html
    assert "基本面證據不足" in html
    assert "證據不足，暫不形成此角色判斷" in html
    assert "角色支撐 4/6" in html
    assert "AI 證據偏弱" not in html
    assert "重點標的委員會" in html
    assert "關鍵分歧與觀察條件" in html
    assert "觀察條件" in html
    assert "失效觀察" in html
    assert "站穩 20 日均線" in html
    assert "跌破 50 日均線" in html
    assert "完整觀察清單" in html
    assert "資料／訊號品質" in html
    assert "relative_strength" not in html
    assert "20日相對報酬差" in html
    assert "6 項中" in html
    assert "分數怎麼看" in html
    assert "趨勢 25%" in html
    assert "資料／訊號品質不是勝率" in html
    assert "風險與資料品質" in html
    assert "https://example.com/msft" in html
    assert "附件" not in html
    assert "404" not in html

    weak_focus = payload["investment_synthesis"]["focus_tickers"][0]
    weak_focus["analyst_views"] = [
        {
            "role": "technical",
            "status": "insufficient_evidence",
            "view": "技術面證據不足。",
            "evidence_refs": [],
            "source_ids": [],
        },
        {
            "role": "fundamental",
            "status": "insufficient_evidence",
            "view": "基本面證據不足。",
            "evidence_refs": [],
            "source_ids": [],
        },
        {
            "role": "news_event",
            "status": "insufficient_evidence",
            "view": "事件證據不足。",
            "evidence_refs": [],
            "source_ids": [],
        },
    ]
    weak_focus["bull_case"] = {
        "role": "bull",
        "status": "insufficient_evidence",
        "view": "多方證據不足。",
        "evidence_refs": [],
        "source_ids": [],
    }
    weak_focus["bear_case"] = {
        "role": "bear",
        "status": "insufficient_evidence",
        "view": "空方證據不足。",
        "evidence_refs": [],
        "source_ids": [],
    }

    weak_html = render_email_summary(payload)

    assert "角色支撐 1/6" in weak_html
    assert "AI 證據偏弱" in weak_html

    payload["source_catalog"].append(
        {
            "id": "fred-vix",
            "provider": "fred",
            "source_type": "macro",
            "symbols": [],
            "title": "VIX",
            "url": "https://example.com/vix",
        }
    )
    weak_focus["analyst_views"][0] = {
        "role": "technical",
        "status": "supported",
        "view": "二十日趨勢仍提供支撐。",
        "evidence_refs": ["technical:MSFT:return_20d"],
        "source_ids": ["market-msft"],
    }
    weak_focus["risk_chair"]["source_ids"] = ["fred-vix"]
    macro_chair_html = render_email_summary(payload)

    assert "角色支撐 1/6" in macro_chair_html
    assert "AI 證據偏弱" in macro_chair_html

    payload["investment_synthesis"]["watchlist_view"]["summary"] = (
        "觀察清單風險證據有限，暫以中性風險處理。"
    )
    payload["investment_synthesis"]["watchlist_view"]["risk_level"] = "high"
    limited_html = render_email_summary(payload)

    assert "整體風險：中（證據有限）" in limited_html
    assert "整體風險：高（證據有限）" not in limited_html

    weak_focus["risk_chair"]["ai_stance"] = "watch"
    weak_focus["analyst_views"][0] = {
        "role": "technical",
        "status": "insufficient_evidence",
        "view": "技術面證據不足。",
        "evidence_refs": [],
        "source_ids": [],
    }
    weak_focus["risk_chair"]["source_ids"] = []
    no_support_html = render_email_summary(payload)

    assert "目前沒有足夠證據形成重點標的" in no_support_html


def test_email_uses_watchlist_quant_stance_without_holdings() -> None:
    assert _effective_quant_stance({"symbol": "MSFT", "quant_stance": "watch"}) == "watch"


def test_spy_score_summary_omits_self_relative_strength() -> None:
    summary = _score_driver_summary(
        {
            "symbol": "SPY",
            "score_dimensions": {
                "trend": 100.0,
                "relative_strength": 100.0,
                "regime": 100.0,
            },
        },
        weekly=False,
    )

    assert "趨勢" in summary
    assert "20日相對報酬差" not in summary
