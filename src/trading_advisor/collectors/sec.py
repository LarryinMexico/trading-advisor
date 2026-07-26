from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError

from trading_advisor.analytics.fundamentals import build_fundamental_snapshot
from trading_advisor.models import FundamentalSnapshot, SourceItem
from trading_advisor.net import RetryExhaustedError, RetryPolicy, http_get_json

SEC_BASE_URL = "https://data.sec.gov"


class SecConfigError(ValueError):
    """Raised when SEC live access is requested without required guardrails."""


@dataclass(frozen=True)
class SecSourceResult:
    items: list[SourceItem]
    warnings: list[str]
    fundamentals: list[FundamentalSnapshot] = field(default_factory=list)


def normalize_cik(value: str) -> str:
    digits = "".join(character for character in str(value) if character.isdigit())
    if not digits:
        raise ValueError("CIK must contain digits")
    return digits.zfill(10)


def load_sec_fixture_items(
    *,
    symbol: str,
    cik: str,
    submissions_path: Path,
    companyfacts_path: Path,
    forms: tuple[str, ...],
    lookback_days: int,
    as_of_date: str,
    fetched_at: str | None = None,
) -> list[SourceItem]:
    submissions = _load_json(submissions_path)
    companyfacts = _load_json(companyfacts_path)
    return [
        *_parse_submissions(
            symbol=symbol,
            cik=cik,
            submissions=submissions,
            forms=forms,
            lookback_days=lookback_days,
            as_of_date=as_of_date,
            fetched_at=fetched_at,
        ),
        *_parse_companyfacts(
            symbol=symbol,
            cik=cik,
            companyfacts=companyfacts,
            fetched_at=fetched_at,
        ),
    ]


def load_sec_fixture_dir_items(
    *,
    symbols_to_cik: dict[str, str],
    submissions_dir: Path,
    companyfacts_dir: Path,
    forms: tuple[str, ...],
    lookback_days: int,
    as_of_date: str,
    fetched_at: str | None = None,
) -> SecSourceResult:
    items: list[SourceItem] = []
    warnings: list[str] = []
    for symbol, cik in symbols_to_cik.items():
        normalized_symbol = symbol.lower()
        submissions_path = submissions_dir / f"submissions_{normalized_symbol}.json"
        companyfacts_path = companyfacts_dir / f"companyfacts_{normalized_symbol}.json"
        if not submissions_path.exists() or not companyfacts_path.exists():
            warnings.append(f"SEC fixture missing for {symbol}.")
            continue
        items.extend(
            load_sec_fixture_items(
                symbol=symbol,
                cik=cik,
                submissions_path=submissions_path,
                companyfacts_path=companyfacts_path,
                forms=forms,
                lookback_days=lookback_days,
                as_of_date=as_of_date,
                fetched_at=fetched_at,
            )
        )
    return SecSourceResult(items=items, warnings=warnings)


def collect_sec_live_items(
    *,
    symbol: str,
    cik: str,
    forms: tuple[str, ...] = ("10-K", "10-Q", "8-K"),
    lookback_days: int = 30,
    as_of_date: str | None = None,
    timeout: float = 20.0,
) -> list[SourceItem]:
    return collect_sec_live_result(
        symbol=symbol,
        cik=cik,
        forms=forms,
        lookback_days=lookback_days,
        as_of_date=as_of_date,
        timeout=timeout,
        include_companyfacts=True,
    ).items


