"""Statutory rate management endpoints (M7 admin surface).

Until now statutory_loader.apply_document was reachable only from tests. There
was no way for a payroll administrator to load a tax year, inspect an active
table, or retire one -- so the control database's statutory_table had a schema
and zero rows, and every payroll run raised 409 statutory_table_missing.

Four operations, matching how rates actually change:

    GET    /payroll/statutory/tables              what is loaded, by type
    GET    /payroll/statutory/tables/{id}         one table with every row
    POST   /payroll/statutory/validate            dry run: errors and diff only
    POST   /payroll/statutory/apply               load a version, typed-confirmed
    POST   /payroll/statutory/{id}/end-date       retire a version

Why validate is separate from apply:

    The loader already computes a diff and validates contiguity. An administrator
    should see "bracket 3: 26% -> 27%, threshold 95,750 -> 99,000" and a list of
    errors BEFORE a new tax year replaces the active one. Applying first and
    reading errors afterwards is how a bad bracket reaches a payslip.

Permissions:

    PAYROLL_PREVIEW to read, PAYROLL_FINALISE to write. Reused rather than adding
    STATUTORY_MANAGE, deliberately: the effect is identical (only payroll_admin
    holds FINALISE; hr holds PREVIEW), and adding a permission means mirroring it
    in the hand-written SECTION_6_MATRIX in test_permissions.py. A permission
    change during a payroll programme is avoidable risk for no behavioural gain.

Statutory tables live in the CONTROL database, not the tenant database. Rates are
national, not per-tenant -- every subscriber paying ZA PAYE uses the same
brackets. Tenant isolation still applies to the employees being paid; it does not
apply to the tax table itself.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import text

from app.api.v1.statutory_schemas import (
    StatutoryApplyIn,
    StatutoryApplyOut,
    StatutoryCoverageOut,
    StatutoryCoverageRow,
    StatutoryDiffOut,
    StatutoryEndDateIn,
    StatutoryRowOut,
    StatutoryTableDetailOut,
    StatutoryTableOut,
    StatutoryValidateIn,
    StatutoryValidateOut,
)
from app.core.errors import AppError
from app.core.permissions import Permission, require_permission
from app.services import statutory_loader as SL

router = APIRouter(prefix="/payroll/statutory", tags=["payroll-statutory"])

# The only jurisdiction this product handles. Kept as a constant so adding
# another country is a visible change rather than a magic string in five places.
_COUNTRY = "ZA"


def _engine():
    return SL._default_engine()


def _all_figures_zero(doc: dict[str, Any]) -> bool:
    """True when every numeric value across every row is zero.

    tax_bracket rows carry four numbers, the others carry one under "amount".
    Both shapes are walked, and a row with no numeric value at all counts as
    zero, because it would compute nothing either.
    """
    rows = doc.get("rows")
    if not isinstance(rows, list):
        return True

    for row in rows:
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            if key == "row_key" or isinstance(value, bool):
                continue
            # Any non-zero number means this table carries real figures. A
            # document with no numbers at all never reaches False, so it is
            # treated as all-zero, which is also unusable.
            if isinstance(value, (int, float)) and value != 0:
                return False
            if isinstance(value, str):
                try:
                    if float(value) != 0:
                        return False
                except ValueError:
                    continue
    return True


def _diff_out(diff: Any) -> StatutoryDiffOut | None:
    if diff is None:
        return None
    return StatutoryDiffOut(
        action=getattr(diff, "action", "unknown"),
        replaced_version=getattr(diff, "replaced_version", None),
        summary=getattr(diff, "summary", {}) or {},
    )


@router.get("/tables", response_model=list[StatutoryTableOut])
def list_tables(
    on_date: date | None = Query(
        default=None,
        description="Only tables effective on this date. Omit for every loaded table.",
    ),
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> list[StatutoryTableOut]:
    """Loaded statutory tables.

    With on_date, only the table active for each type on that date -- which is
    the question a payroll run asks. Without it, everything loaded, so an
    administrator can see history and spot a gap year.
    """
    engine = _engine()

    with engine.connect() as conn:
        if on_date is not None:
            rows = conn.execute(
                text(
                    "SELECT id, country_code, table_type, version, tax_year, "
                    "       source_document, source_url, source_date, "
                    "       effective_from, effective_to, is_active "
                    "FROM statutory_table "
                    "WHERE country_code = :cc AND is_active = TRUE "
                    "  AND effective_from <= :d AND effective_to >= :d "
                    "ORDER BY table_type"
                ),
                {"cc": _COUNTRY, "d": on_date},
            ).all()
        else:
            rows = conn.execute(
                text(
                    "SELECT id, country_code, table_type, version, tax_year, "
                    "       source_document, source_url, source_date, "
                    "       effective_from, effective_to, is_active "
                    "FROM statutory_table "
                    "WHERE country_code = :cc "
                    "ORDER BY table_type, effective_from DESC"
                ),
                {"cc": _COUNTRY},
            ).all()

        counts = dict(
            conn.execute(
                text(
                    "SELECT statutory_table_id, COUNT(*) "
                    "FROM statutory_table_row GROUP BY statutory_table_id"
                )
            ).all()
        )

    return [
        StatutoryTableOut(
            id=str(r[0]),
            country_code=r[1],
            table_type=r[2],
            version=r[3],
            tax_year=r[4],
            source_document=r[5],
            source_url=r[6],
            source_date=r[7],
            effective_from=r[8],
            effective_to=r[9],
            is_active=r[10],
            row_count=int(counts.get(r[0], 0)),
        )
        for r in rows
    ]


@router.get("/tables/{table_id}", response_model=StatutoryTableDetailOut)
def get_table(
    table_id: str,
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> StatutoryTableDetailOut:
    """One table with every row, so an administrator can read the actual figures."""
    try:
        tid = uuid.UUID(table_id)
    except ValueError:
        raise AppError("invalid_table_id", "table_id is not a UUID", 400) from None

    engine = _engine()
    with engine.connect() as conn:
        head = conn.execute(
            text(
                "SELECT id, country_code, table_type, version, tax_year, "
                "       source_document, source_url, source_date, "
                "       effective_from, effective_to, is_active "
                "FROM statutory_table WHERE id = :id"
            ),
            {"id": tid},
        ).first()
        if head is None:
            raise AppError("statutory_table_not_found", "No such table", 404)

        rows = conn.execute(
            text(
                "SELECT row_key, row_data, sort_order FROM statutory_table_row "
                "WHERE statutory_table_id = :id ORDER BY sort_order"
            ),
            {"id": tid},
        ).all()

    return StatutoryTableDetailOut(
        id=str(head[0]),
        country_code=head[1],
        table_type=head[2],
        version=head[3],
        tax_year=head[4],
        source_document=head[5],
        source_url=head[6],
        source_date=head[7],
        effective_from=head[8],
        effective_to=head[9],
        is_active=head[10],
        row_count=len(rows),
        rows=[
            StatutoryRowOut(
                row_key=r[0], row_data=r[1] or {}, sort_order=r[2] or 0
            )
            for r in rows
        ],
    )


@router.post("/validate", response_model=StatutoryValidateOut)
def validate_document(
    payload: StatutoryValidateIn,
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_FINALISE))] = None,
) -> StatutoryValidateOut:
    """Dry run. Writes nothing.

    Returns the loader's validation errors and the diff against the currently
    active table of the same type, so an administrator sees what would change
    before committing it.

    Paid the same permission as apply: validating is free of consequence, but it
    discloses the structure of the active table and is part of the same workflow.
    """
    result = SL.validate_document(payload.doc)

    diff = None
    table_type = payload.doc.get("table_type")
    if result.ok and table_type:
        try:
            engine = _engine()
            current = SL._fetch_current_active(engine, _COUNTRY, table_type)
            diff = _diff_out(SL.compute_diff(payload.doc, current))
        except Exception:
            # A diff failure must not turn a valid document into an error
            # response; the caller can still apply and see the result.
            diff = None

    return StatutoryValidateOut(
        ok=result.ok, errors=list(result.errors), diff=diff
    )


@router.post("/apply", response_model=StatutoryApplyOut)
def apply_document(
    payload: StatutoryApplyIn,
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_FINALISE))] = None,
) -> StatutoryApplyOut:
    """Load a statutory table version.

    apply_document refuses without a typed_version that matches doc["version"],
    which is the guard against pasting the wrong document over an active tax
    year. That guard is enforced in the loader, not here, so it cannot be
    bypassed by a caller that skips this endpoint.

    Overlapping effective windows are rejected by the loader (ValueError
    containing "overlaps"). The existing table must be end-dated first, which
    preserves it for historical recalculation rather than overwriting it.
    """
    if _all_figures_zero(payload.doc):
        raise AppError(
            "statutory_all_zero",
            "Every figure in this table is zero. A statutory table of zeros "
            "computes no PAYE, UIF or SDL and reconciles against itself, so it "
            "is refused rather than loaded. Enter the figures from the "
            "published table.",
            422,
        )

    try:
        result = SL.apply_document(
            _engine(),
            payload.doc,
            actor_user_id=str(getattr(user, "id", "") or "") or None,
            typed_version=payload.typed_version,
        )
    except ValueError as exc:
        # Validation, overlap and typed-confirmation failures all arrive as
        # ValueError from the loader. 409 for an overlap or version mismatch
        # (a state conflict), 422 for a malformed document.
        msg = str(exc)
        status = 409 if ("overlap" in msg or "typed" in msg.lower()) else 422
        raise AppError("statutory_apply_refused", msg, status) from None

    doc = payload.doc
    return StatutoryApplyOut(
        table_id=str(result["table_id"]),
        version=str(doc["version"]),
        table_type=str(doc["table_type"]),
        effective_from=doc["effective_from"],
        effective_to=doc["effective_to"],
        diff=_diff_out(result.get("diff")) if isinstance(result, dict) else None,
    )


@router.post("/{table_id}/end-date", response_model=StatutoryTableOut)
def end_table(
    table_id: str,
    payload: StatutoryEndDateIn,
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_FINALISE))] = None,
) -> StatutoryTableOut:
    """Shorten a table's effective window.

    The path for retiring a tax year when the next one is announced. The row is
    never deleted and its figures are never edited: it stops applying after
    new_end_date, and historical payroll recalculation still finds it.
    """
    try:
        uuid.UUID(table_id)
    except ValueError:
        raise AppError("invalid_table_id", "table_id is not a UUID", 400) from None

    try:
        SL.end_date(
            _engine(),
            table_id,
            new_end_date=payload.new_end_date.isoformat(),
            actor_user_id=str(getattr(user, "id", "") or "") or None,
        )
    except ValueError as exc:
        raise AppError("statutory_end_date_refused", str(exc), 409) from None

    engine = _engine()
    with engine.connect() as conn:
        head = conn.execute(
            text(
                "SELECT id, country_code, table_type, version, tax_year, "
                "       source_document, source_url, source_date, "
                "       effective_from, effective_to, is_active "
                "FROM statutory_table WHERE id = :id"
            ),
            {"id": uuid.UUID(table_id)},
        ).first()
        if head is None:
            raise AppError("statutory_table_not_found", "No such table", 404)

        n = conn.execute(
            text(
                "SELECT COUNT(*) FROM statutory_table_row "
                "WHERE statutory_table_id = :id"
            ),
            {"id": uuid.UUID(table_id)},
        ).scalar()

    return StatutoryTableOut(
        id=str(head[0]),
        country_code=head[1],
        table_type=head[2],
        version=head[3],
        tax_year=head[4],
        source_document=head[5],
        source_url=head[6],
        source_date=head[7],
        effective_from=head[8],
        effective_to=head[9],
        is_active=head[10],
        row_count=int(n or 0),
    )

# Table types payroll actually reads, in the order a payroll run reaches them.
# retirement_limit is conditional: it is only consulted when a retirement
# deduction is configured, so it is reported but does not make payroll unready.
_COVERAGE_TYPES: tuple[tuple[str, str, bool], ...] = (
    ("tax_bracket", "Tax brackets (PAYE)", True),
    ("tax_rebate", "Tax rebates", True),
    ("tax_threshold", "Tax thresholds", True),
    ("medical_credit", "Medical tax credits", True),
    ("uif", "UIF", True),
    ("sdl", "SDL", True),
    ("retirement_limit", "Retirement contribution limit", False),
)

# How close to expiry counts as "soon". 90 days is roughly one quarter -- long
# enough to act, short enough that the banner is not permanently on.
_EXPIRY_WARN_DAYS = 90


@router.get("/coverage", response_model=StatutoryCoverageOut)
def coverage(
    on_date: date | None = Query(
        default=None,
        description="Pay date to test. Defaults to today.",
    ),
    user: Annotated[Any, Depends(require_permission(Permission.PAYROLL_PREVIEW))] = None,
) -> StatutoryCoverageOut:
    """Which statutory tables cover a pay date, and which are about to lapse.

    A pay run needs every requires=True type to have a window containing the pay
    date. get_active_table selects by window containment, so a table that ends
    yesterday is already invisible to payroll even though its figures are still
    in the database -- which is why effective_to is reported rather than
    is_active.

    Why this exists: the UIF monthly ceiling and the SDL exemption threshold
    change by ministerial notice at irregular intervals, not on 1 March. An
    administrator who is completely current on PAYE can still be running on a
    stale ceiling, and nothing in the product would say so.
    """
    target = on_date or date.today()
    engine = _engine()

    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT id, table_type, version, source_document, source_date, "
                "       effective_from, effective_to "
                "FROM statutory_table "
                "WHERE country_code = :cc AND is_active = TRUE "
                "  AND effective_from <= :d AND effective_to >= :d "
                "ORDER BY table_type, effective_from DESC"
            ),
            {"cc": _COUNTRY, "d": target},
        ).all()

        counts = dict(
            conn.execute(
                text(
                    "SELECT statutory_table_id, COUNT(*) "
                    "FROM statutory_table_row GROUP BY statutory_table_id"
                )
            ).all()
        )

    # One active window per type is the invariant apply_document enforces by
    # rejecting overlaps; if two appear, the first wins and the anomaly is
    # visible in the row counts rather than silently merged.
    active: dict[str, Any] = {}
    for r in rows:
        active.setdefault(r[1], r)

    out: list[StatutoryCoverageRow] = []
    missing: list[str] = []
    expiring: list[str] = []

    for table_type, label, required in _COVERAGE_TYPES:
        r = active.get(table_type)
        if r is None:
            out.append(
                StatutoryCoverageRow(
                    table_type=table_type,
                    label=label,
                    status="missing",
                    requires=required,
                )
            )
            if required:
                missing.append(table_type)
            continue

        days_left = (r[6] - target).days
        status = "expiring_soon" if days_left <= _EXPIRY_WARN_DAYS else "ok"
        if status == "expiring_soon":
            expiring.append(table_type)

        out.append(
            StatutoryCoverageRow(
                table_type=table_type,
                label=label,
                status=status,
                requires=required,
                version=r[2],
                source_document=r[3],
                source_date=r[4],
                effective_from=r[5],
                effective_to=r[6],
                days_remaining=days_left,
                row_count=int(counts.get(r[0], 0)),
            )
        )

    return StatutoryCoverageOut(
        country_code=_COUNTRY,
        on_date=target,
        ready=not missing,
        warn_days=_EXPIRY_WARN_DAYS,
        missing=missing,
        expiring_soon=expiring,
        tables=out,
    )

# END OF FILE
