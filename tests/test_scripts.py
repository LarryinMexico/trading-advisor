import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

check_rss_feeds = importlib.util.spec_from_file_location(
    "check_rss_feeds",
    ROOT / "scripts/check_rss_feeds.py",
)
assert check_rss_feeds is not None and check_rss_feeds.loader is not None
check_rss_feeds_module = importlib.util.module_from_spec(check_rss_feeds)
check_rss_feeds.loader.exec_module(check_rss_feeds_module)

run_daily = importlib.util.spec_from_file_location("run_daily", ROOT / "scripts/run_daily.py")
assert run_daily is not None and run_daily.loader is not None
run_daily_module = importlib.util.module_from_spec(run_daily)
run_daily.loader.exec_module(run_daily_module)


def test_rss_health_summary_does_not_include_secret_values(tmp_path: Path) -> None:
    path = tmp_path / "rss_feeds.yml"
    path.write_text(
        """
feeds:
  - name: private-feed
    url: https://example.test/feed.xml?token=secret-token
    enabled: true
    category: news
"""
    )

    summary = check_rss_feeds_module.summarize_feed_config(path)

    assert "private-feed" in summary
    assert "enabled" in summary
    assert "secret-token" not in summary
    assert "token=***" in summary


def test_manual_daily_summary_lists_outputs_and_synthesis_status(tmp_path: Path) -> None:
    summary = run_daily_module.build_daily_command_summary(
        json_path=tmp_path / "daily.json",
        html_path=tmp_path / "daily.html",
        synthesis_status="Synthesis provider=groq model=openai/gpt-oss-120b fallback=none",
    )

    assert str(tmp_path / "daily.json") in summary
    assert str(tmp_path / "daily.html") in summary
    assert "fallback=none" in summary
