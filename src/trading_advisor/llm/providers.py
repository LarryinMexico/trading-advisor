from __future__ import annotations

from dataclasses import dataclass

from trading_advisor.settings import ProviderConfig, ProviderDefinition


@dataclass(frozen=True)
class SelectedProvider:
    name: str
    definition: ProviderDefinition
    live_api_enabled: bool

    @property
    def can_call_live_api(self) -> bool:
        return self.live_api_enabled and self.definition.max_requests_per_run > 0


def select_default_provider(config: ProviderConfig) -> SelectedProvider:
    return SelectedProvider(
        name=config.default_llm_provider,
        definition=config.providers[config.default_llm_provider],
        live_api_enabled=config.live_api_enabled,
    )
