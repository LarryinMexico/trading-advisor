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

run_weekly = importlib.util.spec_from_file_location(
    "run_weekly",
    ROOT / "scripts/run_weekly.py",
)
assert run_weekly is not None and run_weekly.loader is not None
run_weekly_module = importlib.util.module_from_spec(run_weekly)
run_weekly.loader.exec_module(run_weekly_module)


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


def test_manual_weekly_summary_lists_outputs_and_synthesis_status(tmp_path: Path) -> None:
    summary = run_weekly_module.build_weekly_command_summary(
        json_path=tmp_path / "weekly.json",
        html_path=tmp_path / "weekly.html",
        synthesis_status="Synthesis provider=groq model=openai/gpt-oss-120b fallback=none",
    )

    assert str(tmp_path / "weekly.json") in summary
    assert str(tmp_path / "weekly.html") in summary
    assert "fallback=none" in summary


def test_rss_live_check_continues_after_one_feed_fails(
    tmp_path: Path,
    monkeypatch,
) -> None:
    feeds_path = tmp_path / "rss_feeds.yml"
    feeds_path.write_text(
        """
feeds:
  - name: broken
    url: https://example.test/broken.xml
    enabled: true
    category: news
  - name: working
    url: https://example.test/working.xml
    enabled: true
    category: news
"""
    )

    def fake_collect(url: str, **_kwargs):
        if "broken" in url:
            raise OSError("network failure")
        return [object()]

    monkeypatch.setattr(check_rss_feeds_module, "collect_rss_url_items", fake_collect)
    summary = check_rss_feeds_module.check_live_feeds(
        rss_feeds_path=feeds_path,
        watchlist_path=ROOT / "config/watchlist.yml",
        symbols_path=ROOT / "config/symbols.yml",
    )

    assert "- broken: failed network failure" in summary
    assert "- working: ok matched_items=1" in summary
