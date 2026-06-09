from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


@dataclass(frozen=True)
class WatchlistConfig:
    tickers: list[str]


@dataclass(frozen=True)
class SymbolConfig:
    aliases_by_symbol: dict[str, tuple[str, ...]]
    company_name_by_symbol: dict[str, str]


@dataclass(frozen=True)
class RssFeedConfig:
    feeds: list[str]


@dataclass(frozen=True)
class ProviderDefinition:
    name: str
    api_key_env: str | None = None
    base_url: str | None = None
    base_url_env: str | None = None
    max_requests_per_run: int = 0


@dataclass(frozen=True)
class ProviderConfig:
    live_api_enabled: bool
    default_llm_provider: str
    providers: dict[str, ProviderDefinition]


@dataclass(frozen=True)
class ReportConfig:
    report_type: str
    output_dir: str
    timezone: str
    default_horizon: str
    min_confidence: float


def _load_yaml(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text()) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a YAML mapping")
    return data


def load_watchlist(path: Path) -> WatchlistConfig:
    data = _load_yaml(path)
    tickers = data.get("tickers", [])
    if not isinstance(tickers, list) or not all(isinstance(item, str) for item in tickers):
        raise ValueError("watchlist tickers must be a list of strings")
    normalized = [ticker.strip().upper() for ticker in tickers if ticker.strip()]
    return WatchlistConfig(tickers=normalized)


def load_symbol_config(path: Path) -> SymbolConfig:
    data = _load_yaml(path)
    symbols_data = data.get("symbols", {})
    if not isinstance(symbols_data, dict):
        raise ValueError("symbols must be a mapping")

    aliases_by_symbol: dict[str, tuple[str, ...]] = {}
    company_name_by_symbol: dict[str, str] = {}
    for raw_symbol, raw_config in symbols_data.items():
        symbol = str(raw_symbol).strip().upper()
        if not symbol:
            continue
        if not isinstance(raw_config, dict):
            raise ValueError(f"symbol config for {symbol} must be a mapping")
        company_name = str(raw_config.get("company_name", symbol)).strip() or symbol
        raw_aliases = raw_config.get("aliases", [])
        if not isinstance(raw_aliases, list) or not all(
            isinstance(alias, str) for alias in raw_aliases
        ):
            raise ValueError(f"aliases for {symbol} must be a list of strings")
        aliases = tuple(alias.strip() for alias in raw_aliases if alias.strip())
        aliases_by_symbol[symbol] = aliases
        company_name_by_symbol[symbol] = company_name
    return SymbolConfig(
        aliases_by_symbol=aliases_by_symbol,
        company_name_by_symbol=company_name_by_symbol,
    )


def load_rss_feed_config(path: Path) -> RssFeedConfig:
    data = _load_yaml(path)
    feeds = data.get("feeds", [])
    if not isinstance(feeds, list) or not all(isinstance(feed, str) for feed in feeds):
        raise ValueError("feeds must be a list of strings")
    return RssFeedConfig(feeds=[feed.strip() for feed in feeds if feed.strip()])


def load_provider_config(path: Path) -> ProviderConfig:
    data = _load_yaml(path)
    providers_data = data.get("providers", {})
    if not isinstance(providers_data, dict):
        raise ValueError("providers must be a mapping")

    providers: dict[str, ProviderDefinition] = {}
    for name, raw in providers_data.items():
        if not isinstance(name, str) or not isinstance(raw, dict):
            raise ValueError("provider entries must be mappings keyed by provider name")
        if name.lower() == "openai":
            raise ValueError("OpenAI providers are outside this project boundary")
        providers[name] = ProviderDefinition(
            name=name,
            api_key_env=_optional_str(raw.get("api_key_env")),
            base_url=_optional_str(raw.get("base_url")),
            base_url_env=_optional_str(raw.get("base_url_env")),
            max_requests_per_run=int(raw.get("max_requests_per_run", 0)),
        )

    default_provider = str(data.get("default_llm_provider", "groq"))
    if default_provider not in providers:
        raise ValueError(f"default provider {default_provider!r} is not configured")

    return ProviderConfig(
        live_api_enabled=bool(data.get("live_api_enabled", False)),
        default_llm_provider=default_provider,
        providers=providers,
    )


def load_report_config(path: Path) -> ReportConfig:
    data = _load_yaml(path)
    return ReportConfig(
        report_type=str(data.get("report_type", "sample")),
        output_dir=str(data.get("output_dir", "output")),
        timezone=str(data.get("timezone", "Asia/Taipei")),
        default_horizon=str(data.get("default_horizon", "swing")),
        min_confidence=float(data.get("min_confidence", 0.0)),
    )


def _optional_str(value: object) -> str | None:
    if value is None:
        return None
    return str(value)
