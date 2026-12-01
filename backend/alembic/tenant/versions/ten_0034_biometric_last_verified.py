"""biometric_enrolment.last_verified_at

Revision ID: ten_0034
Revises: ten_0033

The biometrics page has to show "last verification date" (spec section 2), and
nothing in the schema could answer it. The verification result lands on
punch.match_score, but a punch does not say which enrolment row it was compared
against -- and once a template is replaced, older punches refer to a row that is
already gone.

Storing the timestamp on the enrolment answers the question that is actually
asked: when was this enrolment last used successfully?

Why nullable with no default:

    Enrolment happens before any verification, so every row legitimately has
    NULL here until first use. A default of now() would claim a verification
    that never happened.

Why no index:

    Read one row at a time, by primary key, as part of the biometrics panel. An
    index would cost writes on every biometric punch for no read benefit.

No GRANT statement: biometric_enrolment already exists and is granted, and a new
column inherits the table's privileges.
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "ten_0034"
down_revision = "ten_0033"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "biometric_enrolment",
        sa.Column("last_verified_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("biometric_enrolment", "last_verified_at")