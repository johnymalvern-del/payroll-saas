"""Schemas for payroll reports and reconciliation (M8).

Every figure here is read from persisted payslip columns. Nothing is
recalculated: a report that recomputes can disagree with the payslip it is
meant to describe, and then two numbers exist for the same money.

The revision field is carried through deliberately. payslip is unique on
(pay_period_id, employee_id, revision), so a recalculated employee has more
than one row for the same period. Reporting without filtering status would
count that employee twice -- a total that looks entirely plausible and is wrong.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from pydantic import BaseModel, Field


class Money(BaseModel):
    """A decimal as a string, to avoid float drift in JSON."""

    value: str


class EmployerCostOut(BaseModel):
    gross: Decimal
    uif_employer: Decimal
    sdl: Decimal
    # Whatever the runner recorded beyond the two statutory employer figures
    # (pension, medical, group life). Summed when numeric, otherwise returned
    # raw so a report cannot silently ignore it.
    other: Decimal
    other_raw: dict = Field(default_factory=dict)
    total: Decimal


class PayrollSummaryOut(BaseModel):
    pay_period_id: str
    period_name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    headcount: int
    gross: Decimal
    pre_tax_deductions: Decimal
    taxable_income: Decimal
    paye: Decimal
    uif_employee: Decimal
    other_deductions: Decimal
    reimbursements: Decimal
    net: Decimal
    uif_employer: Decimal
    sdl: Decimal
    employer_other_costs: Decimal
    employer_total_cost: Decimal
    # Employee deductions and employer costs are separate totals on purpose.
    # Net pay and total cost differ by the employer's own contributions; adding
    # them together would overstate take-home and understate cost.
    employee_deductions_total: Decimal


class EmployeeEarningsRow(BaseModel):
    employee_id: str
    employee_code: str
    employee_name: str
    gross: Decimal
    paye: Decimal
    uif_employee: Decimal
    other_deductions: Decimal
    net: Decimal
    employer_total_cost: Decimal


class DeductionBreakdownRow(BaseModel):
    code: str
    label: str
    total: Decimal
    employee_count: int


class StatutoryLiabilityOut(BaseModel):
    paye: Decimal
    uif_employee: Decimal
    uif_employer: Decimal
    uif_total: Decimal
    sdl: Decimal
    total_liability: Decimal
    payslip_count: int


class ReconciliationCheck(BaseModel):
    """One identity, with its two sides and the difference.

    reported=False means the difference is non-zero. The endpoint still returns
    200: a report that refuses to render when the numbers disagree hides the
    only thing the operator needs to see.
    """

    name: str
    description: str
    left: Decimal
    right: Decimal
    difference: Decimal
    ok: bool


class ReconciliationOut(BaseModel):
    pay_period_id: str
    payslip_count: int
    checks: list[ReconciliationCheck]
    all_ok: bool
    # Non-identity findings that are still worth surfacing, such as a duplicate
    # current revision for one employee.
    warnings: list[str] = Field(default_factory=list)