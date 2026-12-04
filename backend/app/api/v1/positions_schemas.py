"""Position schemas. Mirrors the Branch and Department contracts."""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class PositionIn(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    code: str = Field(..., min_length=1, max_length=40)
    department_id: uuid.UUID | None = None


class PositionPatchIn(BaseModel):
    """row_version is required: the PATCH is conditioned on it and a stale value
    returns 409 rather than overwriting another administrator's change."""

    row_version: int
    name: str | None = Field(default=None, min_length=1, max_length=200)
    code: str | None = Field(default=None, min_length=1, max_length=40)
    department_id: uuid.UUID | None = None
    is_active: bool | None = None


class PositionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    code: str
    department_id: uuid.UUID | None = None
    is_active: bool
    row_version: int
    created_at: datetime
    updated_at: datetime


class PositionListOut(BaseModel):
    items: list[PositionOut]
    next_cursor: str | None = None
    total: int | None = None