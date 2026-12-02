"""Apply pending tenant migrations and align the control record.

Two things must agree before a tenant is reachable:

    the tenant database's alembic_version
    subscriber.tenant_schema_version in the control database

load_tenant_context compares them on every request and returns
503 tenant_schema_behind when they differ. Running alembic by hand moves the
database and leaves the control row behind -- which broke login twice during
development, both times looking like an authentication fault.

This does both, in the order that cannot lie: duplicate check, migrate, verify,
then update the control row. The verify step exists because writing the row
forward for a database that was never migrated would open a gate that should
stay closed -- the same mistake in the opposite direction.

Usage:
    python -m app.scripts.migrate_and_align --slug tenant-demo
    python -m app.scripts.migrate_and_align --slug tenant-demo --confirm
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import text

from app.core.tenant_routing import get_head_revision
from app.db.control.models import Subscriber
from app.db.control.session import control_session
from app.db.tenant.session import get_tenant_engine
from app.services.provisioning import _run_tenant_migrations, _tenant_db_name


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--confirm", action="store_true")
    args = ap.parse_args()

    head = get_head_revision()
    db_name = _tenant_db_name(args.slug)
    print(f"head     : {head}")
    print(f"database : {db_name}")

    engine = get_tenant_engine(db_name)

    with engine.connect() as conn:
        has_table = conn.execute(
            text("select to_regclass('public.biometric_enrolment') is not null")
        ).scalar()
        if has_table:
            dups = conn.execute(
                text(
                    "select employee_id, method, count(*) "
                    "from biometric_enrolment where revoked_at is null "
                    "group by employee_id, method having count(*) > 1"
                )
            ).all()
            if dups:
                print("\nABORT: duplicate live enrolments would break the unique")
                print("index added by ten_0035. Revoke the surplus rows first:")
                for d in dups:
                    print(f"  employee={d[0]} method={d[1]} count={d[2]}")
                return 1
            print("duplicates: none")

    if not args.confirm:
        print("\ndry run -- pass --confirm to migrate")
        return 0

    print("\nmigrating...")
    try:
        _run_tenant_migrations(db_name)
    except Exception as exc:
        print(f"FAILED: {type(exc).__name__}: {exc}")
        return 1

    with engine.connect() as conn:
        actual = conn.execute(text("select version_num from alembic_version")).scalar()
    print(f"database is now at : {actual}")
    if actual != head:
        print("ABORT: database did not reach head; control row left unchanged")
        return 1

    with control_session() as s:
        sub = s.query(Subscriber).filter(Subscriber.slug == args.slug).one_or_none()
        if sub is None:
            print(f"ABORT: no subscriber {args.slug!r}")
            return 1
        before = sub.tenant_schema_version
        if before != head:
            sub.tenant_schema_version = head
            s.commit()
        print(f"control row        : {before} -> {sub.tenant_schema_version}")

    print("\nOK")
    return 0


if __name__ == "__main__":
    sys.exit(main())