"""Position endpoint tests (Bundle D).

Mirrors tests/test_branches.py deliberately -- same disposable_tenant fixture,
same api_client, same admin-password-rotation dance. Because
tests/tenancy/conftest.py is a sibling directory, pytest does not inject its
fixtures here, so this module declares its own.

test_branches.py covers list/create/get only. Positions has PATCH (with a
row_version guard) and DELETE (refused while an employee holds the position),
so those are covered here as well.

Every test provisions its own tenant and drops it in a finally block, so no
stale tenant databases are left behind even on failure.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.tenant.models.organisation import Position
from app.db.tenant.models.people import Employee, User
from app.db.tenant.session import get_tenant_engine


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@dataclass
class _DisposableTenant:
    slug: str
    tenant_db_name: str
    subscriber_id: uuid.UUID


@pytest.fixture()
def disposable_tenant() -> Iterator[_DisposableTenant]:
    from app.db.control.models import Subscriber
    from app.db.control.session import control_session
    from app.services.provisioning import (
        _drop_tenant_database,
        _tenant_db_name,
        provision_tenant,
    )

    slug = f"postn-{uuid.uuid4().hex[:10]}"
    result = provision_tenant(
        slug=slug,
        name="Position Endpoint Co",
        admin_username="admin",
        admin_password_hash=hash_password("TestPassword123!"),
    )
    db_name = _tenant_db_name(slug)
    try:
        yield _DisposableTenant(
            slug=result.slug,
            tenant_db_name=result.tenant_db_name,
            subscriber_id=result.subscriber_id,
        )
    finally:
        try:
            _drop_tenant_database(db_name)
        except Exception:
            pass
        with control_session() as session:
            row = (
                session.query(Subscriber)
                .filter(Subscriber.slug == slug)
                .one_or_none()
            )
            if row is not None:
                session.delete(row)


@pytest.fixture()
def api(api_client: TestClient, disposable_tenant: _DisposableTenant):
    """Return (client, tenant) so tests can log in and drop the tenant."""
    return api_client, disposable_tenant


@pytest.fixture()
def db(disposable_tenant: _DisposableTenant) -> Iterator[Session]:
    engine = get_tenant_engine(disposable_tenant.tenant_db_name)
    s = Session(engine)
    try:
        yield s
    finally:
        s.close()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _login(client: TestClient, slug: str, username: str, password: str) -> str:
    r = client.post(
        "/api/v1/auth/login",
        headers={"X-Tenant-Slug": slug},
        json={"identifier": username, "password": password},
    )
    assert r.status_code == 200, r.text
    token = r.json().get("access_token")
    assert token, r.text
    return token


def _auth(token: str, slug: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Tenant-Slug": slug}


def _admin_token(client: TestClient, slug: str) -> str:
    """Log in the provisioned admin and rotate past must_change_password."""
    token = _login(client, slug, "admin", "TestPassword123!")
    r = client.post(
        "/api/v1/auth/change-password",
        headers={**_auth(token, slug), "Content-Type": "application/json"},
        json={
            "current_password": "TestPassword123!",
            "new_password": "PostChange123!",
        },
    )
    assert r.status_code in (200, 204), r.text
    return _login(client, slug, "admin", "PostChange123!")


def _mk_user(
    session: Session,
    *,
    username: str,
    role: str,
    password: str,
    employee_id: uuid.UUID | None = None,
) -> User:
    u = User(
        username=username,
        password_hash=hash_password(password),
        role=role,
        is_active=True,
        must_change_password=False,
        employee_id=employee_id,
    )
    session.add(u)
    session.commit()
    return u


def _mk_position(
    session: Session,
    *,
    name: str,
    code: str,
    is_active: bool = True,
) -> Position:
    p = Position(name=name, code=code, is_active=is_active, row_version=1)
    session.add(p)
    session.commit()
    return p


def _mk_employee(session: Session, *, code: str, position_id: uuid.UUID) -> Employee:
    """Minimal employee. Only the columns without server defaults are supplied."""
    e = Employee(
        employee_code=code,
        first_name="Test",
        last_name="Holder",
        hire_date=date(2026, 1, 1),
        status="active",
        position_id=position_id,
    )
    session.add(e)
    session.commit()
    return e


def _create(client: TestClient, token: str, slug: str, **body) -> dict:
    r = client.post("/api/v1/positions", headers=_auth(token, slug), json=body)
    assert r.status_code == 201, r.text
    return r.json()


# ---------------------------------------------------------------------------
# List and permission tests
# ---------------------------------------------------------------------------


def test_list_positions_requires_auth(api):
    client, tenant = api
    r = client.get("/api/v1/positions", headers={"X-Tenant-Slug": tenant.slug})
    assert r.status_code == 401, r.text


def test_list_positions_payroll_admin_succeeds(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.get("/api/v1/positions", headers=_auth(token, tenant.slug))
    assert r.status_code == 200, r.text
    body = r.json()
    assert "items" in body and "next_cursor" in body
    assert body["total"] == 0


def test_list_positions_auditor_succeeds(api, db):
    client, tenant = api
    _mk_user(db, username="aud1", role="auditor", password="Auditor123!")
    token = _login(client, tenant.slug, "aud1", "Auditor123!")
    r = client.get("/api/v1/positions", headers=_auth(token, tenant.slug))
    assert r.status_code == 200, r.text


def test_create_position_auditor_forbidden(api, db):
    client, tenant = api
    _mk_user(db, username="aud2", role="auditor", password="Auditor123!")
    token = _login(client, tenant.slug, "aud2", "Auditor123!")
    r = client.post(
        "/api/v1/positions",
        headers=_auth(token, tenant.slug),
        json={"name": "X", "code": "X1"},
    )
    assert r.status_code == 403, r.text


def test_list_positions_active_only_filter(api, db):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    _mk_position(db, name="Live", code="LIVE1")
    _mk_position(db, name="Gone", code="GONE1", is_active=False)

    r = client.get("/api/v1/positions", headers=_auth(token, tenant.slug))
    assert r.status_code == 200, r.text
    assert len(r.json()["items"]) == 2

    r = client.get(
        "/api/v1/positions?active_only=true", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 200, r.text
    codes = [i["code"] for i in r.json()["items"]]
    assert codes == ["LIVE1"], codes


# ---------------------------------------------------------------------------
# Create
# ---------------------------------------------------------------------------


def test_create_position_ok(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    body = _create(
        client, token, tenant.slug, name="Operations Manager", code="OPSMGR"
    )
    assert body["name"] == "Operations Manager"
    assert body["code"] == "OPSMGR"
    assert body["is_active"] is True
    assert body["row_version"] == 1
    assert body["department_id"] is None


def test_create_position_duplicate_code_rejected(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.post(
        "/api/v1/positions",
        headers=_auth(token, tenant.slug),
        json={"name": "B", "code": "OPSMGR"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "duplicate_code"


def test_create_position_duplicate_code_case_insensitive(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.post(
        "/api/v1/positions",
        headers=_auth(token, tenant.slug),
        json={"name": "B", "code": "opsmgr"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "duplicate_code"


def test_create_position_trims_code(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    body = _create(client, token, tenant.slug, name="A", code="  OPSMGR  ")
    assert body["code"] == "OPSMGR"


def test_create_position_trims_name(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    body = _create(client, token, tenant.slug, name="  Ops Manager  ", code="OPSMGR")
    assert body["name"] == "Ops Manager"


def test_create_position_unknown_department_rejected(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.post(
        "/api/v1/positions",
        headers=_auth(token, tenant.slug),
        json={
            "name": "Ghost",
            "code": "GHOST1",
            "department_id": str(uuid.uuid4()),
        },
    )
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "department_not_found"


# ---------------------------------------------------------------------------
# Get
# ---------------------------------------------------------------------------


def test_get_position_ok(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.get(
        f"/api/v1/positions/{created['id']}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 200, r.text
    assert r.json()["id"] == created["id"]


def test_get_position_unknown_returns_404(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.get(
        f"/api/v1/positions/{uuid.uuid4()}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "record_not_found"


# ---------------------------------------------------------------------------
# Patch -- row_version is the concurrency guard
# ---------------------------------------------------------------------------


def test_patch_position_increments_row_version(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.patch(
        f"/api/v1/positions/{created['id']}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "name": "Operations Manager (Senior)"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row_version"] == 2
    assert body["name"] == "Operations Manager (Senior)"
    assert body["code"] == "OPSMGR"


def test_patch_position_stale_row_version_rejected(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    client.patch(
        f"/api/v1/positions/{created['id']}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "name": "First write"},
    )
    r = client.patch(
        f"/api/v1/positions/{created['id']}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "name": "Stale write"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "record_changed"


def test_patch_position_can_deactivate(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.patch(
        f"/api/v1/positions/{created['id']}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "is_active": False},
    )
    assert r.status_code == 200, r.text
    assert r.json()["is_active"] is False
    assert r.json()["row_version"] == 2


def test_patch_position_duplicate_code_rejected(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    _create(client, token, tenant.slug, name="A", code="OPSMGR")
    other = _create(client, token, tenant.slug, name="B", code="DEV01")
    r = client.patch(
        f"/api/v1/positions/{other['id']}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "code": "opsmgr"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "duplicate_code"


def test_patch_position_unknown_returns_404(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.patch(
        f"/api/v1/positions/{uuid.uuid4()}",
        headers=_auth(token, tenant.slug),
        json={"row_version": 1, "name": "Nope"},
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "record_not_found"


# ---------------------------------------------------------------------------
# Delete -- refused while an employee holds the position
# ---------------------------------------------------------------------------


def test_delete_position_ok(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    r = client.delete(
        f"/api/v1/positions/{created['id']}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 204, r.text
    r = client.get("/api/v1/positions", headers=_auth(token, tenant.slug))
    assert r.json()["total"] == 0


def test_delete_position_unknown_returns_404(api):
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    r = client.delete(
        f"/api/v1/positions/{uuid.uuid4()}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "record_not_found"


def test_delete_position_in_use_rejected(api, db):
    """The FK is ON DELETE SET NULL, so without this guard the delete would
    silently orphan the employee instead of returning an error."""
    client, tenant = api
    token = _admin_token(client, tenant.slug)
    created = _create(client, token, tenant.slug, name="A", code="OPSMGR")
    _mk_employee(db, code="E001", position_id=uuid.UUID(created["id"]))

    r = client.delete(
        f"/api/v1/positions/{created['id']}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "position_in_use"

    # Still there.
    r = client.get(
        f"/api/v1/positions/{created['id']}", headers=_auth(token, tenant.slug)
    )
    assert r.status_code == 200, r.text