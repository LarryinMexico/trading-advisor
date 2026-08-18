import re
from pathlib import Path

from trading_advisor.analytics.scoring import STRATEGIC_WEIGHTS, TACTICAL_WEIGHTS
from trading_advisor.settings import load_provider_config, load_watchlist

ROOT = Path(__file__).resolve().parents[1]
DOC_PATHS = (ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md")))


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


def test_docs_never_hardcode_a_stale_watchlist_ticker_count() -> None:
    """Guards against doc drift like docs/prompt-contracts.md once claiming

    "All 20 tickers" after config/watchlist.yml was trimmed to 16. Any
    "N tickers" phrase in the docs must match the current watchlist length.
    """
    watchlist_count = len(load_watchlist(ROOT / "config/watchlist.yml").tickers)
    pattern = re.compile(r"\b(\d+)\s+tickers\b")

    for doc_path in DOC_PATHS:
        text = doc_path.read_text(encoding="utf-8")
        for match in pattern.finditer(text):
            count = int(match.group(1))
            assert count == watchlist_count, (
                f"{doc_path.name} claims {count} tickers but "
                f"config/watchlist.yml currently has {watchlist_count}"
            )


def test_docs_agree_with_the_configured_default_llm_provider() -> None:
    """Guards against docs and config drifting apart on which provider runs by default.

    The default has moved in both directions -- Groq -> Gemini when batching
    promised full-watchlist coverage, then back to Groq on 2026-08-10 when
    Gemini's free tier turned out to cap generate_content at 20 requests a day.
    Both provider names must stay documented either way, since the fallback
    chain still involves both.
    """
    default_provider = load_provider_config(ROOT / "config/providers.yml").default_llm_provider
    assert default_provider == "groq"

    for doc_path in (ROOT / "README.md", ROOT / "docs/architecture.md", ROOT / "docs/ops.md"):
        text = doc_path.read_text(encoding="utf-8").lower()
        for provider in ("groq", "gemini"):
            assert provider in text, f"{doc_path.name} never mentions {provider}"


def test_docs_describe_the_current_per_ticker_synthesis_schema() -> None:
    """Guards against the Phase 4c drift this session fixed: docs describing the

    retired focus_tickers[<=3]/analyst_views committee schema after
    llm/investment_synthesis.py moved to a flat per_ticker[] array.
    """
    synthesis_module = (ROOT / "src/trading_advisor/llm/investment_synthesis.py").read_text(
        encoding="utf-8"
    )
    assert '"per_ticker"' in synthesis_module
    assert '"focus_tickers"' not in synthesis_module

    contracts = (ROOT / "docs/prompt-contracts.md").read_text(encoding="utf-8")
    schemas = (ROOT / "docs/schemas.md").read_text(encoding="utf-8")
    assert "per_ticker" in contracts
    assert "per_ticker" in schemas
    # focus_tickers may still appear as explicit "this was retired" context (both
    # docs do this deliberately), but never inside a fenced code block, which
    # would mean it's being presented as the current live schema shape.
    for doc_path, text in (
        (ROOT / "docs/prompt-contracts.md", contracts),
        (ROOT / "docs/schemas.md", schemas),
    ):
        for block in re.findall(r"```.*?```", text, flags=re.DOTALL):
            assert "focus_tickers" not in block, (
                f"{doc_path.name} shows focus_tickers inside a code sample"
            )


def test_docs_do_not_reference_the_renamed_llm_model_check_script() -> None:
    script_dir = ROOT / "scripts"
    assert (script_dir / "check_llm_models.py").exists()
    assert not (script_dir / "check_groq_models.py").exists()

    for doc_path in DOC_PATHS:
        text = doc_path.read_text(encoding="utf-8")
        assert "check_groq_models.py" not in text, f"{doc_path.name} references the renamed script"


def test_ops_docs_mention_the_gemini_api_key_secret() -> None:
    ops = (ROOT / "docs/ops.md").read_text(encoding="utf-8")

    assert "GEMINI_API_KEY" in ops


def test_architecture_docs_mention_the_retry_and_cache_layer() -> None:
    assert (ROOT / "src/trading_advisor/net/retry.py").exists()
    assert (ROOT / "src/trading_advisor/net/http_cache.py").exists()

    architecture = (ROOT / "docs/architecture.md").read_text(encoding="utf-8")
    assert "retry" in architecture.lower()
    assert "cache" in architecture.lower()
