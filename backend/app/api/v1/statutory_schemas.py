"""Schemas for statutory rate management.

`doc` is deliberately a free-form dict rather than a typed model. The validator in
statutory_loader is the authoritative shape check -- it enforces bracket
contiguity, first bracket starting at 0, last having no upper bound, rates in
[0, 1], an HTTPS source_url, and a source_date. Re-declaring that as pydantic
would give two validators that can disagree, and the one the loader uses would
win. So the request carries the document, and validation reports the loader's
verdict.

`diff` is present on both validate and apply so an admin sees exactly what
changes before anything is written.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field


class StatutoryRowOut(BaseModel):
    row_key: str
    row_data: dict[str, Any]
    sort_order: int = 0


class StatutoryTableOut(BaseModel):
    """One loaded rate table."""

    id: str
    country_code: str
    table_type: str
    version: str
    tax_year: str | None = None
    source_document: str | None = None
    source_url: str | None = None
    source_date: date | None = None
    effective_from: date
    effective_to: date
    is_active: bool
    row_count: int = 0


class StatutoryTableDetailOut(StatutoryTableOut):
    rows: list[StatutoryRowOut] = Field(default_factory=list)


class StatutoryValidateIn(BaseModel):
    doc: dict[str, Any]


class StatutoryDiffOut(BaseModel):
    action: str
    replaced_version: str | None = None
    summary: dict[str, Any] = Field(default_factory=dict)


class StatutoryValidateOut(BaseModel):
    ok: bool
    errors: list[str] = Field(default_factory=list)
    diff: StatutoryDiffOut | None = None


class StatutoryApplyIn(BaseModel):
    doc: dict[str, Any]
    # Typing the version is the confirmation step apply_document requires. It is
    # what stops a paste of the wrong document silently replacing an active tax
    # year.
    typed_version: str


class StatutoryApplyOut(BaseModel):
    table_id: str
    version: str
    table_type: str
    effective_from: date
    effective_to: date
    diff: StatutoryDiffOut | None = None


class StatutoryEndDateIn(BaseModel):
    new_end_date: date


class StatutoryCoverageRow(BaseModel):
    """One statutory table type, as it stands for a given pay date."""

    table_type: str
    label: str
    # ok | expiring_soon | missing
    status: str
    requires: bool
    version: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    days_remaining: int | None = None
    source_document: str | None = None
    source_date: date | None = None
    row_count: int = 0


class StatutoryCoverageOut(BaseModel):
    country_code: str
    on_date: date
    ready: bool
    warn_days: int
    missing: list[str] = Field(default_factory=list)
    expiring_soon: list[str] = Field(default_factory=list)
    tables: list[StatutoryCoverageRow] = Field(default_factory=list)
