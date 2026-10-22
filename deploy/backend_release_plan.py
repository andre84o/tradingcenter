#!/usr/bin/env python3
"""Plan a detached backend release. No writes, migrations or service changes."""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from pathlib import Path

BASE = Path("/opt/tradingcenter")
SERVICES = (
    "tradingcenter-api",
    "tradingcenter-market-data",
    "tradingcenter-quant",
    "tradingcenter-intelligence",
    "tradingcenter-colony",
    "tradingcenter-realtime-execution",
    "tradingcenter-learning",
    "tradingcenter-research",
    "tradingcenter-research-runner",
    "tradingcenter-research-review",
    "tradingcenter-paper-shadow",
    "tradingcenter-market-intel",
    "tradingcenter-okx-venue-observer",
    "tradingcenter-futures-paper",
)

def plan(sha: str, installed: dict[str, str]) -> dict:
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise ValueError("Expected full lowercase SHA")
    return {
        "status": "PLAN_ONLY",
        "sha": sha,
        "release_root": str(BASE / "releases" / sha),
        "current": str(BASE / "app"),
        "python_env": str(BASE / "releases" / sha / "backend" / ".venv"),
        "service_working_directory_compatibility": {
            name: ("SHARED_LIVE_TREE" if str(BASE / "app/backend") in text else "REQUIRES_REVIEW")
            for name, text in sorted(installed.items())
        },
        "service_restart_authorized": False,
        "pip_install_authorized": False,
        "migration_apply_authorized": False,
        "live_trading_authorized": False,
        "limitations": [
            "Requires dependency lock before staging can be enabled.",
            "Requires systemd release-path integration and per-service cutover.",
            "Requires coordinated PAPER execution pause / in-flight safety.",
            "Requires rollback tests and health checks before any activation.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--sha", required=True)
    parser.add_argument("--units", type=Path, default=Path("deploy/systemd"))
    args = parser.parse_args()
    installed = {}
    for name in SERVICES:
        path = args.units / f"{name}.service"
        if not path.is_file():
            raise SystemExit(f"Missing unit: {path}")
        installed[name] = path.read_text()
    print(json.dumps(plan(args.sha, installed), indent=2))


if __name__ == "__main__":
    main()
