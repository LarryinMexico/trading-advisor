from pathlib import Path

from trading_advisor.analytics.scoring import STRATEGIC_WEIGHTS, TACTICAL_WEIGHTS

ROOT = Path(__file__).resolve().parents[1]


def test_readme_documents_current_quant_contract() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")

    assert "## How Quant Scores Work" in readme
    assert "trend, breadth, credit, rates, volatility, and sectors" in readme
    assert "`score >= 2` is `risk-on`" in readme
    assert "`score <= -2` is `risk-off`" in readme
    assert "coverage is below `0.75`" in readme
    assert "not a probability of profit" in readme
    assert "heuristic" in readme

    for name, weight in TACTICAL_WEIGHTS.items():
        assert f"| `{name}` | {weight:.0%} |" in readme
    for name, weight in STRATEGIC_WEIGHTS.items():
        assert f"| `{name}` | {weight:.0%} |" in readme
