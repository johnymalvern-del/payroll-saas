"""Restart the dev backend cleanly. Safe to run repeatedly.

Every failed restart in this project has failed the same way: a new uvicorn
could not bind because the old one still held port 8000, the new process exited,
and the old one -- without the environment the new one was meant to have --
kept answering requests. Preflight then reported a missing provider that the
running process had never been given.

So: kill by the PID netstat reports, wait for the port to actually free, start
with an explicit environment dict rather than inheriting a shell's, and verify by
asking the new server rather than reading its banner.

Deliberately writes no biometric data. An earlier version proved itself by
enrolling a synthetic template, which overwrote the developer's real enrolment
and made every subsequent clock-in score 0.00.

Usage:
    python -m app.scripts.dev_restart
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(__file__))))
PORT = "8000"
BASE = "http://127.0.0.1:8000"
SLUG = "tenant-demo"


def listeners() -> set[str]:
    out = subprocess.run(["netstat", "-ano"], capture_output=True, text=True).stdout
    return {
        line.split()[-1]
        for line in out.splitlines()
        if f":{PORT}" in line and "LISTENING" in line
    }


def main() -> int:
    print("=" * 60)
    print(f"listening on {PORT} : {sorted(listeners()) or 'none'}")

    for pid in listeners():
        subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True)
        print(f"killed              : {pid}")

    for _ in range(20):
        if not listeners():
            break
        time.sleep(0.5)
    else:
        print(f"ABORT: port {PORT} still held")
        return 1
    print(f"port {PORT}         : free")

    env = os.environ.copy()
    env.setdefault("BIOMETRIC_ENROLMENT_ENABLED", "1")
    env.setdefault("BIOMETRIC_PROVIDER", "face")

    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--port", PORT],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
    )
    print(f"started uvicorn     : pid={proc.pid}")
    print(f"  BIOMETRIC_PROVIDER={env['BIOMETRIC_PROVIDER']}")

    status = 0
    for _ in range(40):
        req = urllib.request.Request(
            f"{BASE}/api/v1/auth/login",
            data=json.dumps(
                {"identifier": "admin", "password": "devpass_admin"}
            ).encode(),
            method="POST",
        )
        req.add_header("Content-Type", "application/json")
        req.add_header("X-Tenant-Slug", SLUG)
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                status = r.status
                if status == 200:
                    break
        except urllib.error.HTTPError as exc:
            status = exc.code
        except Exception:
            status = 0
        time.sleep(0.5)

    print(f"login               : {status}")
    print("-" * 60)
    print("READY" if status == 200 else "FAILED")
    return 0 if status == 200 else 1


if __name__ == "__main__":
    sys.exit(main())