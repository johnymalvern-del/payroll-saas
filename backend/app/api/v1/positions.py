"""Position endpoints.

Mirrors branches.py: cursor pagination, ORG_VIEW to read, ORG_MANAGE to write,
row_version on PATCH, and a 409 duplicate_code rather than a raw IntegrityError.

The case-insensitive uniqueness is enforced by the database index
uq_position_code_lower; this module checks first so the caller gets a clean 409
instead of a 500.

DELETE returns an explicit Response. Annotating it -> None with status_code=204
makes FastAPI treat None as a response model and assert at import time, which
takes the whole application down rather than just this route.
"""
from __future__ import annotations

import base64
import json
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import func, select

from app.api.deps import TenantDbDep
from app.api.v1.positions_schemas import (
    PositionIn,
    PositionListOut,
    PositionOut,
    PositionPatchIn,
)
from app.core.errors import AppError
from app.core.permissions import Permission, require_permission
from app.db.tenant.models.organisation import Department, Position

router = APIRouter(prefix="/positions", tags=["positions"])

_DEFAULT_LIMIT = 100
_MAX_LIMIT = 500


def _encode_cursor(uid: uuid.UUID) -> str:
    raw = json.dumps({"i": str(uid)}, separators=(",", ":")).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _decode_cursor(cursor: str) -> uuid.UUID:
    padded = cursor + "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        return uuid.UUID(json.loads(raw)["i"])
    except Exception:
        raise AppError(
            "invalid_cursor", "The pagination cursor is malformed", 400
        ) from None


def _assert_department_exists(db, department_id: uuid.UUID | None) -> None:
    if department_id is None:
        return
    if db.scalar(select(Department.id).where(Department.id == department_id)) is None:
        raise AppError(
            "department_not_found",
            "The selected department does not exist",
            422,
            {"department_id": str(department_id)},
        )


def _assert_code_free(
    db, code: str, *, exclude_id: uuid.UUID | None = None
) -> None:
    """Case-insensitive and trimmed, matching uq_position_code_lower."""
    stmt = select(Position.id).where(
        func.lower(func.btrim(Position.code)) == code.strip().lower()
    )
    if exclude_id is not None:
        stmt = stmt.where(Position.id != exclude_id)
    if db.scalar(stmt.limit(1)) is not None:
        raise AppError(
            "duplicate_code",
            f"A position with code {code.strip()!r} already exists",
            409,
            {"code": code.strip()},
        )


@router.get("", response_model=PositionListOut)
def list_positions(
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.ORG_VIEW))],
    q: str | None = Query(None),
    active_only: bool = Query(False),
    limit: int = Query(_DEFAULT_LIMIT, ge=1, le=_MAX_LIMIT),
    cursor: str | None = Query(None),
) -> PositionListOut:
    stmt = select(Position)
    if active_only:
        stmt = stmt.where(Position.is_active.is_(True))
    if q:
        needle = f"%{q.strip().lower()}%"
        stmt = stmt.where(
            func.lower(Position.name).like(needle)
            | func.lower(Position.code).like(needle)
        )
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    if cursor is not None:
        stmt = stmt.where(Position.id > _decode_cursor(cursor))
    stmt = stmt.order_by(Position.id.asc()).limit(limit + 1)
    rows = list(db.scalars(stmt).all())
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        next_cursor = _encode_cursor(rows[-1].id)
    return PositionListOut(
        items=[PositionOut.model_validate(r) for r in rows],
        next_cursor=next_cursor,
        total=total,
    )


@router.post("", response_model=PositionOut, status_code=201)
def create_position(
    body: PositionIn,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.ORG_MANAGE))],
) -> PositionOut:
    _assert_department_exists(db, body.department_id)
    _assert_code_free(db, body.code)
    row = Position(
        id=uuid.uuid4(),
        name=body.name.strip(),
        code=body.code.strip(),
        department_id=body.department_id,
        is_active=True,
        row_version=1,
    )
    db.add(row)
    db.commit()
    return PositionOut.model_validate(row)


@router.get("/{position_id}", response_model=PositionOut)
def get_position(
    position_id: uuid.UUID,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.ORG_VIEW))],
) -> PositionOut:
    row = db.get(Position, position_id)
    if row is None:
        raise AppError("record_not_found", "Position not found", 404)
    return PositionOut.model_validate(row)


@router.patch("/{position_id}", response_model=PositionOut)
def patch_position(
    position_id: uuid.UUID,
    body: PositionPatchIn,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.ORG_MANAGE))],
) -> PositionOut:
    row = db.get(Position, position_id)
    if row is None:
        raise AppError("record_not_found", "Position not found", 404)
    if row.row_version != body.row_version:
        raise AppError(
            "record_changed",
            "This position was changed by someone else; reload and try again",
            409,
            {"expected": row.row_version, "received": body.row_version},
        )
    if body.department_id is not None:
        _assert_department_exists(db, body.department_id)
    if body.code is not None:
        _assert_code_free(db, body.code, exclude_id=row.id)
        row.code = body.code.strip()
    if body.name is not None:
        row.name = body.name.strip()
    if "department_id" in body.model_fields_set:
        row.department_id = body.department_id
    if body.is_active is not None:
        row.is_active = body.is_active
    row.row_version += 1
    db.commit()
    db.refresh(row)
    return PositionOut.model_validate(row)


@router.delete("/{position_id}", status_code=204, response_class=Response)
def delete_position(
    position_id: uuid.UUID,
    db: TenantDbDep,
    user: Annotated[Any, Depends(require_permission(Permission.ORG_MANAGE))],
) -> Response:
    """Refuses if an employee holds the position.

    Deactivating is the intended path; deleting a role that held history would
    orphan the employees. employee.position_id is ON DELETE SET NULL, so the
    database would silently clear it -- this check exists so that does not happen
    without someone being told.
    """
    from app.db.tenant.models.people import Employee

    row = db.get(Position, position_id)
    if row is None:
        raise AppError("record_not_found", "Position not found", 404)
    holders = db.scalar(
        select(func.count())
        .select_from(Employee)
        .where(Employee.position_id == position_id)
    )
    if holders:
        raise AppError(
            "position_in_use",
            f"{holders} employee(s) hold this position; deactivate it instead",
            409,
            {"employee_count": holders},
        )
    db.delete(row)
    db.commit()
    return Response(status_code=204)