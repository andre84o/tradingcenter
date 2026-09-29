from __future__ import annotations

import asyncio

from app.services.worker_health import (
    CORE_WORKER_UNITS,
    read_systemd_worker,
)


async def _systemctl(*args: str) -> tuple[int, str, str]:
    process = await asyncio.create_subprocess_exec(
        "systemctl",
        *args,
        "--no-pager",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await process.communicate()
    return (
        process.returncode,
        stdout.decode("utf-8", errors="replace").strip(),
        stderr.decode("utf-8", errors="replace").strip(),
    )


async def _recover(unit: str) -> bool:
    await _systemctl("reset-failed", unit)
    code, _, stderr = await _systemctl("restart", unit)
    if code != 0:
        print(
            "[worker-watchdog] restart_failed "
            f"unit={unit} error={stderr[:300]}",
            flush=True,
        )
        return False

    await asyncio.sleep(1)
    status = await read_systemd_worker(unit)
    recovered = status.get("status") == "healthy"
    print(
        "[worker-watchdog] recovery_result "
        f"unit={unit} status={status.get('status')} "
        f"active_state={status.get('active_state')} "
        f"sub_state={status.get('sub_state')} "
        f"pid={status.get('main_pid')} "
        f"restarts={status.get('restart_count')}",
        flush=True,
    )
    return recovered


async def run_once() -> int:
    failures = 0
    for unit in CORE_WORKER_UNITS:
        health = await read_systemd_worker(unit)
        status = str(health.get("status") or "unknown")

        if status == "healthy":
            print(
                "[worker-watchdog] healthy "
                f"unit={unit} pid={health.get('main_pid')} "
                f"restarts={health.get('restart_count')}",
                flush=True,
            )
            continue

        if status == "recovering":
            print(
                "[worker-watchdog] systemd_recovering "
                f"unit={unit}",
                flush=True,
            )
            continue

        if status in {"failed", "degraded"}:
            print(
                "[worker-watchdog] recovery_attempt "
                f"unit={unit} status={status} "
                f"active_state={health.get('active_state')} "
                f"sub_state={health.get('sub_state')}",
                flush=True,
            )
            if not await _recover(unit):
                failures += 1
            continue

        print(
            "[worker-watchdog] unavailable "
            f"unit={unit} status={status} "
            f"error={health.get('error')}",
            flush=True,
        )
        failures += 1

    return failures


def main() -> None:
    failures = asyncio.run(run_once())
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
