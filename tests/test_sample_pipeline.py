from pathlib import Path

from trading_advisor.pipelines.sample_report import run_sample_report

ROOT = Path(__file__).resolve().parents[1]


def test_sample_report_pipeline_writes_json_markdown_and_html(tmp_path: Path) -> None:
    result = run_sample_report(
        fixture_path=ROOT / "tests/fixtures/sample_report/source_items.json",
        output_dir=tmp_path,
        db_path=tmp_path / "app.db",
        report_date="2026-06-08",
    )

    assert result.json_path.exists()
    assert result.markdown_path.exists()
    assert result.html_path.exists()
    assert '"report_type": "sample"' in result.json_path.read_text()
    assert "| Symbol | Stance | Horizon | Confidence |" in result.markdown_path.read_text()
    assert 'class="watchlist-table"' in result.html_path.read_text()
