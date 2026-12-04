"""ten_0038_payroll_schedule

Adds payroll_schedule and re-keys pay_period by (schedule_id, period_key).

Why the constraint has to change
--------------------------------
pay_period was unique on period_key alone, so a tenant could run exactly one
cadence: '2026_11' could exist once and only once. Weekly and monthly periods
that overlap the same calendar month are precisely what a second schedule is
for, and the old constraint made them impossible.

Why schedule_id is NOT NULL and carries a default
-------------------------------------------------
A nullable schedule_id would be worse than the constraint being removed.
Postgres treats every NULL as distinct inside a unique constraint, so two rows
holding (NULL, '2026_11') would both be accepted and the guard would be gone
while still looking present in the schema.

The default is the fixed id of the seeded MONTHLY schedule. Existing periods
land on it, and the many call sites that build a PayPeriod without naming a
schedule keep their current meaning. Bundle F always passes schedule_id
explicitly; the default exists so that omitting it is safe, not so that it is
invisible.

Ordering
--------
The old constraint is dropped and its replacement created inside one
transaction, under the same name. If this migration fails partway it rolls
back to the constraint it started with -- there is no window where pay_period
is unconstrained.
"""
from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "ten_0038_payroll_schedule"
down_revision = "ten_0037_positions"
branch_labels = None
depends_on = None

# Fixed so that the seeded row and the column default cannot drift apart.
DEFAULT_SCHEDULE_ID = "00000000-0000-4000-8000-00000000e001"

DEFAULT_SCHEDULE_CODE = "MONTHLY"
DEFAULT_SCHEDULE_NAME = "Monthly"
DEFAULT_SCHEDULE_FREQUENCY = "monthly"


def upgrade() -> None:
    op.create_table(
        "payroll_schedule",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("name", sa.String(120), nullable=False),
        sa.Column(
            "frequency",
            sa.String(20),
            nullable=False,
            server_default=DEFAULT_SCHEDULE_FREQUENCY,
        ),
        sa.Column(
            "is_active", sa.Boolean(), nullable=False, server_default=sa.true()
        ),
        sa.Column(
            "row_version", sa.Integer(), nullable=False, server_default="1"
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("code", name="uq_payroll_schedule_code"),
    )

    # Seeded before the column, because the column's default refers to this row.
    op.execute(
        "INSERT INTO payroll_schedule (id, code, name, frequency, is_active) "
        "VALUES ('" + DEFAULT_SCHEDULE_ID + "', '" + DEFAULT_SCHEDULE_CODE + "', "
        "'" + DEFAULT_SCHEDULE_NAME + "', '" + DEFAULT_SCHEDULE_FREQUENCY + "', true) "
        "ON CONFLICT (code) DO NOTHING"
    )

    # NOT NULL in the same statement as the default, so existing rows are placed
    # as the column comes into existence rather than left in a nullable hole.
    op.add_column(
        "pay_period",
        sa.Column(
            "schedule_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey(
                "payroll_schedule.id",
                ondelete="RESTRICT",
                name="fk_pay_period_schedule_id",
            ),
            nullable=False,
            server_default=DEFAULT_SCHEDULE_ID,
        ),
    )
    op.create_index(
        "ix_pay_period_schedule_id", "pay_period", ["schedule_id"]
    )

    op.drop_constraint(
        "uq_pay_period_key", "pay_period", type_="unique"
    )
    op.create_unique_constraint(
        "uq_pay_period_key", "pay_period", ["schedule_id", "period_key"]
    )


def downgrade() -> None:
    # Refuses rather than loses data: if two schedules now share a period_key,
    # going back to UNIQUE(period_key) cannot be satisfied.
    op.drop_constraint("uq_pay_period_key", "pay_period", type_="unique")
    op.create_unique_constraint(
        "uq_pay_period_key", "pay_period", ["period_key"]
    )
    op.drop_index("ix_pay_period_schedule_id", table_name="pay_period")
    op.drop_column("pay_period", "schedule_id")
    op.drop_table("payroll_schedule")
