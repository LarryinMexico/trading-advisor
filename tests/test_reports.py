from pathlib import Path

from trading_advisor.collectors.fixtures import load_fixture_source_items
from trading_advisor.reports.builder import build_sample_report_payload, validate_report_payload
from trading_advisor.reports.render_email_summary import render_email_summary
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
    assert "| Symbol | Stance | Horizon | Confidence | Rationale | Evidence | Risks |" in markdown
    assert 'class="watchlist-table"' in html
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


def test_email_summary_is_concise_and_points_to_attachments() -> None:
    items = load_fixture_source_items(ROOT / "tests/fixtures/sample_report/source_items.json")
    payload = build_sample_report_payload(items, report_date="2026-06-08")
    payload["tickers"][0]["evidence"] = ["Long evidence detail " * 80]
    payload["tickers"][0]["rationale"] = "Short rationale."
    payload["synthesis"] = {
        "executive_summary": "Concise synthesis.",
        "key_points": ["Point one.", "Point two."],
        "risk_notes": ["Risk one."],
        "provider": {
            "name": "groq",
            "model": "openai/gpt-oss-120b",
            "fallback_reason": None,
        },
    }

    html = render_email_summary(payload)

    assert "Concise email digest" in html
    assert "Full evidence is attached as HTML and JSON" in html
    assert "Short rationale." in html
    assert "Long evidence detail Long evidence detail" not in html
