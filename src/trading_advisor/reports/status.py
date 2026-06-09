from __future__ import annotations


def synthesis_status_line(payload: dict[str, object]) -> str:
    provider = _synthesis_provider(payload)
    name = str(provider.get("name", "unknown"))
    model = str(provider.get("model", "unknown"))
    fallback = provider.get("fallback_reason")
    fallback_text = "none" if fallback in {None, ""} else str(fallback)
    return f"Synthesis provider={name} model={model} fallback={fallback_text}"


def _synthesis_provider(payload: dict[str, object]) -> dict[str, object]:
    synthesis = payload.get("synthesis")
    if not isinstance(synthesis, dict):
        return {}
    provider = synthesis.get("provider")
    if not isinstance(provider, dict):
        return {}
    return provider