def collect_sec_live_result(
    *,
    symbol: str,
    cik: str,
    forms: tuple[str, ...] = ("10-K", "10-Q", "8-K"),
    lookback_days: int = 30,
    as_of_date: str | None = None,
    timeout: float = 20.0,
    include_companyfacts: bool = True,
) -> SecSourceResult:
    user_agent = os.environ.get("SEC_USER_AGENT", "").strip()
    if not user_agent:
        raise SecConfigError("SEC_USER_AGENT is required for SEC live access")
    max_requests = int(
        os.environ.get(
            "MAX_SEC_REQUESTS_PER_RUN",
            os.environ.get("MAX_PROVIDER_REQUESTS_PER_RUN", "0"),
        )
        or "0"
    )
    required_requests = 2 if include_companyfacts else 1
    if max_requests < required_requests:
        raise SecConfigError(
            f"MAX_SEC_REQUESTS_PER_RUN must be at least {required_requests} for SEC live access"
        )

    normalized_cik = normalize_cik(cik)
    items: list[SourceItem] = []
    warnings: list[str] = []
    fundamentals: list[FundamentalSnapshot] = []
    try:
        submissions = _request_json(
            f"{SEC_BASE_URL}/submissions/CIK{normalized_cik}.json",
            user_agent=user_agent,
            timeout=timeout,
        )
    except SecConfigError:
        warnings.append(f"SEC submissions unavailable for {symbol}.")
    else:
        items.extend(
            _parse_submissions(
                symbol=symbol,
                cik=normalized_cik,
                submissions=submissions,
                forms=forms,
                lookback_days=lookback_days,
                as_of_date=as_of_date or date.today().isoformat(),
                fetched_at=None,
            )
        )
    if include_companyfacts:
        try:
            companyfacts = _request_json(
                f"{SEC_BASE_URL}/api/xbrl/companyfacts/CIK{normalized_cik}.json",
                user_agent=user_agent,
                timeout=timeout,
            )
        except SecConfigError:
            warnings.append(f"SEC companyfacts unavailable for {symbol}.")
        else:
            period_end_hint = _latest_financial_period(
                submissions if "submissions" in locals() else {},
                as_of_date=as_of_date or date.today().isoformat(),
            )
            snapshot = build_fundamental_snapshot(
                symbol,
                companyfacts,
                period_end_hint=period_end_hint,
                as_of_date=as_of_date or date.today().isoformat(),
            )
            if snapshot is not None:
                report_as_of = as_of_date or date.today().isoformat()
                source_id = (
                    f"sec-{symbol.lower()}-companyfacts-{snapshot.period_end}-asof-{report_as_of}"
                )
                provenance = {
                    name: {**details, "source_item_id": source_id}
                    for name, details in (snapshot.metric_provenance or {}).items()
                }
                snapshot = replace(
                    snapshot,
                    id=f"{snapshot.id}-asof-{report_as_of}",
                    source_item_id=source_id,
                    metric_provenance=provenance,
                )
                items.append(_snapshot_source_item(snapshot, cik=normalized_cik))
                fundamentals.append(snapshot)
            else:
                items.extend(
                    _parse_companyfacts(
                        symbol=symbol,
                        cik=normalized_cik,
                        companyfacts=companyfacts,
                    )
                )
                warnings.append(f"SEC companyfacts could not be period-aligned for {symbol}.")
    return SecSourceResult(items=items, warnings=warnings, fundamentals=fundamentals)


def _latest_financial_period(
    submissions: dict[str, object],
    *,
    as_of_date: str,
) -> str | None:
    filings = submissions.get("filings")
    recent = filings.get("recent") if isinstance(filings, dict) else None
    if not isinstance(recent, dict):
        return None
    forms = _list(recent.get("form"))
    report_dates = _list(recent.get("reportDate"))
    filing_dates = _list(recent.get("filingDate"))
    candidates = [
        _at(report_dates, index)
        for index, form in enumerate(forms)
        if str(form).upper() in {"10-Q", "10-K", "20-F"}
        and _at(report_dates, index)
        and _at(filing_dates, index) <= as_of_date
    ]
    return max(candidates, default=None)


