"""Job positions, and employee.position_id.

Revision ID: ten_0037_positions
Revises: ten_0036_employer_match

Phase 1.3 of the roadmap names "Job positions" explicitly, and Phase 9 needs a
stable identifier for "what role does this shift require". employee.job_title is
free text: the same job typed as "Operations Manager", "Ops Manager" and
"operations manager" becomes three roles, and no report can count headcount by
position.

The column is kept. This migration adds a table and a nullable link; it does not
rewrite any data. Existing rows keep their job_title and get position_id = NULL,
so nothing changes until an administrator links them.

department_id is nullable on purpose. A role like "Driver" or "Director" is not
owned by one department, and forcing a parent would create a fake department just
to satisfy a constraint.

code is unique two ways: a unique constraint (byte-exact, from the ORM model) and
a functional index on lower(btrim(code)), following ten_0005. Without the second,
"HQ" and "hq" are two different positions.

Revision id length: 18 characters. alembic_version.version_num is VARCHAR(32) and
a longer id fails after its DDL has already run, which rolls the migration back.
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ten_0037_positions"
down_revision: Union[str, Sequence[str], None] = "ten_0036_employer_match"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "position",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("department_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column(
            "is_active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "row_version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="position_pkey"),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["department.id"],
            name="fk_position_department_id",
            ondelete="SET NULL",
        ),
        sa.UniqueConstraint("code", name="uq_position_code"),
    )
    op.create_index("ix_position_department_id", "position", ["department_id"])
    # Case-insensitive uniqueness, per the ten_0005 precedent for branch.code.
    op.execute(
        "CREATE UNIQUE INDEX uq_position_code_lower "
        "ON position (lower(btrim(code)))"
    )

    op.add_column(
        "employee",
        sa.Column("position_id", postgresql.UUID(as_uuid=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_employee_position_id",
        "employee",
        "position",
        ["position_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_employee_position_id", "employee", ["position_id"])


def downgrade() -> None:
    op.drop_index("ix_employee_position_id", table_name="employee")
    op.drop_constraint("fk_employee_position_id", "employee", type_="foreignkey")
    op.drop_column("employee", "position_id")

    op.execute("DROP INDEX IF EXISTS uq_position_code_lower")
    op.drop_index("ix_position_department_id", table_name="position")
    op.drop_table("position")