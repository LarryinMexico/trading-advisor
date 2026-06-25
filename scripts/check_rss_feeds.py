from __future__ import annotations

import argparse
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit, urlunsplit

from trading_advisor.collectors.rss import collect_rss_url_items
from trading_advisor.settings import load_rss_feed_config, load_symbol_config, load_watchlist


def main() -> None:
    parser = argparse.ArgumentParser(description="Check configured RSS feeds.")
    parser.add_argument("--rss-feeds-path", type=Path, default=Path("config/rss_feeds.yml"))
    parser.add_argument("--watchlist-path", type=Path, default=Path("config/watchlist.yml"))
    parser.add_argument("--symbols-path", type=Path, default=Path("config/symbols.yml"))
    parser.add_argument("--use-live", action="store_true")
    args = parser.parse_args()

    print(summarize_feed_config(args.rss_feeds_path))
    if args.use_live:
        print(
            check_live_feeds(
                rss_feeds_path=args.rss_feeds_path,
                watchlist_path=args.watchlist_path,
                symbols_path=args.symbols_path,
            )
        )


def summarize_feed_config(path: Path) -> str:
    config = load_rss_feed_config(path)
    lines = [f"RSS feeds configured: {len(config.feeds)}"]
    for feed in config.feeds:
        state = "enabled" if feed.enabled else "disabled"
        lines.append(f"- {feed.name}: {state} category={feed.category} url={_redact_url(feed.url)}")
    return "\n".join(lines)


def check_live_feeds(
    *,
    rss_feeds_path: Path,
    watchlist_path: Path,
    symbols_path: Path,
) -> str:
    config = load_rss_feed_config(rss_feeds_path)
    watchlist = load_watchlist(watchlist_path)
    symbols = load_symbol_config(symbols_path)
    lines = ["RSS live check:"]
    for feed in config.feeds:
        if not feed.enabled:
            lines.append(f"- {feed.name}: skipped disabled")
            continue
        try:
            items = collect_rss_url_items(
                feed.url,
                watchlist=watchlist.tickers,
                aliases_by_symbol=symbols.aliases_by_symbol,
                feed_name=feed.name,
                category=feed.category,
            )
        except (OSError, TimeoutError, ValueError) as exc:
            lines.append(f"- {feed.name}: failed {exc}")
            continue
        lines.append(f"- {feed.name}: ok matched_items={len(items)}")
    return "\n".join(lines)


def _redact_url(url: str) -> str:
    parts = urlsplit(url)
    redacted_query = "&".join(
        f"{key}={'***' if _is_sensitive_key(key) else value}"
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, redacted_query, parts.fragment))


def _is_sensitive_key(key: str) -> bool:
    return key.lower() in {"key", "api_key", "apikey", "token", "secret"}


if __name__ == "__main__":
    main()