def _parse_submissions(
    *,
    symbol: str,
    cik: str,
    submissions: dict[str, object],
    forms: tuple[str, ...],
    lookback_days: int,
    as_of_date: str,
    fetched_at: str | None,
) -> list[SourceItem]:
    recent = submissions.get("filings", {})
    if isinstance(recent, dict):
        recent = recent.get("recent", {})
    if not isinstance(recent, dict):
        return []

    accepted_forms = {form.strip().upper() for form in forms if form.strip()}
    cutoff = date.fromisoformat(as_of_date).toordinal() - lookback_days
    accession_numbers = _list(recent.get("accessionNumber"))
    filing_dates = _list(recent.get("filingDate"))
    report_dates = _list(recent.get("reportDate"))
    form_values = _list(recent.get("form"))
    documents = _list(recent.get("primaryDocument"))
    filing_items = _list(recent.get("items"))

    items: list[SourceItem] = []
    for index, accession in enumerate(accession_numbers):
        form = _at(form_values, index).upper()
        filing_date = _at(filing_dates, index)
        if form not in accepted_forms or not _is_recent(filing_date, cutoff):
            continue
        report_date = _at(report_dates, index) or filing_date
        primary_document = _at(documents, index)
        item_codes = [code.strip() for code in _at(filing_items, index).split(",") if code.strip()]
        event_type = _filing_event_type(form, item_codes)
        accession_text = str(accession)
        accession_no_dash = accession_text.replace("-", "")
        normalized_cik = normalize_cik(cik)
        url = (
            "https://www.sec.gov/Archives/edgar/data/"
            f"{int(normalized_cik)}/{accession_no_dash}/{primary_document}"
            if primary_document
            else None
        )
        items.append(
            SourceItem(
                id=f"sec-{symbol.lower()}-{accession_text}",
                source_type="filing",
                provider="sec",
                external_id=accession_text,
                url=url,
                title=f"{symbol} {form} filing",
                published_at=filing_date,
                fetched_at=fetched_at or _now_iso(),
                summary=(
                    f"{symbol} filed {form} with the SEC on {filing_date}"
                    f" for report date {report_date}. Event: {event_type.replace('-', ' ')}."
                ),
                symbols=(symbol.upper(),),
                raw={
                    "cik": normalized_cik,
                    "form": form,
                    "filing_date": filing_date,
                    "report_date": report_date,
                    "primary_document": primary_document,
                    "item_codes": item_codes,
                    "event_type": event_type,
                    "event_direction": 0,
                },
            )
        )
    return items


def _parse_companyfacts(
    *,
    symbol: str,
    cik: str,
    companyfacts: dict[str, object],
    fetched_at: str | None = None,
) -> list[SourceItem]:
    facts = companyfacts.get("facts", {})
    if not isinstance(facts, dict):
        return []
    us_gaap = facts.get("us-gaap", {})
    if not isinstance(us_gaap, dict):
        return []

    metrics = [
        _latest_metric(
            us_gaap, "revenue", ("Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax")
        ),
        _latest_metric(us_gaap, "net income", ("NetIncomeLoss",)),
        _latest_metric(us_gaap, "diluted EPS", ("EarningsPerShareDiluted",)),
        _latest_metric(
            us_gaap,
            "cash",
            (
                "CashAndCashEquivalentsAtCarryingValue",
                "CashAndCashEquivalentsAndShortTermInvestments",
            ),
        ),
        _latest_metric(us_gaap, "debt", ("LongTermDebt", "DebtCurrent")),
        _latest_metric(
            us_gaap, "operating cash flow", ("NetCashProvidedByUsedInOperatingActivities",)
        ),
        _latest_metric(us_gaap, "capex", ("PaymentsToAcquirePropertyPlantAndEquipment",)),
    ]
    metrics = [metric for metric in metrics if metric]
    if not metrics:
        return []

    latest_end = max(str(metric["end"]) for metric in metrics if metric.get("end"))
    summary_parts = [
        f"{metric['label']} {_format_value(metric['value'], str(metric['unit']))}"
        for metric in metrics
    ]
    normalized_cik = normalize_cik(cik)
    return [
        SourceItem(
            id=f"sec-{symbol.lower()}-companyfacts-{latest_end}",
            source_type="fundamentals",
            provider="sec",
            external_id=f"companyfacts:{normalized_cik}:{latest_end}",
            url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{normalized_cik}.json",
            title=f"{symbol} SEC company facts",
            published_at=latest_end,
            fetched_at=fetched_at or _now_iso(),
            summary=f"{symbol} SEC company facts through {latest_end}: "
            + "; ".join(summary_parts)
            + ".",
            symbols=(symbol.upper(),),
            raw={
                "cik": normalized_cik,
                "metrics": metrics,
                "period_valid": False,
            },
        )
    ]


