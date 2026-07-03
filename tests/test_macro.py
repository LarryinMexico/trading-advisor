from trading_advisor.collectors.bls import parse_bls_calendar, request_bls_calendar
from trading_advisor.collectors.fred import parse_fred_observations


def test_fred_observations_skip_missing_values_and_keep_latest_change() -> None:
    item = parse_fred_observations(
        "DGS10",
        "10-Year Treasury Yield",
        {
            "observations": [
                {"date": "2026-06-30", "value": "4.31"},
                {"date": "2026-06-27", "value": "."},
                {"date": "2026-06-26", "value": "4.25"},
            ]
        },
        fetched_at="2026-07-01T08:00:00+08:00",
    )

    assert item.provider == "fred"
    assert item.raw["latest_value"] == 4.31
    assert item.raw["change"] == 0.06
    assert item.published_at == "2026-06-30"
    assert item.id == "fred-dgs10-2026-06-30-asof-2026-07-01"
    assert item.raw["observed_at"] == "2026-07-01T08:00:00+08:00"


def test_bls_calendar_keeps_only_market_relevant_events() -> None:
    items = parse_bls_calendar(
        """BEGIN:VCALENDAR
BEGIN:VEVENT
DTSTART:20260714T123000Z
SUMMARY:Consumer Price Index
URL:https://www.bls.gov/cpi/
END:VEVENT
BEGIN:VEVENT
DTSTART:20260715T123000Z
SUMMARY:County Employment and Wages
URL:https://www.bls.gov/cew/
END:VEVENT
END:VCALENDAR
""",
        window_start="2026-07-10",
        window_end="2026-07-17",
        fetched_at="2026-07-10T08:00:00+08:00",
    )

    assert len(items) == 1
    assert items[0].title == "Consumer Price Index"
    assert items[0].provider == "bls"


def test_bls_request_uses_download_endpoint_and_contact_user_agent(monkeypatch) -> None:
    captured: dict[str, object] = {}

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            return b"BEGIN:VCALENDAR\nEND:VCALENDAR\n"

    def fake_urlopen(request, *, timeout):
        captured["url"] = request.full_url
        captured["user_agent"] = request.get_header("User-agent")
        captured["timeout"] = timeout
        return Response()

    monkeypatch.setenv("SEC_USER_AGENT", "trading-advisor/0.1 contact@example.com")
    monkeypatch.setattr("trading_advisor.collectors.bls.urlopen", fake_urlopen)

    text = request_bls_calendar(timeout=12)

    assert captured == {
        "url": "https://www.bls.gov/schedule/news_release/bls.ics?download=1",
        "user_agent": "trading-advisor/0.1 contact@example.com",
        "timeout": 12,
    }
    assert text.startswith("BEGIN:VCALENDAR")
