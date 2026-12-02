"""Set attendance_earning_map to the codes payroll_seed prescribes.

payroll_seed.py:9-14 names the earning types this map may reference:

    hourly_normal, hourly_saturday, hourly_sunday, hourly_public_holiday
    overtime_t1, overtime_t2, overtime_t3
    shift_allowance
    leave_paid

"These are the earning-type codes that `attendance_earning_map` may reference."

So the values are not a choice -- they are the seeded vocabulary. Only the
mapping of day type to code is a decision, and it is the obvious one: the names
are literal.

Why all sixteen keys and not the four that have occurred:

determine_day_type (attendance_engine.py:250-258) returns exactly four values --
public_holiday, sunday, saturday, weekday. The map must cover the day types that
CAN occur, not only those that have. Mapping only observed keys means the first
Saturday shift in December fails a payroll run with
attendance_earning_map_incomplete. Extra keys are inert:
_validate_attendance_map checks the three-part shape, the kind, and a non-empty
value, and nothing else.

What this does NOT fix: only weekday shift_rate_rules exist. A Saturday shift
produces no segments at all, because rules_by_key.get(("saturday", "normal"), [])
is empty and attendance_engine.py:404 sets a setup_error flag. The map is ready
for those days; the rate rules are not. That is a separate, deliberate change.

Usage:
    python -m app.scripts.set_attendance_earning_map --dry-run
    python -m app.scripts.set_attendance_earning_map --confirm
"""
from __future__ import annotations

import argparse
import sys

from sqlalchemy import select

from app.api.v1.payroll_settings import _validate_attendance_map
from app.db.tenant.models.payroll_settings import PayrollSettings
from app.db.tenant.session import get_tenant_engine
from app.services.provisioning import _tenant_db_name
from sqlalchemy.orm import Session

DAY_TYPES = ("weekday", "saturday", "sunday", "public_holiday")

NORMAL_CODE = {
    "weekday": "hourly_normal",
    "saturday": "hourly_saturday",
    "sunday": "hourly_sunday",
    "public_holiday": "hourly_public_holiday",
}

OVERTIME_TIER_CODE = {1: "overtime_t1", 2: "overtime_t2", 3: "overtime_t3"}


def build_map() -> dict[str, str]:
    m: dict[str, str] = {}
    for dt in DAY_TYPES:
        m[f"normal|{dt}|any"] = NORMAL_CODE[dt]
        for tier in (1, 2, 3):
            m[f"overtime|{dt}|{tier}"] = OVERTIME_TIER_CODE[tier]
    return m


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--slug", default="tenant-demo")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    args = ap.parse_args(argv)

    proposed = build_map()
    print("=" * 74)
    print(f"{len(proposed)} keys")
    print("=" * 74)
    for k in sorted(proposed):
        print(f"  {k:<34} -> {proposed[k]}")

    # Validate with the same function the PATCH endpoint uses, so a key that
    # would be rejected over HTTP is rejected here first.
    try:
        _validate_attendance_map(proposed)
    except Exception as exc:
        print(f"\nFAILED: map rejected by the settings validator: {exc}")
        return 1
    print("\nvalidated against payroll_settings._validate_attendance_map")

    engine = get_tenant_engine(_tenant_db_name(args.slug))
    with Session(engine) as db:
        settings = db.scalar(select(PayrollSettings).limit(1))
        if settings is None:
            print("\nFAILED: no payroll_settings row; call PATCH /payroll/settings first")
            return 1

        current = settings.attendance_earning_map or {}
        print(f"\ncurrent map: {len(current)} keys")
        for k in sorted(current):
            print(f"  {k:<34} -> {current[k]}")

        if current == proposed:
            print("\nalready identical; nothing to do")
            return 0

        added = sorted(set(proposed) - set(current))
        removed = sorted(set(current) - set(proposed))
        changed = sorted(k for k in set(proposed) & set(current) if proposed[k] != current[k])
        print(f"\nadded {len(added)}, removed {len(removed)}, changed {len(changed)}")
        for k in added:
            print(f"  + {k} -> {proposed[k]}")
        for k in removed:
            print(f"  - {k} (was {current[k]})")
        for k in changed:
            print(f"  ~ {k}: {current[k]} -> {proposed[k]}")

        if args.dry_run or not args.confirm:
            print("\ndry run -- nothing written. Re-run with --confirm.")
            return 0

        settings.attendance_earning_map = proposed
        db.commit()
        print("\nwritten.")

    return 0


if __name__ == "__main__":
    sys.exit(main())