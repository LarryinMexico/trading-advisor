from __future__ import annotations

# Occasional repairs are routine (a weaker model drifting on one field);
# a run this far past that turns the repair layer from daily plumbing into a
# genuine model-quality signal worth flagging to the reader.
REPAIR_COUNT_WARNING_THRESHOLD = 5


def synthesis_status_line(payload: dict[str, object]) -> str:
    provider = _synthesis_provider(payload)
    name = str(provider.get("name", "unknown"))
    model = str(provider.get("model", "unknown"))
    fallback = provider.get("fallback_reason")
    fallback_text = "none" if fallback in {None, ""} else str(fallback)
    return f"Synthesis provider={name} model={model} fallback={fallback_text}"


def repair_count_warning(payload: dict[str, object]) -> str | None:
    """A user-facing warning when this run's LLM repair_count crosses the threshold.

    Returns None when there's nothing to flag (no live synthesis this run, or a
    repair_count within the normal range), so callers can unconditionally
    append the result to `payload["warnings"]`.
    """
    synthesis = payload.get("synthesis")
    if not isinstance(synthesis, dict):
        return None
    repair_count = synthesis.get("repair_count")
    if not isinstance(repair_count, int) or repair_count < REPAIR_COUNT_WARNING_THRESHOLD:
        return None
    provider = _synthesis_provider(payload)
    model = provider.get("model", "unknown")
    return f"模型輸出修復次數偏高（{repair_count} 次，模型 {model}），可能反映模型品質下降。"


def run_telemetry_line(
    payload: dict[str, object],
    *,
    synthesis: dict[str, object] | None = None,
) -> str:
    """Compact per-run diagnostic summary: LLM repairs/requests plus data-provider health.

    Surfaces `provider_run`/`data_health` telemetry that is written into the
    report payload every run but was otherwise never displayed anywhere --
    the SQLite `provider_run` table in particular is write-only without this.

    `synthesis` defaults to `payload["synthesis"]` but callers that already
    resolved it (investment_synthesis vs. legacy synthesis fallback) should
    pass it explicitly rather than relying on that default.
    """
    if synthesis is None:
        synthesis = payload.get("synthesis")
    llm_parts = []
    if isinstance(synthesis, dict):
        repair_count = synthesis.get("repair_count")
        if isinstance(repair_count, int):
            llm_parts.append(f"repairs={repair_count}")
        requests_used = synthesis.get("requests_used")
        if isinstance(requests_used, int):
            llm_parts.append(f"llm_requests={requests_used}")
    provider_parts = []
    for entry in payload.get("data_health", []):
        if not isinstance(entry, dict):
            continue
        provider = str(entry.get("provider", "unknown"))
        requests_used = entry.get("requests_used")
        succeeded = entry.get("succeeded_count")
        if not isinstance(requests_used, int) or not isinstance(succeeded, int):
            continue
        # succeeded_count can exceed requests_used when a cache hit satisfies a
        # request without counting against the live-request budget (see
        # net/http_cache.py); that gap is this run's cache-served count.
        cache_served = max(0, succeeded - requests_used)
        provider_parts.append(f"{provider}(req={requests_used},cache={cache_served})")
    segments = []
    if llm_parts:
        segments.append(" ".join(llm_parts))
    if provider_parts:
        segments.append("providers: " + ", ".join(provider_parts))
    return "Run telemetry: " + ("; ".join(segments) if segments else "no data")


def _synthesis_provider(payload: dict[str, object]) -> dict[str, object]:
    synthesis = payload.get("synthesis")
    if not isinstance(synthesis, dict):
        return {}
    provider = synthesis.get("provider")
    if not isinstance(provider, dict):
        return {}
    return provider
