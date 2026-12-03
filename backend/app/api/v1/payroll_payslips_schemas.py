"""Payslip schemas (Chapter 4 Bundle 004b-b + Chapter 4H B-3).

B-3 adds self-service list/detail shapes (PayslipMeRow, PayslipMeListOut).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from pydantic import BaseModel, ConfigDict


class PayslipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    payroll_run_id: uuid.UUID
    pay_period_id: uuid.UUID
    employee_id: uuid.UUID
    revision: int
    status: str
    gross: Decimal
    pre_tax_deductions: Decimal
    taxable_income: Decimal
    paye: Decimal
    uif_employee: Decimal
    uif_employer: Decimal
    sdl: Decimal
    other_deductions: Decimal
    reimbursements: Decimal
    net: Decimal
    # Every employer-side cost: uif_employer, sdl, and employer_other when an
    # employer match is configured. Present so cost-to-company is computable
    # without a second request. Shape is a flat dict of decimal strings.
    employer_costs: dict = {}
    pdf_object_key: str | None = None
    predecessor_payslip_id: uuid.UUID | None = None
    computed_at: datetime


class PayslipListOut(BaseModel):
    items: list[PayslipOut]
    next_cursor: str | None = None


class PayslipLineOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    line_type: str
    step: str
    sort_order: int
    label: str
    # units x rate = amount is what makes a line verifiable by eye.
    # All four are nullable: statutory lines (PAYE, UIF) and employer lines
    # carry no quantity, only an amount.
    units: Decimal | None = None
    unit_type: str | None = None
    base_amount: Decimal | None = None
    rate: Decimal | None = None
    amount: Decimal
    source_ref: dict = {}

class PayslipExplainEmployeeOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    employee_code: str
    first_name: str
    last_name: str
    job_title: str | None = None
    pay_basis: str
    pay_frequency: str


class PayslipExplainPeriodOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: uuid.UUID
    period_key: str
    start_date: date
    end_date: date
    pay_date: date
    status: str


class PayslipExplainEmployerOut(BaseModel):
    """Who the employee works for. A payslip without its employer is not one."""

    legal_name: str
    trading_name: str | None = None
    registration_number: str | None = None
    paye_reference: str | None = None
    uif_reference: str | None = None
    sdl_reference: str | None = None
    coida_reference: str | None = None
    site_name: str | None = None
    branch_name: str | None = None
    department_name: str | None = None


class PayslipExplainOut(BaseModel):
    payslip: PayslipOut
    employee: PayslipExplainEmployeeOut
    employer: PayslipExplainEmployerOut
    pay_period: PayslipExplainPeriodOut
    lines: list[PayslipLineOut]
    snapshot: dict
    calculation_context: dict


class PayslipMeRow(BaseModel):
    """Lean self-service row (B-3)."""
    id: uuid.UUID
    pay_period_id: uuid.UUID
    period_key: str
    pay_date: date
    status: str
    gross: Decimal
    net: Decimal
    computed_at: datetime


class PayslipMeListOut(BaseModel):
    items: list[PayslipMeRow]
    next_cursor: str | None = None
