from __future__ import annotations

import asyncio
from typing import Any


# P10: installed but not enabled; watched only while the operator has set
# PAPER_FUTURES_WORKER_ENABLED, so the watchdog never starts it on its own.
FUTURES_PAPER_WORKER_UNIT = "tradingcenter-futures-paper.service"

CORE_WORKER_UNITS = (
    "tradingcenter-market-data.service",
    "tradingcenter-quant.service",
    "tradingcenter-intelligence.service",
    "tradingcenter-colony.service",
)


def configured_worker_units(settings: Any) -> tuple[str, ...]:
    units = list(CORE_WORKER_UNITS)
    if bool(getattr(settings, "learning_enabled", False)):
        units.append("tradingcenter-learning.service")
    if bool(getattr(settings, "research_learning_enabled", False)):
        units.append("tradingcenter-research.service")
    if bool(getattr(settings, "paper_shadow_enabled", False)):
        units.append("tradingcenter-paper-shadow.service")
    if bool(getattr(settings, "realtime_execution_enabled", False)):
        units.append("tradingcenter-realtime-execution.service")
    if bool(getattr(settings, "market_intel_snapshot_enabled", False)):
        units.append("tradingcenter-market-intel.service")
    if bool(getattr(settings, "paper_futures_worker_enabled", False)):
        units.append(FUTURES_PAPER_WORKER_UNIT)
    return tuple(units)


def _parse_systemctl_show(output: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key] = value
    return values


def _worker_status(values: dict[str, str]) -> str:
    active = values.get("ActiveState", "")
    sub = values.get("SubState", "")
    pid = int(values.get("MainPID", "0") or 0)

    if active == "active" and sub == "running" and pid > 0:
        return "healthy"
    if active in {"activating", "reloading"}:
        return "recovering"
    if active == "active":
        return "degraded"
    if active in {"failed", "inactive", "deactivating"}:
        return "failed"
    return "unknown"


async def read_systemd_worker(
    unit: str,
) -> dict[str, Any]:
    try:
        process = await asyncio.create_subprocess_exec(
            "systemctl",
            "show",
            unit,
            "--no-pager",
            "--property=Id,ActiveState,SubState,MainPID,NRestarts,"
            "ExecMainStartTimestamp,Result,ExecMainStatus",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
    except (FileNotFoundError, OSError) as exc:
        return {
            "unit": unit,
            "status": "unavailable",
            "error": str(exc)[:300],
        }

    if process.returncode != 0:
        return {
            "unit": unit,
            "status": "unavailable",
            "error": stderr.decode(
                "utf-8",
                errors="replace",
            ).strip()[:300],
        }

    values = _parse_systemctl_show(
        stdout.decode("utf-8", errors="replace")
    )
    try:
        main_pid = int(values.get("MainPID", "0") or 0)
    except ValueError:
        main_pid = 0
    try:
        restart_count = int(
            values.get("NRestarts", "0") or 0
        )
    except ValueError:
        restart_count = 0
    try:
        exit_status = int(
            values.get("ExecMainStatus", "0") or 0
        )
    except ValueError:
        exit_status = 0

    return {
        "unit": values.get("Id") or unit,
        "status": _worker_status(values),
        "active_state": values.get("ActiveState") or "unknown",
        "sub_state": values.get("SubState") or "unknown",
        "main_pid": main_pid,
        "restart_count": restart_count,
        "started_at": (
            values.get("ExecMainStartTimestamp") or None
        ),
        "result": values.get("Result") or None,
        "exit_status": exit_status,
    }


async def get_core_worker_health() -> list[dict[str, Any]]:
    return list(
        await asyncio.gather(
            *(
                read_systemd_worker(unit)
                for unit in CORE_WORKER_UNITS
            )
        )
    )
