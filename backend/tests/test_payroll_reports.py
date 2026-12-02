"""Payroll reports and reconciliation (M8).

Seeds payslips directly via ORM, following test_payroll_payslips.py. The schema
constraint uq_payslip_period_employee_rev (pay_period_id, employee_id, revision)
means a second payslip for the same employee needs a higher revision -- which is
exactly the double-count scenario these tests exist to cover.

Two tests encode defects found while building the reports, not hypotheticals:

    test_summary_excludes_superseded_revisions
        payslip is unique on (period, employee, revision), so a recalculated
        employee has several rows. Summing all of them produces a total that is
        larger and entirely believable.

    test_deduction_breakdown_excludes_employer_costs
        the runner writes line_type='employer_cost' rows for UIF-employer and
        SDL. The first version of the breakdown grouped by step alone and
        reported employer contributions as employee deductions.

The reconciliation tests build payslips with the exact line shape
payroll_runner._write_payslip produces:

    earning       step=gross
    deduction     step=pre_tax / other
    tax           step=tax
    deduction     step=statutory      (UIF employee)
    employer_cost step=employer_cost  (UIF employer, SDL)
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.orm import Session

from app.api.v1.payroll_reports import (
    deduction_breakdown,
    employee_earnings,
    payroll_summary,
    reconciliation,
    statutory_liabilities,
)
from app.core.errors import AppError
from app.core.security import hash_password
from app.services.payroll_pipeline import PayslipDraft
from app.db.tenant.models.pay import (
    PayPeriod,
    PayrollRun,
    Payslip,
    PayslipLine,
)
from app.db.tenant.models.people import Employee
from app.db.tenant.session import get_tenant_engine


@dataclass
class _DisposableTenant:
    slug: str
    tenant_db_name: str
    subscriber_id: uuid.UUID


@pytest.fixture()
def disposable_tenant() -> Iterator[_DisposableTenant]:
    from app.db.control.models import Subscriber
    from app.db.control.session import control_session
    from app.services.provisioning import (
        _drop_tenant_database,
        _tenant_db_name,
        provision_tenant,
    )

    slug = f"rep-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Reports Test",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    try:
        yield _DisposableTenant(
            slug=result.slug,
            tenant_db_name=result.tenant_db_name,
            subscriber_id=result.subscriber_id,
        )
    finally:
        try:
            _drop_tenant_database(db_name)
        except Exception:
            pass
        with control_session() as session:
            row = (
                session.query(Subscriber)
                .filter(Subscriber.slug == slug)
                .one_or_none()
            )
            if row is not None:
                session.delete(row)


@pytest.fixture()
def db(disposable_tenant) -> Iterator[Session]:
    session = Session(get_tenant_engine(disposable_tenant.tenant_db_name))
    try:
        yield session
    finally:
        session.close()


def _employee(db: Session, code: str) -> Employee:
    emp = Employee(
        employee_code=code,
        first_name=code,
        last_name="Test",
        hire_date=date(2024, 1, 1),
        status="active",
        employee_type="hourly",
        pay_basis="hourly",
        pay_frequency="monthly",
        row_version=1,
    )
    db.add(emp)
    db.commit()
    return emp


def _period(db: Session, key: str = "2026-03") -> PayPeriod:
    p = PayPeriod(
        period_key=key,
        start_date=date(2026, 3, 1),
        end_date=date(2026, 3, 31),
        pay_date=date(2026, 3, 25),
        status="open",
        cutoff_at=datetime.now(timezone.utc) + timedelta(days=10),
        row_version=1,
    )
    db.add(p)
    db.commit()
    return p


def _run(db: Session, period: PayPeriod) -> PayrollRun:
    r = PayrollRun(
        pay_period_id=period.id,
        kind="final",
        revision=1,
        status="completed",
        rules_snapshot={},
    )
    db.add(r)
    db.commit()
    return r


# Default figures used by every payslip unless a test overrides them.
_GROSS = Decimal("10000.00")
_PRE_TAX = Decimal("500.00")
_TAXABLE = _GROSS - _PRE_TAX
_PAYE = Decimal("1800.00")
_UIF_EMP = Decimal("140.00")
_UIF_ER = Decimal("140.00")
_SDL = Decimal("100.00")
_OTHER = Decimal("200.00")
_NET = _TAXABLE - _PAYE - _UIF_EMP - _OTHER


def _employer_costs_snapshot(uif_employer: Decimal, sdl: Decimal) -> dict:
    """The employer_costs JSONB as payroll_runner would write it.

    PayslipDraft.employer_costs() is the single source of that shape. Using it
    here means the fixture cannot drift from production key names.
    """
    draft = PayslipDraft()
    draft.uif_employer = uif_employer
    draft.sdl = sdl
    return draft.employer_costs()


def _payslip(
    db: Session,
    period: PayPeriod,
    run: PayrollRun,
    employee: Employee,
    *,
    revision: int = 1,
    status: str = "current",
    gross: Decimal = _GROSS,
    pre_tax: Decimal = _PRE_TAX,
    paye: Decimal = _PAYE,
    uif_employee: Decimal = _UIF_EMP,
    uif_employer: Decimal = _UIF_ER,
    sdl: Decimal = _SDL,
    other: Decimal = _OTHER,
    net: Decimal | None = None,
    with_lines: bool = True,
    line_overrides: dict[str, Decimal] | None = None,
) -> Payslip:
    """Create a payslip with the line shape _write_payslip produces."""
    real_net = net if net is not None else (gross - pre_tax - paye - uif_employee - other)

    slip = Payslip(
        payroll_run_id=run.id,
        pay_period_id=period.id,
        employee_id=employee.id,
        revision=revision,
        status=status,
        gross=gross,
        pre_tax_deductions=pre_tax,
        taxable_income=gross - pre_tax,
        paye=paye,
        uif_employee=uif_employee,
        uif_employer=uif_employer,
        sdl=sdl,
        other_deductions=other,
        reimbursements=Decimal("0.00"),
        net=real_net,
        # Built from the runner's own method, not a hand-written dict. The
        # report subtracts whichever keys the snapshot already contains as
        # columns, so the fixture must carry the same shape the runner writes.
        employer_costs=_employer_costs_snapshot(uif_employer, sdl),
        snapshot={},
        calculation_context={},
    )
    db.add(slip)
    db.flush()

    if with_lines:
        over = line_overrides or {}
        specs = [
            ("earning", "gross", "Basic", over.get("gross", gross)),
            ("deduction", "pre_tax", "Pension", over.get("pre_tax", pre_tax)),
            ("tax", "tax", "PAYE", over.get("tax", paye)),
            (
                "deduction",
                "statutory",
                "UIF (employee)",
                over.get("statutory", uif_employee),
            ),
            ("deduction", "other", "Other", over.get("other", other)),
            (
                "employer_cost",
                "employer_cost",
                "UIF (employer)",
                over.get("employer_uif", uif_employer),
            ),
            ("employer_cost", "employer_cost", "SDL", over.get("employer_sdl", sdl)),
        ]
        for i, (line_type, step, label, amount) in enumerate(specs):
            db.add(
                PayslipLine(
                    payslip_id=slip.id,
                    line_type=line_type,
                    step=step,
                    sort_order=i,
                    label=label,
                    amount=amount,
                    source_ref={},
                )
            )
    db.commit()
    return slip


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def test_summary_totals_from_persisted_payslips(db):
    period = _period(db)
    run = _run(db, period)
    alice = _employee(db, "RPT001")
    bob = _employee(db, "RPT002")
    _payslip(db, period, run, alice)
    _payslip(db, period, run, bob)

    out = payroll_summary(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.headcount == 2
    assert out.gross == _GROSS * 2
    assert out.paye == _PAYE * 2
    assert out.uif_employee == _UIF_EMP * 2
    assert out.net == _NET * 2


def test_summary_excludes_superseded_revisions(db):
    """A recalculated employee must be counted once, not twice.

    payslip is unique on (period, employee, revision). Revision 1 is superseded
    when revision 2 is written with status='current'; summing both would report
    nearly double the payroll for that employee.
    """
    period = _period(db)
    run = _run(db, period)
    emp = _employee(db, "RPT003")

    _payslip(db, period, run, emp, revision=1, status="superseded")

    db_payslip = _payslip(db, period, run, emp, revision=2, status="current")
    out = payroll_summary(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.headcount == 1, "the superseded revision must not be counted"
    assert out.gross == db_payslip.gross


def test_employer_cost_separate_from_employee_deductions(db):
    period = _period(db)
    run = _run(db, period)
    _payslip(db, period, run, _employee(db, "RPT004"))

    out = payroll_summary(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.net != out.employer_total_cost, (
        "net pay and employer cost are different amounts and must never be "
        "presented as equal"
    )
    assert out.employer_total_cost == _GROSS + _UIF_ER + _SDL
    assert out.employee_deductions_total == _PRE_TAX + _PAYE + _UIF_EMP + _OTHER


def test_summary_on_empty_period_returns_zero(db):
    period = _period(db)

    out = payroll_summary(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.headcount == 0
    assert out.gross == Decimal("0.00")
    assert out.net == Decimal("0.00")


def test_summary_unknown_period_raises(db):
    with pytest.raises(AppError) as exc:
        payroll_summary(db, str(uuid.uuid4()), user=SimpleNamespace(id=None))
    assert exc.value.code == "pay_period_not_found"


# ---------------------------------------------------------------------------
# Statutory
# ---------------------------------------------------------------------------


def test_statutory_splits_employee_and_employer(db):
    period = _period(db)
    run = _run(db, period)
    _payslip(db, period, run, _employee(db, "RPT005"))

    out = statutory_liabilities(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.paye == _PAYE
    assert out.uif_employee == _UIF_EMP
    assert out.uif_employer == _UIF_ER
    assert out.uif_total == _UIF_EMP + _UIF_ER
    assert out.sdl == _SDL
    assert out.total_liability == _PAYE + _UIF_EMP + _UIF_ER + _SDL


def test_statutory_excludes_superseded_revisions(db):
    period = _period(db)
    run = _run(db, period)
    emp = _employee(db, "RPT006")
    _payslip(db, period, run, emp, revision=1, status="superseded")
    _payslip(db, period, run, emp, revision=2, status="current")

    out = statutory_liabilities(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.payslip_count == 1
    assert out.paye == _PAYE


# ---------------------------------------------------------------------------
# Employee earnings
# ---------------------------------------------------------------------------


def test_employee_earnings_one_row_per_current_payslip(db):
    period = _period(db)
    run = _run(db, period)
    alice = _employee(db, "RPT007")
    bob = _employee(db, "RPT008")
    _payslip(db, period, run, alice, revision=1, status="superseded")
    _payslip(db, period, run, alice, revision=2, status="current")
    _payslip(db, period, run, bob)

    rows = employee_earnings(db, str(period.id), user=SimpleNamespace(id=None))

    assert len(rows) == 2
    codes = {r.employee_code for r in rows}
    assert codes == {"RPT007", "RPT008"}
    for r in rows:
        assert r.employer_total_cost == _GROSS + _UIF_ER + _SDL


# ---------------------------------------------------------------------------
# Deduction breakdown
# ---------------------------------------------------------------------------


def test_deduction_breakdown_excludes_employer_costs(db):
    """Employer contributions are not deductions from the employee.

    The runner writes line_type='employer_cost' with step='employer_cost'. An
    earlier version of this report grouped by step alone, so UIF (employer) and
    SDL appeared as though they were withheld from the employee.
    """
    period = _period(db)
    run = _run(db, period)
    _payslip(db, period, run, _employee(db, "RPT009"))

    rows = deduction_breakdown(db, str(period.id), user=SimpleNamespace(id=None))

    codes = {r.code for r in rows}
    assert "employer_cost" not in codes, (
        "employer contributions must not appear in an employee deduction report"
    )
    by_step = {r.code: r.total for r in rows}
    assert by_step["pre_tax"] == _PRE_TAX
    assert by_step["tax"] == _PAYE
    assert by_step["statutory"] == _UIF_EMP
    assert by_step["other"] == _OTHER


def test_deduction_breakdown_counts_employees_per_step(db):
    period = _period(db)
    run = _run(db, period)
    _payslip(db, period, run, _employee(db, "RPT010"))
    _payslip(db, period, run, _employee(db, "RPT011"))

    rows = deduction_breakdown(db, str(period.id), user=SimpleNamespace(id=None))

    by_step = {r.code: r for r in rows}
    assert by_step["tax"].employee_count == 2
    assert by_step["tax"].total == _PAYE * 2


# ---------------------------------------------------------------------------
# Reconciliation
# ---------------------------------------------------------------------------


def _checks_by_name(result) -> dict:
    return {c.name: c for c in result.checks}


def test_reconciliation_all_checks_pass_on_correct_payslip(db):
    period = _period(db)
    run = _run(db, period)
    _payslip(db, period, run, _employee(db, "RPT012"))

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))

    failing = [c for c in out.checks if not c.ok]
    assert not failing, [(c.name, c.difference) for c in failing]
    assert out.all_ok is True


def test_reconciliation_detects_gross_line_mismatch(db):
    """A line that disagrees with its payslip column fails only that check."""
    period = _period(db)
    run = _run(db, period)
    _payslip(
        db,
        period,
        run,
        _employee(db, "RPT013"),
        line_overrides={"gross": _GROSS - Decimal("50.00")},
    )

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))
    checks = _checks_by_name(out)

    assert checks["gross_lines"].ok is False
    assert checks["gross_lines"].difference == Decimal("-50.00")
    assert checks["taxable_identity"].ok is True
    assert out.all_ok is False


def test_reconciliation_detects_employer_cost_mismatch(db):
    period = _period(db)
    run = _run(db, period)
    _payslip(
        db,
        period,
        run,
        _employee(db, "RPT014"),
        line_overrides={"employer_sdl": Decimal("0.00")},
    )

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))
    checks = _checks_by_name(out)

    assert checks["employer_cost_lines"].ok is False
    assert checks["employer_cost_lines"].difference == -_SDL


def test_reconciliation_detects_net_identity_break(db):
    """net disagrees with its own components -- the figure a payslip pays."""
    period = _period(db)
    run = _run(db, period)
    _payslip(
        db,
        period,
        run,
        _employee(db, "RPT015"),
        net=_NET + Decimal("100.00"),
    )

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))
    checks = _checks_by_name(out)

    assert checks["net_identity"].ok is False
    assert checks["net_identity"].difference == Decimal("100.00")


def test_reconciliation_returns_result_when_failing(db):
    """A discrepancy must be reported, not withheld.

    Section 8 of the programme requires differences to be surfaced. An exception
    or a 4xx would hide exactly what the operator needs to see.
    """
    period = _period(db)
    run = _run(db, period)
    _payslip(
        db,
        period,
        run,
        _employee(db, "RPT016"),
        gross=_GROSS + Decimal("1.00"),
        net=_NET,
    )

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.all_ok is False
    assert len(out.checks) > 0
    assert all(hasattr(c, "difference") for c in out.checks)


def test_reconciliation_warns_when_no_payslips(db):
    period = _period(db)

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))

    assert out.payslip_count == 0
    assert out.all_ok is False
    assert any("no payslips" in w for w in out.warnings)


def test_reconciliation_warns_on_duplicate_current_revisions(db):
    """Two status='current' rows for one employee is a state reports cannot fix."""
    period = _period(db)
    run = _run(db, period)
    emp = _employee(db, "RPT017")
    _payslip(db, period, run, emp, revision=1, status="current")
    _payslip(db, period, run, emp, revision=2, status="current")

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))

    assert any("status='current'" in w for w in out.warnings)


def test_reconciliation_warns_when_reimbursements_have_no_lines(db):
    """reimbursements is a payslip column with no corresponding line.

    The totals still reconcile through net_identity, but the line detail cannot
    explain that part of net pay. Reported as a warning, not a failure.
    """
    period = _period(db)
    run = _run(db, period)
    emp = _employee(db, "RPT018")

    slip = _payslip(db, period, run, emp)
    slip.reimbursements = Decimal("250.00")
    slip.net = slip.net + Decimal("250.00")
    db.commit()

    out = reconciliation(db, str(period.id), user=SimpleNamespace(id=None))

    assert any("reimbursements" in w for w in out.warnings)


# ---------------------------------------------------------------------------
# Permission wiring
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "view",
    [
        payroll_summary,
        employee_earnings,
        deduction_breakdown,
        statutory_liabilities,
        reconciliation,
    ],
)
def test_every_report_declares_a_permission_dependency(view):
    """Every report declares a FastAPI dependency on its user parameter.

    The parameter is Annotated[Any, Depends(...)] = None, so:
      - .default is None whether or not a dependency exists
      - get_origin returns the underlying type, not Annotated

    Both of those mistakes report every endpoint as unprotected while the wiring
    is correct. This reads the annotation's repr instead.

    Structural only: it proves a dependency is declared, not that a caller
    without payroll_preview is refused. That behavioural check belongs in the
    API-level permission suite, where a client and roles exist.
    """
    import inspect

    sig = inspect.signature(view)
    assert "user" in sig.parameters, f"{view.__name__} takes no user parameter"

    rendered = str(sig.parameters["user"].annotation)
    assert "Depends" in rendered, (
        f"{view.__name__}: user annotation carries no Depends, so FastAPI "
        f"installs no permission check. annotation={rendered}"
    )
