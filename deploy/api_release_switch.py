#!/usr/bin/env python3
"""Manually approved API-only release switch with recovery on failed start.

Never switches trading workers or runs migrations. Designed to be invoked as root
locally after independent release and in-flight safety review.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
from pathlib import Path

SERVICE = "tradingcenter-api.service"
ROOT = Path("/opt/tradingcenter")
UNIT_DIR = Path("/etc/systemd/system")
STATE_DIR = Path("/var/lib/tradingcenter-release")
SHA_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
DROPIN = "90-tradingcenter-release.conf"


def target(sha: str, root: Path = ROOT) -> Path:
    if not SHA_PATTERN.fullmatch(sha):
        raise ValueError("Expected full lowercase SHA")
    backend = root / "releases" / sha / "backend"
    if not (backend / "app" / "main.py").is_file():
        raise ValueError("Release application missing")
    if not (backend / ".venv" / "bin" / "uvicorn").is_file():
        raise ValueError("Release uvicorn missing")
    return backend


def override(backend: Path) -> str:
    uvicorn = backend / ".venv" / "bin" / "uvicorn"
    return (
        "[Service]\n"
        f"WorkingDirectory={backend}\n"
        "ExecStart=\n"
        f"ExecStart={uvicorn} app.main:app --host 127.0.0.1 --port 8100\n"
    )


def commands(action: str, sha: str | None = None) -> dict:
    return {
        "status": "PLAN_ONLY",
        "action": action,
        "sha": sha,
        "service": SERVICE,
        "mutates": False,
        "paper_workers_untouched": True,
        "instructions": [
            "Verify code and dependency lock before cutover.",
            "Requires local root and explicit --apply.",
            "Run a separate API health check before considering the release healthy.",
            "Never use on colony or realtime-execution.",
        ],
    }


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check, text=True, capture_output=True)


def atomic_write(path: Path, content: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "x", encoding="utf-8") as out:
        out.write(content)
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def switch(*, sha: str, root: Path = ROOT, unit_dir: Path = UNIT_DIR,
           state_dir: Path = STATE_DIR) -> None:
    backend = target(sha, root)
    dropin_dir = unit_dir / (SERVICE + ".d")
    dropin = dropin_dir / DROPIN
    if os.geteuid() != 0:
        raise RuntimeError("Root required for --apply")
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "api-cutover.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if (state_dir / "api-cutover-pending").exists():
            raise RuntimeError("Unresolved cutover; manual recovery required")
        if dropin.exists():
            raise RuntimeError("Existing release drop-in: use rollback first")
        if run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode != 0:
            raise RuntimeError("API must be active before cutover")
        dropin_dir.mkdir(parents=True, exist_ok=True)
        pending = state_dir / "api-cutover-pending"
        atomic_write(pending, sha + "\n")
        try:
            run("systemctl", "stop", SERVICE)
            if run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode == 0:
                raise RuntimeError("API failed to stop")
            atomic_write(dropin, override(backend))
            run("systemctl", "daemon-reload")
            run("systemctl", "start", SERVICE)
            if run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode != 0:
                raise RuntimeError("API failed to start with target release")
            # Keep pending until an operator validates API health and approves cutover.
            print("API_STARTED_PENDING_HEALTHCHECK")
        except BaseException:
            # Best-effort recovery without changing any trading worker.
            if dropin.exists():
                dropin.unlink()
            run("systemctl", "daemon-reload", check=False)
            run("systemctl", "start", SERVICE, check=False)
            raise


def rollback(*, unit_dir: Path = UNIT_DIR, state_dir: Path = STATE_DIR) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("Root required for rollback")
    dropin = unit_dir / (SERVICE + ".d") / DROPIN
    pending = state_dir / "api-cutover-pending"
    if not dropin.exists():
        raise RuntimeError("No managed API release drop-in to roll back")
    with open(state_dir / "api-cutover.lock", "a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        run("systemctl", "stop", SERVICE)
        if run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode == 0:
            raise RuntimeError("API failed to stop; preserving configuration")
        dropin.unlink()
        run("systemctl", "daemon-reload")
        run("systemctl", "start", SERVICE)
        if run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode != 0:
            raise RuntimeError("Rollback start failed, operator intervention needed")
        pending.unlink(missing_ok=True)
        print("API_ROLLBACK_STARTED")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("action", choices=["plan", "activate", "rollback"])
    p.add_argument("--sha")
    p.add_argument("--apply", action="store_true")
    args = p.parse_args()
    if args.action == "activate" and not args.sha:
        p.error("activate requires --sha")
    if args.action == "plan" and args.sha:
        target(args.sha)
    if not args.apply:
        print(json.dumps(commands(args.action, args.sha), indent=2))
        return
    if args.action == "plan":
        p.error("plan cannot be applied")
    if args.action == "activate":
        switch(sha=args.sha)
    else:
        rollback()


if __name__ == "__main__":
    main()
