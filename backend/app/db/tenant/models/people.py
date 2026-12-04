"""Tenant ORM models: employees, users, scopes, biometric consent.

Columns that hold encrypted content (national_id_encrypted,
bank_account_number_encrypted, mfa_secret_encrypted) are plain Text at the
database level. The application encrypts before writing and decrypts after
reading, using TenantCrypto. This is deliberate: a ContextVar-held key is
not visible across FastAPI thread boundaries, so the key must be passed as
a value, not carried implicitly.

Columns added by migration 0008:
  * Employee.row_version - optimistic-concurrency guard for PATCH
    /api/v1/employees/{id}. row_version was already present on Company,
    Branch, Site and Department (see migration 0004); 1C.8 adds it here so
    employee PATCH follows the same contract as the other organisation
    endpoints.

Biometric consent and enrolment (ten_0032)

BiometricConsent originally recorded only that consent was *given*. Nothing
recorded that it was later withdrawn, so withdrawal could not be represented
without deleting the row -- which would erase the evidence that consent was
ever given, the opposite of what an audit needs. ten_0032 adds withdrawn_at
and withdrawn_by; the row is now never deleted.

BiometricEnrolment.template_encrypted is NOT NULL. That is a deliberate
second gate behind the approval requirement in section 8 of the privacy
policy: no enrolment row can exist without an actual template, so there is
no code path that could record a biometric enrolment while the gate is
closed.

consent_id uses ondelete="RESTRICT" rather than CASCADE: deleting a consent
row must not silently delete the enrolment that depended on it. The row is
never deleted in practice, and the constraint says so at the database level.

Non-biometric fallback (ten_0033, policy section 4)

Employee.pin_hash is the credential for the attendance fallback that section 4
requires. Two deliberate choices:

  * It is a one-way argon2 hash, NOT an *_encrypted column. The encryption
    columns above exist because those values are read back and displayed. A PIN
    is only ever compared, so it must not be recoverable -- a stolen tenant
    database then yields no PINs.

  * pin_failed_attempts and pin_locked_until are the real defence. A 6-digit
    PIN is 10^6 values; hashing makes each guess expensive but bounds nothing
    about how many are attempted. The counter does.
"""
from __future__ import annotations

import uuid  # noqa: F401 - required because Mapped[uuid.UUID] annotations resolve at runtime
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
    true,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, uuid_pk


class Employee(Base, TimestampMixin):
    __tablename__ = "employee"
    __table_args__ = (UniqueConstraint("employee_code", name="uq_employee_code"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    employee_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(120), nullable=False)
    last_name: Mapped[str] = mapped_column(String(120), nullable=False)
    national_id_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    email: Mapped[str | None] = mapped_column(String(255), nullable=True, index=True)
    mobile: Mapped[str | None] = mapped_column(String(40), nullable=True)
    date_of_birth: Mapped[date | None] = mapped_column(Date, nullable=True)
    hire_date: Mapped[date] = mapped_column(Date, nullable=False)
    termination_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="active")
    job_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    branch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("branch.id", ondelete="SET NULL"), nullable=True
    )
    site_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("site.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    department_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("department.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )

    # ten_0037_positions. Nullable and separate from job_title, which stays as
    # free text. ON DELETE SET NULL matches the migration; the DELETE endpoint
    # refuses while any employee still holds the position, so the database
    # cascade is a safety net rather than the intended path.
    position_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("position.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    manager_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employee.id", ondelete="SET NULL"), nullable=True
    )
    employee_type: Mapped[str] = mapped_column(String(20), nullable=False, default="hourly")
    pay_basis: Mapped[str] = mapped_column(String(20), nullable=False, default="hourly")
    pay_frequency: Mapped[str] = mapped_column(String(20), nullable=False, default="monthly")
    base_rate: Mapped[float | None] = mapped_column(Numeric(18, 6), nullable=True)
    overtime_eligible: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    clocks: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    work_pattern_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    default_shift_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    bank_name: Mapped[str | None] = mapped_column(String(120), nullable=True)
    bank_account_number_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    bank_branch_code: Mapped[str | None] = mapped_column(String(20), nullable=True)
    account_type: Mapped[str | None] = mapped_column(String(40), nullable=True)
    tax_number: Mapped[str | None] = mapped_column(String(40), nullable=True)
    medical_aid_dependants: Mapped[int] = mapped_column(nullable=False, default=0)
    retirement_fund_flags: Mapped[str | None] = mapped_column(String(120), nullable=True)
    uif_exempt: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    contracted_weekly_hours: Mapped[float | None] = mapped_column(Numeric(5, 2), nullable=True)
    medical_scheme_members: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    row_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    # Non-biometric fallback (ten_0033, policy section 4). One-way hash, never
    # decrypted -- see the module docstring for why this differs from the
    # *_encrypted columns above.
    pin_hash: Mapped[str | None] = mapped_column(String(255), nullable=True)
    pin_set_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Lockout state is the real bound on guessing; argon2 alone is not.
    pin_failed_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    pin_locked_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )


