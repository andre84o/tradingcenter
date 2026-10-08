#!/usr/bin/env python3
"""Read-only release cutover/rollback plan. Does not change systemd or start workers."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

SERVICES = (
    "tradingcenter-api",
    "tradingcenter-colony",
    "tradingcenter-realtime-execution",
)
BASE = Path("/opt/tradingcenter")
SHA_RE = re.compile(r"[0-9a-f]{40}\Z")


def build_plan(
    *,
    sha: str,
    release_base: Path = BASE,
    unit_directory: Path = Path("/etc/systemd/system"),
) -> dict:
    if not SHA_RE.fullmatch(sha):
        raise ValueError("Full lowercase 40-character commit SHA is required")

    backend = release_base / "releases" / sha / "backend"
    python = backend / ".venv" / "bin" / "python"
    uvicorn = backend / ".venv" / "bin" / "uvicorn"
    current_backend = release_base / "app" / "backend"
    checks = {
        "release_code": (backend / "app" / "__init__.py").is_file(),
        "release_python": python.is_file(),
        "release_venv": (backend / ".venv" / "pyvenv.cfg").is_file(),
        "release_uvicorn": uvicorn.is_file(),
    }
    units = {}
    for service in SERVICES:
        unit = unit_directory / f"{service}.service"
        if not unit.is_file():
            checks[f"{service}_unit"] = False
            units[service] = {"error": "missing installed unit"}
            continue
        value = unit.read_text()
        original = f"WorkingDirectory={current_backend}"
        checks[f"{service}_unit"] = original in value
        units[service] = {
            "expected_current_working_directory": str(current_backend),
            "current_path_matches": original in value,
            "target_working_directory": str(backend),
            "target_exec_start": (
                f"{uvicorn} app.main:app --host 127.0.0.1 --port 8100"
                if service == "tradingcenter-api"
                else f"{python} -m app.workers.{service.removeprefix('tradingcenter-').replace('-', '_')}"
            ),
        }

    return {
        "status": "PLAN_ONLY" if all(checks.values()) else "BLOCKED",
        "sha": sha,
        "checks": checks,
        "services": units,
        "rollback_working_directory": str(current_backend),
        "service_restart_authorized": False,
        "systemd_change_authorized": False,
        "database_migration_authorized": False,
        "live_trading_authorized": False,
        "requirements": [
            "Confirm full worker coverage, including other background services, before cutover.",
            "Review order execution quiescence and preserve a single writer per worker.",
            "Design and test per-service rollback with health gates and stop failure handling.",
            "Obtain explicit approval before applying any systemd overrides or restarting services.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--base", type=Path, default=BASE)
    parser.add_argument("--units", type=Path, default=Path("/etc/systemd/system"))
    args = parser.parse_args()
    result = build_plan(sha=args.sha, release_base=args.base, unit_directory=args.units)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["status"] == "PLAN_ONLY" else 2)


if __name__ == "__main__":
    main()
