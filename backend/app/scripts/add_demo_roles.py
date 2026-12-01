"""Add the demo role users to an existing tenant without touching anything else.

Why this exists rather than re-running demo_seed:

    demo_seed calls _reset_or_keep() before doing any work. With --reset it
    DROPS the tenant database, and without it the script exits when the tenant
    already exists. Either way the loop at demo_seed.py:745 that creates
    employee/manager/hr/auditor never runs on a provisioned tenant. That is why
    only 'admin' exists -- admin comes from provision_tenant, not from that
    loop.

    Re-seeding to get four login accounts would destroy the attendance and
    payroll data in tenant-demo. This script only inserts the users that are
    missing and leaves every other row alone.

What it will not do:

    * touch an existing user (it reports and skips them)
    * run against a slug that does not look like a development tenant
    * create a user whose role is not expected by the app

The employee-role user is linked to a real Employee row when one exists.
demo_seed leaves employee_id NULL, and a user with role='employee' and no
employee link can authenticate but may be refused by endpoints that resolve
the employee through it -- which looks like a failed login from the app's point
of view.

Usage:
    python -m app.scripts.add_demo_roles --slug tenant-demo --check
    python -m app.scripts.add_demo_roles --slug tenant-demo --confirm
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from app.core.security import hash_password
from app.db.tenant.models.people import Employee, User
from app.db.tenant.session import tenant_session
from app.seed.demo_seed import DEV_PASSWORD_PREFIX, ROLES_EXTRA

# Same guard as seed_biometric_dev: a mistake here hands out working logins.
_TEST_MARKERS = ("demo", "test", "dev", "local", "sandbox")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", required=True)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args(argv)

    if not any(m in args.slug.lower() for m in _TEST_MARKERS) and not args.force:
        print(
            f"REFUSED: slug {args.slug!r} does not look like a development "
            f"tenant. Pass --force only if you are certain."
        )
        return 2

    from app.services.provisioning import _tenant_db_name

    db_name = _tenant_db_name(args.slug)
    created: list[str] = []
    skipped: list[str] = []

    with tenant_session(db_name) as db:
        existing_names = set(db.scalars(select(User.username)).all())

        # A real employee to attach the employee-role user to, if there is one.
        any_employee_id = db.scalar(select(Employee.id).limit(1))

        for username, role in ROLES_EXTRA:
            if username in existing_names:
                skipped.append(username)
                continue

            link = any_employee_id if role == "employee" else None

            print(
                f"create  {username:<10} role={role:<14} "
                f"password={DEV_PASSWORD_PREFIX}{role}  employee_id={link}"
            )
            created.append(username)

            if args.check or not args.confirm:
                continue

            db.add(
                User(
                    username=username,
                    password_hash=hash_password(DEV_PASSWORD_PREFIX + role),
                    employee_id=link,
                    role=role,
                    is_active=True,
                    must_change_password=False,
                    failed_attempts=0,
                    row_version=1,
                )
            )

        if args.confirm and not args.check and created:
            db.commit()

        if skipped:
            print(f"\nalready present, left untouched: {', '.join(skipped)}")

    if args.check or not args.confirm:
        print(f"\ndry run -- {len(created)} would be created. Pass --confirm.")
        return 0

    print(f"\ncreated {len(created)} user(s) in {db_name}")
    print("\nlogins:")
    print(f"  admin      / {DEV_PASSWORD_PREFIX}admin")
    for u, r in ROLES_EXTRA:
        print(f"  {u:<10} / {DEV_PASSWORD_PREFIX}{r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())