class EmployeePayHistory(Base, TimestampMixin):
    __tablename__ = "employee_pay_history"
    __table_args__ = (
        Index(
            "ix_employee_pay_history_employee_approved_rate",
            "employee_id",
            text("effective_from DESC"),
            postgresql_where=text("status = 'approved'"),
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    base_rate: Mapped[float] = mapped_column(Numeric(18, 6), nullable=False)
    effective_from: Mapped[date] = mapped_column(Date, nullable=False)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    approved_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    decided_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    decision_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")
    source_assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee_salary_structure_assignment.id", ondelete="RESTRICT"),
        nullable=True,
    )


class User(Base, TimestampMixin):
    __tablename__ = "user"
    __table_args__ = (UniqueConstraint("username", name="uq_user_username"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    username: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    employee_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("employee.id", ondelete="SET NULL"), nullable=True
    )
    role: Mapped[str] = mapped_column(String(30), nullable=False, default="employee")
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    must_change_password: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text, nullable=True)
    failed_attempts: Mapped[int] = mapped_column(nullable=False, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    row_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )


class UserScope(Base, TimestampMixin):
    __tablename__ = "user_scope"

    id: Mapped[uuid.UUID] = uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("user.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    scope_type: Mapped[str] = mapped_column(String(20), nullable=False)
    scope_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)


class BiometricConsent(Base, TimestampMixin):
    __tablename__ = "biometric_consent"

    id: Mapped[uuid.UUID] = uuid_pk()
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    consent_text_version: Mapped[str] = mapped_column(String(40), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    captured_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )
    method: Mapped[str] = mapped_column(String(40), nullable=False, default="digital")
    # Withdrawal (ten_0032). The row is never deleted: policy section 2
    # requires the revocation to be auditable, and deleting the row would
    # erase the record that consent was ever given.
    withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    withdrawn_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("user.id", ondelete="SET NULL"), nullable=True
    )


class BiometricEnrolment(Base, TimestampMixin):
    __tablename__ = "biometric_enrolment"

    id: Mapped[uuid.UUID] = uuid_pk()
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    template_encrypted: Mapped[str] = mapped_column(Text, nullable=False)
    vendor: Mapped[str] = mapped_column(String(60), nullable=False)
    template_version: Mapped[str] = mapped_column(String(40), nullable=False)
    consent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("biometric_consent.id", ondelete="RESTRICT"),
        nullable=False,
    )
    enrolled_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # When this enrolment was last used to verify a successful punch.
    # NULL until first use: a row is created before any verification has
    # happened, so a default of now() would claim a verification that never
    # took place.
    last_verified_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

# END OF FILE


# --- M6: biometric verification audit (table created by ten_0035) ---
# Decimal and Numeric are aliased because this is the only model in the file
# that needs them, and an alias cannot collide with an existing import.
from decimal import Decimal as _Dec
from sqlalchemy import Numeric as _Num


class BiometricVerification(Base):
    """One verification attempt. Append-only by grant: no UPDATE, no DELETE.

    Separate from punch because a verification can fail before any punch exists,
    and a punch can exist with no verification (PIN, code). Recording only the
    intersection would lose both kinds of row -- and the failure categories the
    specification asks for exist only where no successful punch did.

    Holds no template, ciphertext, probe or image.
    """

    __tablename__ = "biometric_verification"

    id: Mapped[uuid.UUID] = uuid_pk()
    employee_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("employee.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    # Nullable: NOT_ENROLLED and UNAVAILABLE outcomes have no enrolment row.
    enrolment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("biometric_enrolment.id", ondelete="SET NULL"),
        nullable=True,
    )
    # No FK to punch: punch is append-only with REVOKE UPDATE/DELETE, and a
    # cascading FK from an audit table onto it would be a way around those.
    punch_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    method: Mapped[str] = mapped_column(String(20), nullable=False)
    verdict: Mapped[str] = mapped_column(String(30), nullable=False)
    failure_category: Mapped[str | None] = mapped_column(String(60), nullable=True)
    score: Mapped[_Dec | None] = mapped_column(_Num(5, 2), nullable=True)
    provider: Mapped[str] = mapped_column(String(60), nullable=False)
    provider_version: Mapped[str] = mapped_column(String(60), nullable=False)
    template_version: Mapped[str | None] = mapped_column(String(60), nullable=True)
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
