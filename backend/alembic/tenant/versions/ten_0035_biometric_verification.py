"""Biometric verification audit table, and one live enrolment per modality.

Revision ID: ten_0035
Revises: ten_0034

Two changes, both requested by the specification.

1. biometric_verification (section 11)

    Every verification outcome must be recorded with employee, actor, method,
    provider, device, failure category and related punch. Until now the outcome
    lived only as a punch flag plus an exception row, which answers "was this
    punch verified" but not "how many verifications failed last month and why".
    Section 11 asks for the second question.

    No template, no ciphertext, no probe and no image is stored here. The
    columns are deliberately narrow: what was attempted, against which
    enrolment, by which provider, and what came back.

    punch_id is nullable and has no foreign key to punch. A verification can
    fail before any punch exists (probe undecodable), and punch is append-only
    with REVOKE UPDATE/DELETE -- a cascading FK from an audit table onto an
    append-only table would be a way to defeat those guards.

2. One live enrolment per modality (section 3B, section 12.29)

    Nothing at the database level stopped two live face enrolments for one
    employee. The application replaces the live row for the modality it is
    enrolling, but two concurrent requests can both read "no live row" and both
    insert. The panel would then show one and verify against the other.

    A partial unique index makes the invariant a database fact rather than a
    convention two callers have to honour. Partial, because revoked rows must
    accumulate as history.

    Existing duplicates would make this migration fail. That is the correct
    outcome: silently choosing one row would destroy the other without a record
    of which was in use.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "ten_0035"
down_revision = "ten_0034"
branch_labels = None
depends_on = None


def _app_role() -> str:
    import os

    return os.environ.get("TENANT_APP_DB_ROLE", "payroll_app")


def upgrade() -> None:
    op.create_table(
        "biometric_verification",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "employee_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("employee.id", ondelete="RESTRICT"),
            nullable=False,
            index=True,
        ),
        # Which enrolment row was compared. Nullable: NOT_ENROLLED and
        # UNAVAILABLE outcomes have no row to point at, and recording them is
        # the point of the table.
        sa.Column(
            "enrolment_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("biometric_enrolment.id", ondelete="SET NULL"),
            nullable=True,
        ),
        # No FK: see the module docstring. punch is append-only.
        sa.Column("punch_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("method", sa.String(20), nullable=False),
        # matched | below_threshold | not_enrolled | consent_missing |
        # config_mismatch | unavailable
        sa.Column("verdict", sa.String(30), nullable=False),
        # Free-text category for a failure (no_face, multiple_faces,
        # probe_invalid, provider_not_configured, ...). Null on success.
        sa.Column("failure_category", sa.String(60), nullable=True),
        sa.Column("score", sa.Numeric(5, 2), nullable=True),
        sa.Column("provider", sa.String(60), nullable=False),
        sa.Column("provider_version", sa.String(60), nullable=False),
        sa.Column("template_version", sa.String(60), nullable=True),
        # Device that submitted. Nullable: clock-in from a browser may have no
        # registered device row if the deployment allows it.
        sa.Column("device_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_index(
        "ix_biometric_verification_created_at",
        "biometric_verification",
        ["created_at"],
    )

    # One live enrolment per employee per modality. Partial, so revoked rows
    # accumulate as history without blocking a re-enrolment.
    op.create_index(
        "uq_biometric_enrolment_live_per_modality",
        "biometric_enrolment",
        ["employee_id", "method"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )

    role = _app_role()
    op.execute(
        f'GRANT SELECT, INSERT ON biometric_verification TO "{role}"'
    )
    # No UPDATE or DELETE grant: this is an audit table. Revocation of an
    # enrolment sets revoked_at on biometric_enrolment; nothing rewrites a
    # verification outcome.


def downgrade() -> None:
    role = _app_role()
    op.execute(f'REVOKE ALL ON biometric_verification FROM "{role}"')
    op.drop_index(
        "uq_biometric_enrolment_live_per_modality",
        table_name="biometric_enrolment",
    )
    op.drop_index(
        "ix_biometric_verification_created_at",
        table_name="biometric_verification",
    )
    op.drop_table("biometric_verification")