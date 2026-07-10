from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date

from trading_advisor.models import FundamentalSnapshot

VALID_FUNDAMENTAL_STATUSES = {"valid", "missing", "stale", "invalid", "not_applicable"}
VALID_PERIOD_TYPES = {"ttm", "annual"}
VALID_TAXONOMIES = {"us-gaap", "ifrs-full"}


@dataclass(frozen=True)
class FundamentalValidation:
    status: str
    issues: tuple[str, ...] = ()

    @property
    def is_valid(self) -> bool:
        return self.status == "valid"

    @property
    def is_stale(self) -> bool:
        return self.status == "stale"


def validate_fundamental_snapshot(
    snapshot: FundamentalSnapshot | None,
    *,
    report_date: str,
    not_applicable: bool = False,
) -> FundamentalValidation:
    if snapshot is None:
        return FundamentalValidation("not_applicable" if not_applicable else "missing")
    return validate_fundamental_fields(
        period_end=snapshot.period_end,
        period_type=snapshot.period_type,
        taxonomy=snapshot.taxonomy,
        provenance=snapshot.metric_provenance,
        source_item_id=snapshot.source_item_id,
        report_date=report_date,
        persisted_is_stale=snapshot.is_stale,
    )


def validate_fundamental_fields(
    *,
    period_end: object,
    period_type: object,
    taxonomy: object,
    provenance: object,
    source_item_id: object,
    report_date: str,
    persisted_is_stale: bool = False,
) -> FundamentalValidation:
    critical_issues: list[str] = []
    provenance_issues: list[str] = []
    period_type_text = str(period_type or "").strip().lower()
    taxonomy_text = str(taxonomy or "").strip().lower()
    source_id_text = str(source_item_id or "").strip()
    period_end_date = _parse_date(period_end)
    report_date_value = _parse_date(report_date)

    if period_type_text not in VALID_PERIOD_TYPES:
        critical_issues.append("unsupported fundamental period type")
    if taxonomy_text not in VALID_TAXONOMIES:
        critical_issues.append("unsupported fundamental taxonomy")
    if period_end_date is None:
        critical_issues.append("invalid fundamental period end")
    if report_date_value is None:
        critical_issues.append("invalid report date")
    if not isinstance(provenance, Mapping) or not provenance:
        provenance_issues.append("missing fundamental provenance")
    else:
        provenance_issues.extend(
            _provenance_issues(
                provenance,
                period_end=str(period_end),
                taxonomy=taxonomy_text,
                source_item_id=source_id_text,
            )
        )

    if critical_issues:
        return FundamentalValidation("invalid", tuple(dict.fromkeys(critical_issues)))

    assert period_end_date is not None
    assert report_date_value is not None
    age_days = (report_date_value - period_end_date).days
    if age_days < 0:
        return FundamentalValidation("invalid", ("fundamental period end is in the future",))
    max_age_days = 180 if period_type_text == "ttm" else 550
    if persisted_is_stale or age_days > max_age_days:
        return FundamentalValidation("stale", ("fundamental period is stale",))
    if provenance_issues:
        return FundamentalValidation("invalid", tuple(dict.fromkeys(provenance_issues)))
    return FundamentalValidation("valid")


def _parse_date(value: object) -> date | None:
    try:
        return date.fromisoformat(str(value))
    except ValueError:
        return None


def _provenance_issues(
    provenance: Mapping[object, object],
    *,
    period_end: str,
    taxonomy: str,
    source_item_id: str,
) -> list[str]:
    issues: list[str] = []
    for details in provenance.values():
        if not isinstance(details, Mapping):
            issues.append("invalid fundamental provenance")
            continue
        detail_period = details.get("period_end")
        if detail_period is not None and str(detail_period) != period_end:
            issues.append("fundamental provenance period mismatch")
        detail_taxonomy = details.get("taxonomy")
        if detail_taxonomy is not None and str(detail_taxonomy).lower() != taxonomy:
            issues.append("fundamental provenance taxonomy mismatch")
        detail_source = details.get("source_item_id")
        if source_item_id and detail_source is not None and str(detail_source) != source_item_id:
            issues.append("fundamental provenance source mismatch")
    return issues
