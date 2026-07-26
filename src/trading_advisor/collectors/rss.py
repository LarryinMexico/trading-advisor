from __future__ import annotations

import re
import sqlite3
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import unescape
from pathlib import Path

from trading_advisor.models import SourceItem
from trading_advisor.net import RetryPolicy, cached_fetch, http_get_text

RSS_CACHE_TTL_SECONDS = 30 * 60


class RssError(ValueError):
    """Raised when an RSS/Atom feed cannot be parsed.

    Subclasses ValueError (not the SyntaxError that ET.ParseError otherwise
    raises) so it is caught by the same `except (OSError, TimeoutError,
    ValueError)` guards callers already use around feed collection.
    """


def parse_rss_xml(
    *,
    feed_name: str,
    xml_text: str,
    watchlist: list[str],
    aliases_by_symbol: dict[str, tuple[str, ...]] | None = None,
    category: str = "news",
    fetched_at: str | None = None,
) -> list[SourceItem]:
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise RssError(f"RSS feed {feed_name!r} contains malformed XML: {exc}") from exc
    items: list[SourceItem] = []
    elements = root.findall("./channel/item")
    is_atom = root.tag.endswith("feed")
    if is_atom:
        elements = root.findall("{http://www.w3.org/2005/Atom}entry")
    for element in elements:
        item = _parse_feed_element(
            feed_name,
            element,
            watchlist,
            aliases_by_symbol=aliases_by_symbol or {},
            category=category,
            is_atom=is_atom,
            fetched_at=fetched_at,
        )
        if item is not None:
            items.append(item)
    return items


def load_rss_xml_path_items(
    path: Path,
    *,
    watchlist: list[str],
    aliases_by_symbol: dict[str, tuple[str, ...]] | None = None,
    category: str = "news",
    fetched_at: str | None = None,
) -> list[SourceItem]:
    return parse_rss_xml(
        feed_name=path.stem,
        xml_text=path.read_text(),
        watchlist=watchlist,
        aliases_by_symbol=aliases_by_symbol,
        category=category,
        fetched_at=fetched_at,
    )


def collect_rss_url_items(
    url: str,
    *,
    watchlist: list[str],
    aliases_by_symbol: dict[str, tuple[str, ...]] | None = None,
    feed_name: str | None = None,
    category: str = "news",
    timeout: float = 10.0,
    conn: sqlite3.Connection | None = None,
    cache_ttl_seconds: int = RSS_CACHE_TTL_SECONDS,
) -> list[SourceItem]:
    resolved_feed_name = feed_name or _feed_name_from_url(url)

    def _fetch() -> bytes:
        return http_get_text(
            url,
            headers={"User-Agent": "trading-advisor/0.1 local research"},
            timeout=timeout,
            policy=RetryPolicy(),
        ).encode("utf-8")

    result = cached_fetch(
        conn,
        provider=f"rss:{resolved_feed_name}",
        cache_key=f"rss:{resolved_feed_name}:{url}",
        fetch=_fetch,
        ttl_seconds=cache_ttl_seconds,
    )
    xml_text = result.body.decode("utf-8")
    return parse_rss_xml(
        feed_name=resolved_feed_name,
        xml_text=xml_text,
        watchlist=watchlist,
        aliases_by_symbol=aliases_by_symbol,
        category=category,
    )


def _parse_feed_element(
    feed_name: str,
    element: ET.Element,
    watchlist: list[str],
    *,
    aliases_by_symbol: dict[str, tuple[str, ...]],
    category: str,
    is_atom: bool,
    fetched_at: str | None,
) -> SourceItem | None:
    if is_atom:
        title = _atom_text(element, "title")
        description = _clean_text(_atom_text(element, "summary") or _atom_text(element, "content"))
        link = _atom_link(element)
        guid = _atom_text(element, "id") or _slug(title)
        published_at = _atom_text(element, "updated") or _atom_text(element, "published")
    else:
        title = _text(element, "title")
        description = _clean_text(_text(element, "description"))
        link = _text(element, "link") or None
        guid = _text(element, "guid") or _slug(title)
        published_at = _parse_pub_date(_text(element, "pubDate"))
    text_for_symbols = f"{title} {description}"
    symbols = _tag_symbols(text_for_symbols, watchlist, aliases_by_symbol=aliases_by_symbol)
    if not symbols and category == "macro":
        symbols = {"SPY", "QQQ", "TLT"}.intersection(watchlist)
    if not symbols:
        return None

    summary = _summary(title, description)
    normalized_feed_name = _slug(feed_name)
    return SourceItem(
        id=f"rss-{normalized_feed_name}-{_slug(guid)}",
        source_type="news",
        provider=f"rss:{feed_name}",
        external_id=guid,
        url=link,
        title=title,
        published_at=published_at,
        fetched_at=fetched_at or datetime.now().astimezone().isoformat(timespec="seconds"),
        summary=summary,
        symbols=tuple(sorted(symbols)),
        raw={
            "feed_name": feed_name,
            "guid": guid,
            "title": title,
            "link": link,
            "published_at": published_at,
            "description": description,
            "category": category,
            "format": "atom" if is_atom else "rss",
        },
    )


def _tag_symbols(
    text: str,
    watchlist: list[str],
    *,
    aliases_by_symbol: dict[str, tuple[str, ...]],
) -> set[str]:
    lower_text = text.lower()
    found: set[str] = set()
    for symbol in watchlist:
        normalized = symbol.strip().upper()
        if not normalized:
            continue
        if re.search(rf"(?<![A-Z0-9]){re.escape(normalized)}(?![A-Z0-9])", text):
            found.add(normalized)
            continue
        for alias in aliases_by_symbol.get(normalized, ()):
            if alias.lower() in lower_text:
                found.add(normalized)
                break
    return found


def _summary(title: str, description: str) -> str:
    if description:
        return f"{title}. {description}"
    return title


def _clean_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", unescape(value))
    return " ".join(text.split())


def _text(element: ET.Element, child_name: str) -> str:
    child = element.find(child_name)
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _atom_text(element: ET.Element, child_name: str) -> str:
    child = element.find(f"{{http://www.w3.org/2005/Atom}}{child_name}")
    if child is None or child.text is None:
        return ""
    return child.text.strip()


def _atom_link(element: ET.Element) -> str | None:
    links = element.findall("{http://www.w3.org/2005/Atom}link")
    for link in links:
        if link.attrib.get("rel", "alternate") == "alternate" and link.attrib.get("href"):
            return link.attrib["href"]
    return links[0].attrib.get("href") if links else None


def _parse_pub_date(value: str) -> str | None:
    if not value:
        return None
    try:
        return parsedate_to_datetime(value).isoformat()
    except (TypeError, ValueError):
        return value


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "item"


def _feed_name_from_url(url: str) -> str:
    cleaned = re.sub(r"^https?://", "", url).strip("/")
    return _slug(cleaned)
