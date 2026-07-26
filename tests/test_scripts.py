import importlib.util
import json
import sys
from pathlib import Path

from trading_advisor.db import connect_database, initialize_database, insert_report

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

send_report_email = importlib.util.spec_from_file_location(
    "send_report_email",
    ROOT / "scripts/send_report_email.py",
)
assert send_report_email is not None and send_report_email.loader is not None
send_report_email_module = importlib.util.module_from_spec(send_report_email)
send_report_email.loader.exec_module(send_report_email_module)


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


def test_send_report_email_validate_only_does_not_open_delivery_path(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    json_path = tmp_path / "daily.json"
    html_path = tmp_path / "daily.html"
    watchlist_path = tmp_path / "watchlist.yml"
    json_path.write_text(
        json.dumps(
            {
                "report_type": "daily",
                "report_date": "2026-07-10",
                "synthesis": {
                    "provider": {
                        "name": "groq",
                        "model": "openai/gpt-oss-120b",
                        "live_api_enabled": True,
                        "fallback_reason": None,
                    }
                },
                "tickers": [
                    {
                        "symbol": "MSFT",
                        "evidence_sources": [{"provider": "sec"}],
                    }
                ],
            }
        )
    )
    html_path.write_text("<html><body>Daily</body></html>")
    watchlist_path.write_text("tickers:\n  - MSFT\n")

    def fail_delivery(**_kwargs):
        raise AssertionError("validate-only must not deliver email")

    monkeypatch.setattr(send_report_email_module, "deliver_generated_report", fail_delivery)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "send_report_email.py",
            "--report-type",
            "daily",
            "--json-path",
            str(json_path),
            "--html-path",
            str(html_path),
            "--watchlist-path",
            str(watchlist_path),
            "--validate-only",
        ],
    )

    send_report_email_module.main()

    assert capsys.readouterr().out.strip() == "Report readiness validated."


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


def test_send_report_email_passes_previous_payload_to_delivery(
    tmp_path: Path,
    monkeypatch,
    capsys,
) -> None:
    json_path = tmp_path / "daily.json"
    html_path = tmp_path / "daily.html"
    watchlist_path = tmp_path / "watchlist.yml"
    db_path = tmp_path / "app.db"
    json_path.write_text(json.dumps({"report_type": "daily", "report_date": "2026-07-10"}))
    html_path.write_text("<html><body>Daily</body></html>")
    watchlist_path.write_text("tickers:\n  - MSFT\n")
    previous = {"report_type": "daily", "report_date": "2026-07-09", "tickers": []}
    with connect_database(db_path) as conn:
        initialize_database(conn, ROOT / "db/schema.sql")
        insert_report(
            conn,
            report_type="daily",
            report_date="2026-07-09",
            generated_at="2026-07-09T21:00:00+00:00",
            provider_json="{}",
            content_md="",
            content_html="",
            json_payload=json.dumps(previous),
        )

    captured: dict[str, object] = {}

    def fake_deliver(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(send_report_email_module, "deliver_generated_report", fake_deliver)
    monkeypatch.setattr(send_report_email_module, "load_env_file", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "send_report_email.py",
            "--report-type",
            "daily",
            "--json-path",
            str(json_path),
            "--html-path",
            str(html_path),
            "--watchlist-path",
            str(watchlist_path),
            "--db-path",
            str(db_path),
        ],
    )

    send_report_email_module.main()

    assert captured["previous_payload"] == previous
    assert capsys.readouterr().out.strip() == "Email sent."
