#!/usr/bin/env python3
"""Validation and source-ledger utilities for zero-threshold A-share reports."""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
import json
import math
from pathlib import Path
from typing import Any, Iterable


REQUIRED_FIELDS = [
    "company.name",
    "company.code",
    "snapshot.latest_price",
    "snapshot.market_cap",
    "valuation.pe",
    "valuation.pb",
    "financial.latest.revenue",
    "financial.latest.parent_net_profit",
    "financial.latest.operating_cash_flow",
    "financial.latest.total_assets",
    "financial.latest.total_liabilities",
]


@dataclass
class SourceRecord:
    field: str
    source: str
    raw_field: str = ""
    fetched_at: str = ""
    missing: bool = False
    estimated: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        item = asdict(self)
        if not item["fetched_at"]:
            item["fetched_at"] = datetime.now().isoformat(timespec="seconds")
        return item


class SourceLedger:
    def __init__(self) -> None:
        self.records: list[SourceRecord] = []

    def add(
        self,
        field: str,
        source: str,
        raw_field: str = "",
        *,
        missing: bool = False,
        estimated: bool = False,
        note: str = "",
    ) -> None:
        self.records.append(
            SourceRecord(
                field=field,
                source=source,
                raw_field=raw_field,
                missing=missing,
                estimated=estimated,
                note=note,
            )
        )

    def mark_missing(self, field: str, note: str = "") -> None:
        self.add(field, "not_available", missing=True, note=note)

    def mark_not_applicable(self, field: str, note: str = "") -> None:
        self.add(field, "not_applicable", missing=True, note=note)

    def to_list(self) -> list[dict[str, Any]]:
        return [record.to_dict() for record in self.records]


def is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str):
        return not value.strip() or value.strip().upper() in {"N/A", "NA", "NONE", "NULL", "--", "数据缺失"}
    if isinstance(value, float):
        return math.isnan(value) or math.isinf(value)
    return False


def get_nested(data: dict[str, Any], dotted_path: str) -> Any:
    current: Any = data
    for part in dotted_path.split("."):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def validate_report_data(data: dict[str, Any], required_fields: Iterable[str] = REQUIRED_FIELDS) -> dict[str, Any]:
    missing: list[dict[str, str]] = []
    warnings: list[str] = list(data.get("warnings", []))

    for field in required_fields:
        value = get_nested(data, field)
        if is_missing(value):
            missing.append({"field": field, "reason": "required field unavailable from public data source"})

    seen_missing = {item["field"] for item in missing}
    required_set = set(required_fields)
    for record in data.get("source_records", []):
        field = record.get("field")
        if field and record.get("missing") and field in required_set and field not in seen_missing:
            if not is_missing(get_nested(data, field)):
                continue
            note = record.get("note") or "source ledger marked this field missing"
            missing.append({"field": field, "reason": note})
            seen_missing.add(field)

    latest = data.get("financial", {}).get("latest", {})
    revenue = latest.get("revenue")

    if not is_missing(revenue) and float(revenue) <= 0:
        warnings.append("营业收入为非正数，请核验财务口径。")

    return {"missing_fields": missing, "warnings": warnings}


def write_source_files(
    output_prefix: Path,
    source_records: list[dict[str, Any]],
    missing_fields: list[dict[str, str]],
    warnings: list[str],
) -> tuple[Path, Path]:
    source_path = output_prefix.with_name(output_prefix.name + "_data_sources.json")
    missing_path = output_prefix.with_name(output_prefix.name + "_missing_fields.md")

    source_path.write_text(json.dumps(source_records, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# Missing Fields And Validation Notes", ""]
    if missing_fields:
        lines.append("## Missing Fields")
        for item in missing_fields:
            lines.append(f"- `{item['field']}`: {item['reason']}")
        lines.append("")
    else:
        lines.append("No required fields are missing.")
        lines.append("")

    missing_set = {item["field"] for item in missing_fields}
    not_applicable = [
        record
        for record in source_records
        if record.get("missing")
        and record.get("source") == "not_applicable"
        and record.get("field") not in missing_set
    ]
    optional_missing = [
        record
        for record in source_records
        if record.get("missing")
        and record.get("source") != "not_applicable"
        and record.get("field") not in missing_set
    ]
    if not_applicable:
        lines.append("## Not Applicable Fields")
        for record in not_applicable:
            field = record.get("field", "")
            note = record.get("note") or "field is not applicable under this reporting profile"
            lines.append(f"- `{field}`: {note}")
        lines.append("")

    if optional_missing:
        lines.append("## Optional Missing Fields")
        for record in optional_missing:
            field = record.get("field", "")
            note = record.get("note") or record.get("raw_field") or "source returned no usable value"
            source = record.get("source") or "unknown"
            lines.append(f"- `{field}` ({source}): {note}")
        lines.append("")

    if warnings:
        lines.append("## Validation Warnings")
        for item in warnings:
            lines.append(f"- {item}")
        lines.append("")

    missing_path.write_text("\n".join(lines), encoding="utf-8")
    return source_path, missing_path