def _snapshot_source_item(snapshot: FundamentalSnapshot, *, cik: str) -> SourceItem:
    labels = {
        "revenue_ttm": "revenue",
        "net_income_ttm": "net income",
        "diluted_eps_ttm": "diluted EPS",
        "operating_cash_flow_ttm": "operating cash flow",
        "capex_ttm": "capex",
        "cash": "cash",
        "debt": "debt",
    }
    summary_parts = [
        f"{label} {_format_value(value, 'USD/shares' if name == 'diluted_eps_ttm' else 'USD')}"
        for name, label in labels.items()
        if isinstance((value := snapshot.metrics.get(name)), int | float)
    ]
    normalized_cik = normalize_cik(cik)
    return SourceItem(
        id=snapshot.source_item_id
        or f"sec-{snapshot.symbol.lower()}-companyfacts-{snapshot.period_end}",
        source_type="fundamentals",
        provider="sec",
        external_id=f"companyfacts:{normalized_cik}:{snapshot.period_end}",
        url=f"https://data.sec.gov/api/xbrl/companyfacts/CIK{normalized_cik}.json",
        title=f"{snapshot.symbol} SEC period-aligned company facts",
        published_at=snapshot.period_end,
        fetched_at=snapshot.created_at,
        summary=(
            f"{snapshot.symbol} period-aligned SEC facts through {snapshot.period_end}: "
            + "; ".join(summary_parts)
            + "."
        ),
        symbols=(snapshot.symbol,),
        raw={
            "cik": normalized_cik,
            "period_end": snapshot.period_end,
            "period_type": snapshot.period_type,
            "taxonomy": snapshot.taxonomy,
            "period_valid": not snapshot.is_stale,
            "metrics": snapshot.metrics,
            "metric_provenance": snapshot.metric_provenance or {},
        },
    )


def _latest_metric(
    us_gaap: dict[str, object],
    label: str,
    tags: tuple[str, ...],
) -> dict[str, object] | None:
    for tag in tags:
        raw_fact = us_gaap.get(tag)
        if not isinstance(raw_fact, dict):
            continue
        units = raw_fact.get("units", {})
        if not isinstance(units, dict):
            continue
        for unit_name in ("USD", "USD/shares", "shares"):
            values = units.get(unit_name)
            if not isinstance(values, list):
                continue
            candidates = [
                value
                for value in values
                if isinstance(value, dict) and value.get("val") is not None
            ]
            if candidates:
                latest = max(candidates, key=lambda value: str(value.get("filed", "")))
                return {
                    "label": label,
                    "tag": tag,
                    "unit": unit_name,
                    "value": latest["val"],
                    "filed": latest.get("filed"),
                    "end": latest.get("end"),
                    "form": latest.get("form"),
                }
    return None


def _format_value(value: object, unit: str) -> str:
    number = float(value)
    if unit == "USD/shares":
        return f"${number:.2f}"
    absolute = abs(number)
    if absolute >= 1_000_000_000:
        return f"${number / 1_000_000_000:.2f}B"
    if absolute >= 1_000_000:
        return f"${number / 1_000_000:.2f}M"
    return f"${number:,.0f}"


def _request_json(url: str, *, user_agent: str, timeout: float) -> dict[str, object]:
    try:
        data = http_get_json(
            url,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            timeout=timeout,
            policy=RetryPolicy(),
        )
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, RetryExhaustedError) as exc:
        raise SecConfigError(f"SEC request failed: {exc}") from exc
    if not isinstance(data, dict):
        raise SecConfigError("SEC response must be a JSON object")
    return data


def _load_json(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text())
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def _is_recent(value: str, cutoff_ordinal: int) -> bool:
    try:
        return date.fromisoformat(value).toordinal() >= cutoff_ordinal
    except ValueError:
        return False


def _list(value: object) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item) for item in value]


def _at(values: list[str], index: int) -> str:
    if index >= len(values):
        return ""
    return values[index]


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _filing_event_type(form: str, item_codes: list[str]) -> str:
    if form != "8-K":
        return "periodic-filing"
    mapping = {
        "1.01": "material-agreement",
        "1.05": "cybersecurity-incident",
        "2.01": "acquisition-disposition",
        "2.02": "earnings-update",
        "3.02": "financing",
        "5.02": "management-change",
    }
    return next((mapping[code] for code in item_codes if code in mapping), "corporate-update")
