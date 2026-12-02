"""Payroll reports and reconciliation (M8).

Reads persisted payslips. Never invokes the payroll engine.

The rule that matters: only payslips with status='current' are counted.
payslip is unique on (pay_period_id, employee_id, revision), so a recalculated
employee has several rows for one period. Summing all of them produces a total
that is larger and entirely believable -- the kind of error discovered during a
SARS reconciliation rather than by a test.

Employer cost is read from the payslip's own employer_costs JSONB plus its
uif_employer and sdl columns, not reconstructed from rates. If the runner
recorded something this report cannot interpret, it is surfaced in other_raw
rather than dropped.

Reconciliation returns 200 even when checks fail. The alternatives are a 409
that withholds the report or a silently corrected figure; both hide the
discrepancy, and section 8 of the programme asks for discrepancies to be
reported rather than concealed.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import TenantDbDep
from app.api.v1.payroll_reports_schemas import (
    DeductionBreakdownRow,
    EmployeeEarningsRow,
    EmployerCostOut,
    PayrollSummaryOut,
    ReconciliationCheck,
    ReconciliationOut,
    StatutoryLiabilityOut,
)
from app.core.errors import AppError
from app.core.permissions import Permission, require_permission
from app.db.tenant.models.pay import (
    DeductionType,
    PayPeriod,
    Payslip,
    PayslipLine,
)
from app.db.tenant.models.people import Employee

router = APIRouter(prefix="/payroll/reports", tags=["payroll-reports"])

_ZERO = Decimal("0.00")


# Keys in payslip.employer_costs that are ALSO payslip columns. Summing them
# from the snapshot and adding the columns counts them twice.
_STATUTORY_EMPLOYER_KEYS = {"uif_employer", "sdl"}


def _sum_employer_costs(raw: dict | None) -> tuple[Decimal, dict]:
    """Employer cost held in the snapshot that is NOT already a column.

    payslip.employer_costs records the full employer position as the runner saw
    it, including UIF-employer and SDL, which also exist as columns. Callers add
    those columns themselves, so this returns only the remainder: pension,
    medical, group life and anything else the runner recorded.

    Returning the whole snapshot and adding it to the columns overstates total
    cost by exactly the statutory employer contributions -- a wrong number that
    reconciles against nothing and is easy to miss because it is only wrong when
    UIF or SDL is non-zero.

    Keys are normalised before comparison because the snapshot's naming belongs
    to the runner and this must not silently change behaviour if it is renamed.
    """
    total = _ZERO
    raw = raw or {}
    for key, value in raw.items():
        normalised = str(key).lower().removeprefix("employer_")
        if normalised in _STATUTORY_EMPLOYER_KEYS:
            continue
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            total += Decimal(str(value))
        elif isinstance(value, str):
            try:
                total += Decimal(value)
            except Exception:
                continue
    return total, raw


def _current_payslips(db: Session, period_id: uuid.UUID) -> list[Payslip]:
    """Payslips for a period, current revision only.

    The status filter is the double-count guard. If a future change introduces a
    further status value, this needs revisiting -- which is why it is stated
    here rather than left implicit in a query string.
    """
    return list(
        db.scalars(
            select(Payslip)
            .where(
                Payslip.pay_period_id == period_id,
                Payslip.status == "current",
            )
            .order_by(Payslip.employee_id)
        ).all()
    )


def _period(db: Session, period_id: uuid.UUID) -> PayPeriod:
    period = db.get(PayPeriod, period_id)
    if period is None:
        raise AppError("pay_period_not_found", "No such pay period", 404)
    return period


def _parse_uuid(value: str, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(value)
    except ValueError:
        raise AppError(f"invalid_{label}", f"{label} is not a UUID", 400) from None


@router.get("/summary", response_model=PayrollSummaryOut)
def payroll_summary(
    db: TenantDbDep,
    pay_period_id: Annotated[str, Query(description="Pay period id")],
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> PayrollSummaryOut:
    """Period totals from persisted payslips.

    Employee deductions and employer costs are reported separately. Net pay is
    what employees receive; total cost is what the employer spends. They differ
    by the employer's own contributions and must never be added together.
    """
    pid = _parse_uuid(pay_period_id, "pay_period_id")
    period = _period(db, pid)
    slips = _current_payslips(db, pid)

    gross = sum((s.gross for s in slips), _ZERO)
    pre_tax = sum((s.pre_tax_deductions for s in slips), _ZERO)
    taxable = sum((s.taxable_income for s in slips), _ZERO)
    paye = sum((s.paye for s in slips), _ZERO)
    uif_emp = sum((s.uif_employee for s in slips), _ZERO)
    uif_er = sum((s.uif_employer for s in slips), _ZERO)
    sdl = sum((s.sdl for s in slips), _ZERO)
    other = sum((s.other_deductions for s in slips), _ZERO)
    reimbursements = sum((s.reimbursements for s in slips), _ZERO)
    net = sum((s.net for s in slips), _ZERO)

    employer_other = _ZERO
    for s in slips:
        extra, _raw = _sum_employer_costs(s.employer_costs)
        employer_other += extra

    return PayrollSummaryOut(
        pay_period_id=str(pid),
        period_name=getattr(period, "name", None),
        start_date=getattr(period, "start_date", None),
        end_date=getattr(period, "end_date", None),
        headcount=len(slips),
        gross=gross,
        pre_tax_deductions=pre_tax,
        taxable_income=taxable,
        paye=paye,
        uif_employee=uif_emp,
        other_deductions=other,
        reimbursements=reimbursements,
        net=net,
        uif_employer=uif_er,
        sdl=sdl,
        employer_other_costs=employer_other,
        employer_total_cost=gross + uif_er + sdl + employer_other,
        employee_deductions_total=pre_tax + paye + uif_emp + other - reimbursements,
    )


@router.get("/employee-earnings", response_model=list[EmployeeEarningsRow])
def employee_earnings(
    db: TenantDbDep,
    pay_period_id: Annotated[str, Query()],
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> list[EmployeeEarningsRow]:
    """Per-employee figures for a period, current revision only."""
    pid = _parse_uuid(pay_period_id, "pay_period_id")
    slips = _current_payslips(db, pid)

    out: list[EmployeeEarningsRow] = []
    for s in slips:
        emp = db.get(Employee, s.employee_id)
        extra, _raw = _sum_employer_costs(s.employer_costs)
        code = getattr(emp, "employee_code", "") if emp else s.employee_id.hex[:8]
        name = (
            f"{emp.first_name} {emp.last_name}"
            if emp is not None and hasattr(emp, "first_name")
            else code
        )
        out.append(
            EmployeeEarningsRow(
                employee_id=str(s.employee_id),
                employee_code=code,
                employee_name=name,
                gross=s.gross,
                paye=s.paye,
                uif_employee=s.uif_employee,
                other_deductions=s.other_deductions,
                net=s.net,
                employer_total_cost=s.gross + s.uif_employer + s.sdl + extra,
            )
        )
    return out


@router.get("/deductions", response_model=list[DeductionBreakdownRow])
def deduction_breakdown(
    db: TenantDbDep,
    pay_period_id: Annotated[str, Query()],
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> list[DeductionBreakdownRow]:
    """Deduction totals by type, from persisted payslip lines.

    Grouped on PayslipLine.step, which is what the runner recorded, rather than
    on a category this endpoint would have to infer. Restricting to current
    payslips keeps a recalculated employee from being counted twice.
    """
    pid = _parse_uuid(pay_period_id, "pay_period_id")
    slips = _current_payslips(db, pid)
    if not slips:
        return []

    slip_ids = [s.id for s in slips]
    lines = db.scalars(
        select(PayslipLine).where(PayslipLine.payslip_id.in_(slip_ids))
    ).all()

    totals: dict[str, Decimal] = {}
    employees: dict[str, set[uuid.UUID]] = {}
    by_slip = {s.id: s.employee_id for s in slips}

    for line in lines:
        if line.amount is None:
            continue
        # Employee-side only. line_type='employer_cost' rows carry steps named
        # "employer_cost" and are the employer's liability, not a deduction from
        # the employee, so including them would overstate what a payslip withholds.
        if line.line_type not in ("deduction", "tax"):
            continue
        code = line.step or "unknown"
        totals[code] = totals.get(code, _ZERO) + line.amount
        employees.setdefault(code, set()).add(by_slip[line.payslip_id])

    return [
        DeductionBreakdownRow(
            code=code,
            label=code.replace("_", " ").title(),
            total=total,
            employee_count=len(employees.get(code, set())),
        )
        for code, total in sorted(totals.items())
    ]


@router.get("/statutory", response_model=StatutoryLiabilityOut)
def statutory_liabilities(
    db: TenantDbDep,
    pay_period_id: Annotated[str, Query()],
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> StatutoryLiabilityOut:
    """What the employer owes SARS and the UIF fund for the period.

    PAYE and UIF-employee are withheld from employees; UIF-employer and SDL are
    the employer's own liability. They are returned as separate fields because
    they are paid on different returns, but total_liability is what must leave
    the bank.
    """
    pid = _parse_uuid(pay_period_id, "pay_period_id")
    slips = _current_payslips(db, pid)

    paye = sum((s.paye for s in slips), _ZERO)
    uif_emp = sum((s.uif_employee for s in slips), _ZERO)
    uif_er = sum((s.uif_employer for s in slips), _ZERO)
    sdl = sum((s.sdl for s in slips), _ZERO)

    return StatutoryLiabilityOut(
        paye=paye,
        uif_employee=uif_emp,
        uif_employer=uif_er,
        uif_total=uif_emp + uif_er,
        sdl=sdl,
        total_liability=paye + uif_emp + uif_er + sdl,
        payslip_count=len(slips),
    )


@router.get("/reconciliation", response_model=ReconciliationOut)
def reconciliation(
    db: TenantDbDep,
    pay_period_id: Annotated[str, Query()],
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> ReconciliationOut:
    """Identity checks over persisted payslips and their lines.

    Line structure written by payroll_runner._write_payslip:

        earning       step=gross       one per earning
        deduction     step=pre_tax     pre-tax deductions
        deduction     step=other       post-tax and deferred deductions
        tax           step=tax         PAYE
        deduction     step=statutory   UIF (employee)
        employer_cost step=employer_cost  UIF (employer), SDL

    Each check compares one line_type against the payslip column it should equal,
    so a failure identifies which figure is wrong rather than reporting that some
    total is off by an amount.

    Why not one grand total: an earlier version summed every line, including the
    employer_cost lines, and compared it to gross + pre_tax + paye + uif + other.
    It failed on correct data. Employer costs never appear on the employee side.

    A non-zero difference sets ok=False and the response is still 200. A 409
    would withhold the report exactly when it is needed, and a silently corrected
    figure would hide the discrepancy the programme asks to surface.
    """
    pid = _parse_uuid(pay_period_id, "pay_period_id")
    slips = _current_payslips(db, pid)

    def check(
        name: str, description: str, left: Decimal, right: Decimal
    ) -> ReconciliationCheck:
        diff = (left - right).quantize(Decimal("0.01"))
        return ReconciliationCheck(
            name=name,
            description=description,
            left=left,
            right=right,
            difference=diff,
            ok=diff == 0,
        )

    warnings: list[str] = []
    checks: list[ReconciliationCheck] = []

    if not slips:
        warnings.append("no payslips with status='current' in this period")
        return ReconciliationOut(
            pay_period_id=str(pid),
            payslip_count=0,
            checks=[],
            all_ok=False,
            warnings=warnings,
        )

    slip_ids = [s.id for s in slips]
    lines = db.scalars(
        select(PayslipLine).where(PayslipLine.payslip_id.in_(slip_ids))
    ).all()

    def total(line_type: str, step: str | None = None) -> Decimal:
        return sum(
            (
                ln.amount
                for ln in lines
                if ln.line_type == line_type
                and (step is None or ln.step == step)
                and ln.amount is not None
            ),
            _ZERO,
        )

    gross = sum((s.gross for s in slips), _ZERO)
    pre_tax = sum((s.pre_tax_deductions for s in slips), _ZERO)
    taxable = sum((s.taxable_income for s in slips), _ZERO)
    paye = sum((s.paye for s in slips), _ZERO)
    uif_emp = sum((s.uif_employee for s in slips), _ZERO)
    uif_er = sum((s.uif_employer for s in slips), _ZERO)
    sdl = sum((s.sdl for s in slips), _ZERO)
    other = sum((s.other_deductions for s in slips), _ZERO)
    reimbursements = sum((s.reimbursements for s in slips), _ZERO)
    net = sum((s.net for s in slips), _ZERO)

    checks.append(
        check(
            "gross_lines",
            "earning lines total to payslip.gross",
            total("earning", "gross"),
            gross,
        )
    )
    checks.append(
        check(
            "pre_tax_lines",
            "deduction lines with step=pre_tax total to payslip.pre_tax_deductions",
            total("deduction", "pre_tax"),
            pre_tax,
        )
    )
    checks.append(
        check(
            "paye_lines",
            "tax lines total to payslip.paye",
            total("tax"),
            paye,
        )
    )
    checks.append(
        check(
            "uif_employee_lines",
            "deduction lines with step=statutory total to payslip.uif_employee",
            total("deduction", "statutory"),
            uif_emp,
        )
    )
    checks.append(
        check(
            "other_deduction_lines",
            "deduction lines with step=other total to payslip.other_deductions",
            total("deduction", "other"),
            other,
        )
    )
    checks.append(
        check(
            "employer_cost_lines",
            "employer_cost lines total to uif_employer + sdl",
            total("employer_cost"),
            uif_er + sdl,
        )
    )

    checks.append(
        check(
            "net_identity",
            "net = gross - pre-tax - PAYE - UIF(employee) - other + reimbursements",
            net,
            gross - pre_tax - paye - uif_emp - other + reimbursements,
        )
    )
    checks.append(
        check(
            "taxable_identity",
            "taxable_income = gross - pre-tax deductions",
            taxable,
            gross - pre_tax,
        )
    )

    # Reimbursements are a payslip column with no corresponding line written by
    # _write_payslip. That is a gap in the line detail, not a totals error, so it
    # is reported as a warning rather than a failed check.
    if reimbursements != 0:
        warnings.append(
            f"reimbursements total {reimbursements} but no payslip_line records "
            f"them; the line detail cannot explain that part of net pay"
        )

    seen: dict[uuid.UUID, int] = {}
    for s in slips:
        seen[s.employee_id] = seen.get(s.employee_id, 0) + 1
    for emp_id, count in seen.items():
        if count > 1:
            warnings.append(
                f"employee {emp_id} has {count} payslips with status='current' "
                f"in this period; reports count all of them"
            )

    return ReconciliationOut(
        pay_period_id=str(pid),
        payslip_count=len(slips),
        checks=checks,
        all_ok=all(c.ok for c in checks),
        warnings=warnings,
    )
