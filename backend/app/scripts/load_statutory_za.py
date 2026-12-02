"""Load verified ZA statutory tables from a JSON file.

Populating rates must be a reviewed, repeatable operation, never memory.

Refuses on:
  - a placeholder token (REQUIRES_VERIFICATION, TBC, ...) anywhere
  - a non-numeric figure where one is required
  - a rate row that is zero or negative (a 0% UIF rate is not a real rate)
  - every figure zero (a zero table computes nothing and reconciles against
    itself)
  - anything statutory_loader.validate_document rejects, which is stricter:
    bracket contiguity, first bracket at 0, last bracket unbounded, rate in
    [0,1], https source_url, ISO dates, non-overlapping effective window.

Legitimate zeros are permitted: a bracket's lower_bound is 0 for the first
bracket, and its base_tax is 0. An earlier version treated "0" as a placeholder
and would have refused a correct bracket table.

What this cannot catch: a figure that is well-formed but wrong. 26% where the
published table says 27% passes every check here. The screen's validate-and-diff
step against the active version is the control for that, which is why annual
updates belong in the UI and this script is for bootstrapping an environment.

Usage:
    python -m app.scripts.load_statutory_za --file za_rates.json --dry-run
    python -m app.scripts.load_statutory_za --file za_rates.json --confirm
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import date as _date
from pathlib import Path

from app.services import statutory_loader as SL

# String sentinels only. Numeric zeros are dealt with separately, because some
# are legitimate and some are not, and they differ by table.
_PLACEHOLDER_TOKENS = {
    "",
    "REQUIRES_VERIFICATION",
    "TBC",
    "TBD",
    "TODO",
    "FIXME",
    "PLACEHOLDER",
    "XXX",
}

# Row keys that hold a RATE rather than a rand amount. A zero rate is never
# correct, so it is refused individually rather than only in aggregate.
_RATE_KEYS = {
    "employee_rate",
    "employer_rate",
    "rate",
    "percentage_of_taxable_income",
}

# Brackets carry four numbers and lower_bound / base_tax may legitimately be 0.
_BRACKET_KEYS = {"lower_bound", "upper_bound", "rate", "base_tax"}


def _row_problems(table_type: str, i: int, row: dict) -> list[str]:
    out: list[str] = []
    key = row.get("row_key", f"row{i}")

    if table_type == "tax_bracket":
        for field in ("lower_bound", "rate", "base_tax"):
            if field not in row:
                out.append(f"bracket {i}: missing {field}")
                continue
            raw = row[field]
            s = str(raw).strip()
            if s in _PLACEHOLDER_TOKENS:
                out.append(f"bracket {i}: {field} is a placeholder {s!r}")
                continue
            try:
                val = float(s)
            except (TypeError, ValueError):
                out.append(f"bracket {i}: {field} is not numeric: {raw!r}")
                continue
            if field == "rate" and val <= 0:
                out.append(f"bracket {i}: rate must be greater than zero, got {val}")
        if row.get("upper_bound") is not None:
            s = str(row["upper_bound"]).strip()
            if s in _PLACEHOLDER_TOKENS:
                out.append(f"bracket {i}: upper_bound is a placeholder {s!r}")
        return out

    # Non-bracket tables: exactly one figure under "amount", and it must be
    # positive. payroll_tax._value_of and payroll_uif_sdl._value_of read
    # "amount" then "value" and raise otherwise -- they never read "rate".
    raw = row.get("amount", row.get("value"))
    if raw is None:
        out.append(f"{key}: no 'amount' or 'value'")
        return out
    s = str(raw).strip()
    if s in _PLACEHOLDER_TOKENS:
        out.append(f"{key}: placeholder {s!r}")
        return out
    try:
        val = float(s)
    except (TypeError, ValueError):
        out.append(f"{key}: not numeric: {raw!r}")
        return out
    if val <= 0:
        out.append(f"{key}: must be greater than zero, got {val}")

    return out


def _document_problems(doc: dict, allow_smoke: bool = False) -> list[str]:
    out: list[str] = []

    for field in (
        "country_code",
        "table_type",
        "version",
        "tax_year",
        "source_document",
        "source_url",
        "source_date",
        "effective_from",
        "effective_to",
    ):
        v = doc.get(field)
        if not v:
            out.append(f"{field} is empty")
        elif str(v).strip() in _PLACEHOLDER_TOKENS:
            out.append(f"{field} is a placeholder: {v!r}")

    su = str(doc.get("source_url") or "")
    if su and not su.startswith("https://"):
        out.append(f"source_url is not https: {su!r}")
    if "example.invalid" in su:
        if allow_smoke:
            # Permitted only together with the marker and window checks below.
            label = str(doc.get("source_document") or "").upper()
            if "SMOKE TEST" not in label:
                out.append(
                    "--smoke-test requires source_document to contain 'SMOKE TEST'"
                )
            try:
                ef = _date.fromisoformat(str(doc.get("effective_from")))
                et = _date.fromisoformat(str(doc.get("effective_to")))
                if (et - ef).days > 31:
                    out.append(
                        "--smoke-test documents must cover 31 days or less, "
                        f"got {(et - ef).days}"
                    )
            except Exception:
                out.append("--smoke-test: effective dates are not valid ISO dates")
        else:
            out.append("source_url looks like a placeholder host")

    ver = str(doc.get("version") or "")
    if "YYYY" in ver or ver.endswith(".N"):
        out.append(f"version looks like a template: {ver!r}")

    rows = doc.get("rows") or []
    if not rows:
        out.append("rows is empty")
        return out

    tt = str(doc.get("table_type") or "")
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            out.append(f"row {i} is not an object")
            continue
        out.extend(_row_problems(tt, i, row))

    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument(
        "--smoke-test",
        action="store_true",
        help=(
            "Permit placeholder source_url values for a pipeline smoke test. "
            "Each document must still name itself a SMOKE TEST and cover 31 days "
            "or less. Never use for a real tax year."
        ),
    )
    ap.add_argument(
        "--actor",
        default=None,
        help=(
            "user id recorded in statutory_table_load_log. The UI records this "
            "automatically; a CLI load without it leaves the load log unable to "
            "name who loaded the rates."
        ),
    )
    args = ap.parse_args(argv)

    path = Path(args.file)
    if not path.exists():
        print(f"FAILED: {path} does not exist")
        return 1

    docs = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(docs, list):
        print("FAILED: file must contain a JSON list of documents")
        return 1

    print("=" * 74)
    print(f"{len(docs)} document(s) in {path.name}")
    print("=" * 74)

    blocked = False
    for doc in docs:
        tt = doc.get("table_type", "?")
        ver = doc.get("version", "?")
        print(f"\n{tt:<22} version={ver}")

        problems = _document_problems(doc, allow_smoke=args.smoke_test)
        for p in problems:
            print(f"    REFUSED  {p}")
            blocked = True

        if not problems:
            try:
                result = SL.validate_document(doc)
                if not result.ok:
                    for e in result.errors:
                        print(f"    REFUSED  {e}")
                    blocked = True
                else:
                    print(f"    valid    {len(doc.get('rows') or [])} rows")
            except Exception as exc:
                print(f"    REFUSED  validation raised {type(exc).__name__}: {exc}")
                blocked = True

    print()
    if blocked:
        print("=" * 74)
        print("BLOCKED: at least one document is unusable. Nothing was loaded.")
        print("Fill the figures from the published source. Do not edit this script.")
        print("=" * 74)
        return 1

    if args.dry_run or not args.confirm:
        print("=" * 74)
        print("All documents valid. Dry run -- nothing written.")
        print("Re-run with --confirm to load.")
        print("=" * 74)
        return 0

    if not args.actor:
        print("WARNING: no --actor supplied. The load log will not name a user.")
        print("Annual rate updates belong in Payroll -> Statutory rates, which")
        print("records the user and shows a diff against the active version.")

    engine = SL._default_engine()
    loaded = 0
    for doc in docs:
        try:
            res = SL.apply_document(
                engine,
                doc,
                actor_user_id=args.actor,
                typed_version=doc["version"],
            )
            print(f"loaded   {doc['table_type']:<22} id={res['table_id']}")
            loaded += 1
        except Exception as exc:
            print(f"FAILED   {doc['table_type']}: {type(exc).__name__}: {exc}")
            return 1

    print()
    print("=" * 74)
    print(f"Loaded {loaded} of {len(docs)} documents.")
    print("=" * 74)
    return 0


if __name__ == "__main__":
    sys.exit(main())