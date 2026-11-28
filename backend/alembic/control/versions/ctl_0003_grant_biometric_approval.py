"""Grant the application role access to biometric_approval.

Revision ID: ctl_0003
Revises: ctl_0002

ctl_0002 created the table as the migration role (database_url_control_admin).
Nothing granted privileges to the application role (database_url_control), so
every query against it failed with:

    psycopg.errors.InsufficientPrivilege: permission denied for table
    biometric_approval

That blocked consent recording, the approval gate, and enrolment -- the whole
feature -- while every unit test passed, because tests run migrations and then
connect with a role that already owns the schema.

Why this is a separate migration rather than an edit to ctl_0002:

    ctl_0002 has already been applied to the control database. Editing an
    applied migration means the file no longer describes the database, and
    anyone who has run it keeps the broken state with no way to notice.

Why the role is read from the environment rather than hardcoded:

    Tenant migrations define _app_role() locally in each file for the same
    reason: the role name is deployment configuration, not schema. The default
    matches TENANT_APP_DB_ROLE's default so a correctly configured deployment
    needs no extra setting.

Grants are the minimum the application needs:
    SELECT, INSERT, UPDATE, DELETE  -- the gate reads, seeds write, status
                                      changes update, revocation deletes
    no DDL, no TRUNCATE, no ownership
"""
from __future__ import annotations

import os

from alembic import op

revision = "ctl_0003"
down_revision = "ctl_0002"
branch_labels = None
depends_on = None

TABLE = "biometric_approval"


def _app_role() -> str:
    """The application role. Same default as TENANT_APP_DB_ROLE."""
    return os.environ.get("TENANT_APP_DB_ROLE", "payroll_app")


def upgrade() -> None:
    role = _app_role()
    op.execute(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {TABLE} TO "{role}"')
    # No sequence grant: the primary key is a UUID supplied by the application,
    # not a serial, so there is no sequence to advance.


def downgrade() -> None:
    role = _app_role()
    op.execute(f'REVOKE ALL ON {TABLE} FROM "{role}"')