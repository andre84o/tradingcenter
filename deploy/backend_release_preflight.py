#!/usr/bin/env python3
"""Read-only TradingCenter backend release gate. No deployment authority."""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND_PREFIX = "backend/"


def classify(paths: list[str]) -> dict:
    changed = sorted(set(paths))
    blockers = []
    for path in changed:
        if path.startswith("backend/postgres/migrations/") or path == "deploy/apply-postgres-migrations.sh":
            blockers.append({"path": path, "reason": "database_migration"})
        elif path in ("backend/pyproject.toml", "backend/uv.lock", "backend/requirements.txt") or (
            path.startswith("backend/requirements") and path.endswith(".txt")
        ):
            blockers.append({"path": path, "reason": "dependency_change"})
        elif path.startswith("deploy/systemd/") or path.startswith("deploy/setup-") or path == "deploy/bootstrap-vps.sh":
            blockers.append({"path": path, "reason": "service_configuration"})
        elif path.startswith(".github/workflows/") or path.startswith("deploy/"):
            blockers.append({"path": path, "reason": "deployment_control_plane"})
    backend = [p for p in changed if p.startswith(BACKEND_PREFIX)]
    # Conservative: any backend code can be imported by any worker; service-specific
    # restart inference from path alone is unsafe.
    return {
        "status": "BLOCKED" if blockers else ("REVIEW_REQUIRED" if backend else "NO_BACKEND_CHANGE"),
        "changed_files": changed,
        "backend_files": backend,
        "blockers": blockers,
        "migration_apply_authorized": False,
        "auto_service_restart_authorized": False,
        "dependency_install_authorized": False,
    }


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="HEAD")
    ap.add_argument("--target", default="origin/main")
    args = ap.parse_args()
    if git("status", "--porcelain", "--untracked-files=no"):
        raise SystemExit("Tracked working tree is not clean")
    if git("branch", "--show-current") != "main":
        raise SystemExit("This audit expects a main checkout")
    base = git("rev-parse", "--verify", args.base)
    target = git("rev-parse", "--verify", args.target)
    if subprocess.run(["git", "-C", str(ROOT), "merge-base", "--is-ancestor", base, target]).returncode != 0:
        raise SystemExit("Target is not fast-forward from base")
    changed = git("diff", "--name-only", base, target).splitlines()
    report = classify(changed)
    report["base_sha"] = base
    report["target_sha"] = target
    print(json.dumps(report, indent=2))
    return 0 if report["status"] == "NO_BACKEND_CHANGE" else 2


if __name__ == "__main__":
    raise SystemExit(main())
