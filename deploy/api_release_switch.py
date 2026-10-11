#!/usr/bin/env python3
"""Operator-approved, API-only, pinned release switch and rollback.

Only the API systemd drop-in changes. No database migration, trading worker,
PAPER/LIVE mode or exchange permissions are modified by this module.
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
import urllib.error
import urllib.request
from pathlib import Path

SERVICE = "tradingcenter-api.service"
ROOT = Path("/opt/tradingcenter")
UNIT_DIR = Path("/etc/systemd/system")
STATE_DIR = Path("/var/lib/tradingcenter-release")
SHA_PATTERN = re.compile(r"[0-9a-f]{40}\Z")
DROPIN = "90-tradingcenter-release.conf"
HEALTH_ATTEMPTS = 20


class ReleaseError(RuntimeError):
    """A cutover/rollback failed closed; inspect state before retrying."""


def sha_from_file(path: Path) -> str:
    value = path.read_text(encoding="utf-8").strip()
    if not SHA_PATTERN.fullmatch(value):
        raise ReleaseError(f"Invalid or missing release SHA: {path}")
    return value


def target(sha: str, root: Path = ROOT) -> Path:
    if not SHA_PATTERN.fullmatch(sha):
        raise ValueError("Expected full lowercase SHA")
    backend = root / "releases" / sha / "backend"
    required = (backend / "app" / "main.py", backend / ".venv" / "pyvenv.cfg")
    launchers = (backend / ".venv" / "bin" / "python", backend / ".venv" / "bin" / "uvicorn")
    if not all(p.is_file() for p in required):
        raise ReleaseError(f"Detached release incomplete: {backend}")
    if not all(p.is_file() and os.access(p, os.X_OK) for p in launchers):
        raise ReleaseError(f"Detached release launchers missing/not executable: {backend}")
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
        "status": "PLAN_ONLY", "action": action, "sha": sha,
        "service": SERVICE, "mutates": False, "paper_workers_untouched": True,
        "instructions": [
            "Stage complete isolated release including executable venv before approval.",
            "Requires local root and explicit --apply; no automatic worker restart.",
            "Current API must run from the pinned api-verified detached release.",
            "Activation verifies live process path, /health 200 and Advisor 401.",
            "On failure restore previous pinned release; unresolved rollback retains pending state.",
        ],
    }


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


def dropin_path(unit_dir: Path) -> Path:
    return unit_dir / (SERVICE + ".d") / DROPIN


def previous_snapshot(path: Path) -> tuple[str, str | None]:
    """Read pinned pre-cutover API SHA and prior rollback pointer."""
    values = path.read_text(encoding="utf-8").splitlines()
    if len(values) != 2 or not SHA_PATTERN.fullmatch(values[0]):
        raise ReleaseError("Invalid cutover recovery snapshot")
    if values[1] != "NONE" and not SHA_PATTERN.fullmatch(values[1]):
        raise ReleaseError("Invalid original rollback SHA")
    return values[0], None if values[1] == "NONE" else values[1]


def restore_rollback_pointer(state_dir: Path, prior: str | None) -> None:
    pointer = state_dir / "api-rollback-sha"
    if prior is None:
        pointer.unlink(missing_ok=True)
    else:
        atomic_write(pointer, prior + "\n")


def service_pid() -> int:
    result = run("systemctl", "show", SERVICE, "-p", "MainPID", "--value")
    return int(result.stdout.strip())


def running_backend() -> Path:
    pid = service_pid()
    if pid <= 0:
        raise ReleaseError("API has no running MainPID")
    cwd = Path(f"/proc/{pid}/cwd")
    if not cwd.exists():
        raise ReleaseError("API process cwd is unavailable")
    return cwd.resolve(strict=True)


def http_status(path: str) -> int:
    try:
        with urllib.request.urlopen("http://127.0.0.1:8100" + path, timeout=3) as response:
            return response.status
    except urllib.error.HTTPError as err:
        return err.code
    except (OSError, ValueError):
        return 0


def healthy(backend: Path, attempts: int = HEALTH_ATTEMPTS) -> None:
    expected = backend.resolve(strict=True)
    required_samples = 2 if attempts > 1 else 1
    last_pid, consecutive = None, 0
    for i in range(attempts):
        try:
            active = run("systemctl", "is-active", "--quiet", SERVICE, check=False).returncode == 0
            pid = service_pid() if active else 0
            correct_process = pid > 0 and running_backend() == expected
            if correct_process and http_status("/health") == 200 and http_status("/v1/advisor/report") == 401:
                consecutive = consecutive + 1 if pid == last_pid else 1
                last_pid = pid
                if consecutive >= required_samples:
                    return
            else:
                consecutive, last_pid = 0, None
        except (OSError, ValueError, ReleaseError, subprocess.CalledProcessError):
            consecutive, last_pid = 0, None
        if i < attempts - 1:
            time.sleep(1)
    raise ReleaseError(f"API failed health/path/auth check for {backend}")


def require_root() -> None:
    if os.geteuid() != 0:
        raise ReleaseError("Root required for --apply")


def restore(*, previous: str, root: Path, dropin: Path) -> None:
    backend = target(previous, root)
    atomic_write(dropin, override(backend))
    run("systemctl", "daemon-reload")
    run("systemctl", "restart", SERVICE)
    healthy(backend)


def _switch(*, sha: str, root: Path, unit_dir: Path, state_dir: Path) -> None:
    require_root()
    new_backend = target(sha, root)
    state_dir.mkdir(parents=True, exist_ok=True)
    with open(state_dir / "api-cutover.lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = state_dir / "api-cutover-pending"
        previous_state = state_dir / "api-cutover-previous"
        if pending.exists() or previous_state.exists():
            raise ReleaseError("Unresolved cutover: run recover --apply before a new release")
        previous = sha_from_file(state_dir / "api-verified")
        if sha == previous:
            raise ReleaseError("Target is already the verified API release")
        old_backend = target(previous, root)
        dropin = dropin_path(unit_dir)
        if not dropin.is_file() or dropin.read_text(encoding="utf-8") != override(old_backend):
            raise ReleaseError("Existing drop-in does not match pinned verified API")
        healthy(old_backend, attempts=1)
        rollback_pointer = state_dir / "api-rollback-sha"
        prior_rollback = sha_from_file(rollback_pointer) if rollback_pointer.is_file() else None
        atomic_write(previous_state, previous + "\n" + (prior_rollback or "NONE") + "\n")
        atomic_write(pending, sha + "\n")
        try:
            atomic_write(dropin, override(new_backend))
            run("systemctl", "daemon-reload")
            run("systemctl", "restart", SERVICE)
            healthy(new_backend)
        except Exception as original:
            try:
                restore(previous=previous, root=root, dropin=dropin)
            except Exception as recovery_error:
                raise ReleaseError(
                    "CUTOVER_AND_ROLLBACK_FAILED; pending state retained, manual recovery required"
                ) from recovery_error
            restore_rollback_pointer(state_dir, prior_rollback)
            pending.unlink()
            previous_state.unlink()
            raise ReleaseError("CUTOVER_FAILED_ROLLED_BACK to pinned previous release") from original
        atomic_write(state_dir / "api-rollback-sha", previous + "\n")
        atomic_write(state_dir / "api-verified", sha + "\n")
        pending.unlink()
        previous_state.unlink()
        print("API_RELEASE_VERIFIED", sha)


def switch(*, sha: str, root: Path = ROOT, unit_dir: Path = UNIT_DIR,
           state_dir: Path = STATE_DIR) -> None:
    _switch(sha=sha, root=root, unit_dir=unit_dir, state_dir=state_dir)


def rollback(*, root: Path = ROOT, unit_dir: Path = UNIT_DIR,
             state_dir: Path = STATE_DIR) -> None:
    require_root()
    previous = sha_from_file(state_dir / "api-rollback-sha")
    _switch(sha=previous, root=root, unit_dir=unit_dir, state_dir=state_dir)
    print("API_ROLLBACK_VERIFIED", previous)


def recover(*, root: Path = ROOT, unit_dir: Path = UNIT_DIR,
            state_dir: Path = STATE_DIR) -> None:
    """Explicitly recover an interrupted cutover to its pinned starting release."""
    require_root()
    with open(state_dir / "api-cutover.lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pending = state_dir / "api-cutover-pending"
        previous_state = state_dir / "api-cutover-previous"
        if not previous_state.is_file():
            raise ReleaseError("No pinned previous release metadata to recover")
        if pending.exists():
            sha_from_file(pending)
        previous, prior_rollback = previous_snapshot(previous_state)
        restore(previous=previous, root=root, dropin=dropin_path(unit_dir))
        atomic_write(state_dir / "api-verified", previous + "\n")
        restore_rollback_pointer(state_dir, prior_rollback)
        pending.unlink(missing_ok=True)
        previous_state.unlink()
        print("API_RECOVERY_VERIFIED", previous)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["plan", "activate", "rollback", "recover"])
    parser.add_argument("--sha")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if args.action == "activate" and not args.sha:
        parser.error("activate requires --sha")
    if args.action in ("rollback", "recover") and args.sha:
        parser.error("--sha is only valid with activate/plan")
    if args.action == "plan" and args.sha:
        target(args.sha)
    if not args.apply:
        print(json.dumps(commands(args.action, args.sha), indent=2))
        return
    if args.action == "plan":
        parser.error("plan cannot be applied")
    if args.action == "activate":
        switch(sha=args.sha)
    elif args.action == "rollback":
        rollback()
    else:
        recover()


if __name__ == "__main__":
    main()
