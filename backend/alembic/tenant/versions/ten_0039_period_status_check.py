"""Constrain pay_period.status to a known set.

Revision ID: ten_0039_period_status
Revises: ten_0038_payroll_schedule

Before this, `status` was String(20) NOT NULL DEFAULT 'open' with no allowed-value
constraint. A typo -- 'lockd' instead of 'locked' -- would be accepted by the
database, and then:

  * payroll_period_guard:88 (`if period.status != "locked"`) refuses every
    adjustment on the period forever, because it never reads 'locked';
  * payroll_runner:1642 (`if pay_period.status == "locked"`) does NOT refuse
    finalise, because it never reads 'locked' either.

So a one-character bug produced a period that is permanently unadjustable and
still finalisable -- a double pay run reachable from a typo. The constraint makes
that a write error at the point of the mistake.

'all closed' is included because salary_assignment_service.py:106 branches on the
literal 'open', so a 'closed' period already has observable behaviour there,
even though nothing in backend/app writes it. Constraining it away would be the
schema asserting that a value live code reacts to cannot exist.

This does NOT reconcile the inconsistency that 'closed' is treated as open by
payroll_period_guard. That is a behavioural question, not a schema one.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "ten_0039_period_status"
down_revision = "ten_0038_payroll_schedule"
branch_labels = None
depends_on = None

CONSTRAINT_NAME = "ck_pay_period_status"
ALLOWED = ("open", "locked", "closed")
_ALLOWED_SQL = ", ".join(f"'{v}'" for v in ALLOWED)


def upgrade() -> None:
    # Refuse rather than fail mid-DDL if any existing row already holds an
    # unexpected value. Adding a CHECK to rows that violate it raises a bare
    # IntegrityError naming no row; this names them.
    bind = op.get_bind()
    offenders = bind.execute(
        sa.text(
            f"select distinct status from pay_period "
            f"where status is null or status not in ({_ALLOWED_SQL})"
        )
    ).scalars().all()
    if offenders:
        raise RuntimeError(
            "pay_period.status holds values outside the allowed set "
            f"{ALLOWED}: {offenders}. Nothing has been changed."
        )

    op.create_check_constraint(CONSTRAINT_NAME, "pay_period", f"status in ({_ALLOWED_SQL})")


def downgrade() -> None:
    op.drop_constraint(CONSTRAINT_NAME, "pay_period", type_="check")