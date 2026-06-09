# Operations

V0 is local and manually triggered.

## Commands

```bash
uv sync --all-extras --dev
uv run pytest -q
uv run ruff check .
uv run ruff format --check .
uv run python -m trading_advisor.pipelines.sample_report
uv run python -m trading_advisor.pipelines.daily_report
uv run python -m trading_advisor.pipelines.daily_report --stooq-csv-dir tests/fixtures/stooq
uv run python -m trading_advisor.pipelines.daily_report --rss-xml-path tests/fixtures/rss/market_news.xml
```

## Optional live data

The Stooq adapter can download daily CSV data without an API key:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-stooq-live
```

Live downloads are opt-in. The default command remains fixture-driven.

RSS live feeds are also opt-in:

```bash
uv run python -m trading_advisor.pipelines.daily_report --rss-url https://example.com/feed.xml
```

Persistent RSS feed URLs can be stored in `config/rss_feeds.yml`. Ticker aliases used to tag
RSS items are configured in `config/symbols.yml`.

To fetch URLs from `config/rss_feeds.yml`, opt in explicitly:

```bash
uv run python -m trading_advisor.pipelines.daily_report --use-config-rss-feeds
```

The default daily command does not fetch configured RSS feeds.

## Secrets

Do not commit `.env` or provider keys. OpenAI API keys are outside the project boundary.

## Scheduling

Codex Automation is explicitly out of scope. GitHub Actions or local cron may be considered
after the fixture-driven and local daily report paths are stable.
