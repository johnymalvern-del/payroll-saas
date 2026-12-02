"""Deduction type employer contribution fields.

Revision ID: ten_0036_employer_match
Revises: ten_0035

Adds two nullable columns to deduction_type so an employer contribution can be
expressed. Without them payslip.employer_costs can only hold UIF-employer and
SDL, so cost-to-company understates every employer pension and medical
contribution a client pays.

Both columns are nullable with no default, so existing rows are untouched and no
payroll recalculates. The check constraint allows at most one to be set: a
percentage match and a fixed amount on the same row would be ambiguous, and
summing them would double the employer cost.

The revision id is 23 characters because alembic_version.version_num is
VARCHAR(32). An earlier id of 34 characters ran its DDL, failed writing the
version row, and rolled the whole migration back.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "ten_0036_employer_match"
down_revision = "ten_0035"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "deduction_type",
        sa.Column("employer_match_rate", sa.Numeric(6, 4), nullable=True),
    )
    op.add_column(
        "deduction_type",
        sa.Column("employer_match_amount", sa.Numeric(14, 2), nullable=True),
    )
    op.create_check_constraint(
        "ck_deduction_type_one_employer_match",
        "deduction_type",
        "employer_match_rate IS NULL OR employer_match_amount IS NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_deduction_type_one_employer_match",
        "deduction_type",
        type_="check",
    )
    op.drop_column("deduction_type", "employer_match_amount")
    op.drop_column("deduction_type", "employer_match_rate")
