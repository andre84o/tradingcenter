#!/usr/bin/env python3
"""Operator-approved pinned release switch for one TradingCenter worker.

The reviewed form of the manual procedure in
docs/worker-release-operations.md: one allow-listed worker unit moves from the
release it runs to another staged release. Only that unit's release drop-in
changes. No database migration, API, .env, PAPER/LIVE mode, Risk Guard
setting or exchange permission is modified by this module.

Rollback is the same switch back to the previous SHA (the old release
directory is never deleted); a failed switch restores the previous drop-in
by itself.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path("/opt/tradingcenter")
UNIT_DIR = Path("/etc/systemd/system")
STATE_DIR = Path("/var/lib/tradingcenter-release")
SHA_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
RELEASE_SHA = re.compile(r"[/\\]releases[/\\]([0-9a-f]{40})[/\\]backend")
DROPIN = "90-tradingcenter-release.conf"
# Long-running workers only. The API has deploy/api_release_switch.py; the
# Research Test-Robot units are pinned by deploy/setup-research-orchestrator.sh.
WORKERS = (
    "tradingcenter-market-data",
    "tradingcenter-market-intel",
    "tradingcenter-quant",
    "tradingcenter-intelligence",
    "tradingcenter-colony",
    "tradingcenter-realtime-execution",
    "tradingcenter-learning",
    "tradingcenter-paper-shadow",
    "tradingcenter-research-review",
    "tradingcenter-research",
    "tradingcenter-research-runner",
    "tradingcenter-okx-venue-observer",
    # P10: switchable once started; its first pin comes from
    # deploy/setup-futures-paper-worker.sh (installed, not started).
    "tradingcenter-futures-paper",
)
# The new process must keep one MainPID, active and on the new release, for
# this many consecutive one-second samples.
STABLE_SAMPLES = 10
CHECK_ATTEMPTS = 40


class ReleaseError(RuntimeError):
    """A worker switch failed closed; inspect the unit before retrying."""


def unit_name(worker: str) -> str:
    name = worker.removesuffix(".service")
    if not name.startswith("tradingcenter-"):
        name = "tradingcenter-" + name
    if name not in WORKERS:
        raise ReleaseError(f"Not an allow-listed worker: {worker}")
    return name + ".service"


def target(sha: str, root: Path = ROOT) -> Path:
    if not SHA_PATTERN.fullmatch(sha):
        raise ReleaseError("Expected full lowercase SHA")
    backend = root / "releases" / sha / "backend"
    required = (backend / "app" / "__init__.py", backend / ".venv" / "pyvenv.cfg")
    python = backend / ".venv" / "bin" / "python"
    if not all(p.is_file() for p in required):
        raise ReleaseError(f"Detached release incomplete: {backend}")
    if not (python.is_file() and os.access(python, os.X_OK)):
        raise ReleaseError(f"Detached release python missing/not executable: {backend}")
    return backend


def dropin_path(unit: str, unit_dir: Path = UNIT_DIR) -> Path:
    return unit_dir / (unit + ".d") / DROPIN


def dropin_sha(text: str) -> str:
    """The one release SHA a drop-in pins; anything else fails closed."""
    shas = set(RELEASE_SHA.findall(text))
    if len(shas) != 1:
        raise ReleaseError(f"Drop-in must pin exactly one release, found {sorted(shas) or 'none'}")
    return shas.pop()


def run(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(args, check=check, text=True, capture_output=True)


def atomic_write(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def service_pid(unit: str) -> int:
    return int(run("systemctl", "show", unit, "-p", "MainPID", "--value").stdout.strip())


def running_backend(unit: str) -> Path:
    pid = service_pid(unit)
    if pid <= 0:
        raise ReleaseError(f"{unit} has no running MainPID")
    cwd = Path(f"/proc/{pid}/cwd")
    if not cwd.exists():
        raise ReleaseError(f"{unit} process cwd is unavailable")
    return cwd.resolve(strict=True)


def healthy(unit: str, backend: Path, *, samples: int = STABLE_SAMPLES,
            attempts: int = CHECK_ATTEMPTS) -> None:
    """Active, on `backend`, and the same MainPID for `samples` checks in a row
    (a crash loop changes the PID)."""
    expected = backend.resolve(strict=True)
    last_pid, consecutive = None, 0
    for i in range(attempts):
        try:
            active = run("systemctl", "is-active", "--quiet", unit, check=False).returncode == 0
            pid = service_pid(unit) if active else 0
            if pid > 0 and running_backend(unit) == expected:
                consecutive = consecutive + 1 if pid == last_pid else 1
                last_pid = pid
                if consecutive >= samples:
                    return
            else:
                consecutive, last_pid = 0, None
        except (OSError, ValueError, ReleaseError, subprocess.CalledProcessError):
            consecutive, last_pid = 0, None
        if i < attempts - 1:
            time.sleep(1)
    raise ReleaseError(f"{unit} failed the active/path/stable-PID check for {backend}")


def require_root() -> None:
    if os.geteuid() != 0:
        raise ReleaseError("Root required for --apply")


def plan(*, worker: str, sha: str, root: Path = ROOT, unit_dir: Path = UNIT_DIR) -> dict:
    """Read-only: what activate would change, and why it would refuse."""
    unit = unit_name(worker)
    dropin = dropin_path(unit, unit_dir)
    blockers: list[str] = []
    current = text = None
    try:
        text = dropin.read_text(encoding="utf-8")
        current = dropin_sha(text)
    except (OSError, ReleaseError) as exc:
        blockers.append(f"drop-in: {exc}")
    try:
        target(sha, root)
    except ReleaseError as exc:
        blockers.append(str(exc))
    if current == sha:
        blockers.append("worker already pinned to this release")
    try:
        running = str(running_backend(unit))
    except (OSError, ValueError, ReleaseError, subprocess.CalledProcessError) as exc:
        running = None
        blockers.append(f"running process: {exc}")
    if current and running and running != str(root / "releases" / current / "backend"):
        blockers.append("running MainPID cwd is not the drop-in's release")
    return {
        "status": "PLAN_ONLY", "action": "activate", "unit": unit, "sha": sha,
        "mutates": False, "verdict": "READY" if not blockers else "BLOCKED",
        "blockers": blockers, "dropin": str(dropin), "from_sha": current,
        "running_main_pid_cwd": running,
        "would_write": None if blockers else text.replace(current, sha),
        "rollback": f"activate --worker {unit.removesuffix('.service')} --sha {current} --apply"
        if current else None,
        "never": ["API", "other workers", "migration", ".env change", "PAPER/LIVE", "Risk Guard"],
    }


def switch(*, worker: str, sha: str, root: Path = ROOT, unit_dir: Path = UNIT_DIR,
           state_dir: Path = STATE_DIR) -> None:
    require_root()
    unit = unit_name(worker)
    new_backend = target(sha, root)
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "worker-switch.lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        dropin = dropin_path(unit, unit_dir)
        if not dropin.is_file():
            raise ReleaseError(f"No release drop-in for {unit}: {dropin}")
        original = dropin.read_text(encoding="utf-8")
        previous = dropin_sha(original)
        if previous == sha:
            raise ReleaseError(f"{unit} is already pinned to {sha}")
        old_backend = target(previous, root)
        # The unit must run what its drop-in says before anything changes.
        healthy(unit, old_backend, samples=1, attempts=1)
        backup = dropin.with_name(f"{DROPIN}.bak-{previous}")
        atomic_write(backup, original)
        try:
            atomic_write(dropin, original.replace(previous, sha))
            run("systemctl", "daemon-reload")
            run("systemctl", "restart", unit)
            healthy(unit, new_backend)
        except Exception as failure:
            try:
                atomic_write(dropin, original)
                run("systemctl", "daemon-reload")
                run("systemctl", "restart", unit)
                healthy(unit, old_backend)
            except Exception as recovery_error:
                raise ReleaseError(
                    f"SWITCH_AND_ROLLBACK_FAILED for {unit}; backup {backup}, manual recovery required"
                ) from recovery_error
            raise ReleaseError(f"SWITCH_FAILED_ROLLED_BACK {unit} to {previous}") from failure
        print("WORKER_RELEASE_VERIFIED", unit, sha, f"from={previous}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["plan", "activate"])
    parser.add_argument("--worker", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.action == "plan" or not args.apply:
        print(json.dumps(plan(worker=args.worker, sha=args.sha), indent=2))
        return
    switch(worker=args.worker, sha=args.sha)


if __name__ == "__main__":
    main()
