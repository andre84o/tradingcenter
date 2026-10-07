"""Read-only VPS verification of Market Intelligence -> Claude Macro.

Usage on the VPS (sudo only to read /proc/<pid>/environ of the services):

    cd /opt/tradingcenter/app/backend
    sudo -u andre PYTHONPATH=. .venv/bin/python scripts/verify_market_intel_macro_chain.py
    sudo PYTHONPATH=. .venv/bin/python scripts/verify_market_intel_macro_chain.py \
        --wait-for-new-run-minutes 20

``--wait-for-new-run-minutes`` waits for the next Intelligence cycle that
completes after the script started and verifies that NEW run. It never
triggers a run itself, never restarts services and never writes.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.component_reachability_audit import (
    build_component_reachability_audit,
)
from app.services.market_intel_chain_verification import (
    CHAIN_UNITS,
    evaluate_service_environment,
    evaluate_snapshot_and_run,
    parse_env_file,
    parse_environ_bytes,
    summarize_checks,
)

ENV_FILE = Path("/etc/tradingcenter/.env")


def _systemctl_show(unit: str) -> dict[str, str]:
    try:
        output = subprocess.run(
            [
                "systemctl",
                "show",
                unit,
                "-p",
                "ActiveState,SubState,MainPID,Result,DropInPaths,"
                "EnvironmentFiles,ExecMainStartTimestamp",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    result: dict[str, str] = {}
    for line in output.splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            result[key] = value
    return result


def _process_started_at(pid: int) -> datetime | None:
    if pid <= 0:
        return None
    try:
        elapsed = subprocess.run(
            ["ps", "-o", "etimes=", "-p", str(pid)],
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        ).stdout.strip()
        return datetime.now(timezone.utc) - timedelta(
            seconds=int(elapsed)
        )
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _process_environ(pid: int) -> dict[str, str] | None:
    if pid <= 0:
        return None
    try:
        return parse_environ_bytes(
            Path(f"/proc/{pid}/environ").read_bytes()
        )
    except OSError:
        return None


def collect_units() -> dict[str, dict[str, Any]]:
    units: dict[str, dict[str, Any]] = {}
    for unit in CHAIN_UNITS:
        show = _systemctl_show(unit)
        pid = int(show.get("MainPID") or 0)
        units[unit] = {
            "active_state": show.get("ActiveState"),
            "sub_state": show.get("SubState"),
            "result": show.get("Result"),
            "main_pid": pid,
            "drop_in_paths": [
                item
                for item in (show.get("DropInPaths") or "").split()
                if item
            ],
            "environment_files": show.get("EnvironmentFiles"),
            "exec_main_start": show.get("ExecMainStartTimestamp"),
            "started_at": _process_started_at(pid),
            "environ": _process_environ(pid),
        }
    return units


async def _fetchone(conn, sql: str, params=()) -> dict[str, Any] | None:
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return await cur.fetchone()


async def _fetchall(conn, sql: str, params=()) -> list[dict[str, Any]]:
    async with conn.cursor() as cur:
        await cur.execute(sql, params)
        return list(await cur.fetchall())


async def collect_database(
    *,
    database_url: str,
    poll_seconds: int,
) -> dict[str, Any]:
    conn = await AsyncConnection.connect(
        database_url,
        row_factory=dict_row,
        autocommit=True,
    )
    try:
        await conn.execute("set default_transaction_read_only = on")
        latest_snapshot = await _fetchone(
            conn,
            """
            select *
              from public.market_intelligence_snapshots
             where available_at <= now()
             order by observed_at desc, created_at desc, id desc
             limit 1
            """,
        )
        window_seconds = max(2 * poll_seconds, 1800)
        cadence = await _fetchone(
            conn,
            """
            select count(*) as n
              from public.market_intelligence_snapshots
             where observed_at >= now() - make_interval(secs => %s)
            """,
            (window_seconds,),
        )
        run = await _fetchone(
            conn,
            """
            select *
              from public.intelligence_runs
             where status = 'completed'
             order by completed_at desc
             limit 1
            """,
        )
        linked_snapshot = None
        if run is not None:
            run["outputs"] = await _fetchall(
                conn,
                """
                select role, provider, model, output, reused_cache,
                       estimated_cost_usd, created_at
                  from public.intelligence_outputs
                 where run_id = %s
                 order by created_at asc
                """,
                (run["id"],),
            )
            linked_snapshot = await _fetchone(
                conn,
                """
                select s.*
                  from public.intelligence_market_intelligence_snapshots l
                  join public.market_intelligence_snapshots s
                    on s.id = l.snapshot_id
                 where l.intelligence_run_id = %s
                """,
                (run["id"],),
            )
        failed_runs = await _fetchall(
            conn,
            """
            select id::text as id, started_at, left(error, 300) as error
              from public.intelligence_runs
             where status = 'failed'
               and started_at >= now() - interval '24 hours'
             order by started_at desc
             limit 20
            """,
        )
        macro_stats = await _fetchone(
            conn,
            """
            select
              count(*) filter (
                where o.model = 'budget-guard-v1'
                   or o.output ? 'provider_budget_reason'
              ) as budget_fallbacks,
              count(*) filter (
                where o.provider not in ('python')
                  and not o.reused_cache
              ) as provider_calls,
              count(*) filter (where o.reused_cache) as cache_reuses,
              count(*) filter (
                where coalesce((o.output->>'agent_disabled')::boolean, false)
              ) as disabled_outputs
              from public.intelligence_outputs o
             where o.role = 'macro'
               and o.created_at >= now() - interval '24 hours'
            """,
        )
        disabled_reasons = await _fetchall(
            conn,
            """
            select o.output->>'disabled_reason' as reason, count(*) as n
              from public.intelligence_outputs o
             where o.role = 'macro'
               and o.created_at >= now() - interval '24 hours'
               and coalesce((o.output->>'agent_disabled')::boolean, false)
             group by 1
             order by 2 desc
            """,
        )
    finally:
        await conn.close()
    return {
        "latest_snapshot": latest_snapshot,
        "snapshots_in_window": int((cadence or {}).get("n") or 0),
        "window_seconds": window_seconds,
        "run": run,
        "linked_snapshot": linked_snapshot,
        "failed_runs": failed_runs,
        "macro_stats": macro_stats or {},
        "macro_disabled_reasons_24h": disabled_reasons,
    }


async def run(wait_minutes: int) -> dict[str, Any]:
    started = datetime.now(timezone.utc)

    env_file = None
    env_file_mtime = None
    if ENV_FILE.is_file():
        try:
            env_file = parse_env_file(ENV_FILE.read_text("utf-8"))
            env_file_mtime = datetime.fromtimestamp(
                ENV_FILE.stat().st_mtime,
                tz=timezone.utc,
            )
        except OSError:
            env_file = None
    # Evaluate with the same nominal configuration systemd gives services,
    # even when the script itself runs under sudo without that environment.
    for key, value in (env_file or {}).items():
        os.environ.setdefault(key, value)
    settings = get_settings()
    dotenv_path = Path(".env")
    dotenv = (
        parse_env_file(dotenv_path.read_text("utf-8"))
        if dotenv_path.is_file()
        else None
    )

    units = collect_units()
    deadline = started + timedelta(minutes=max(0, wait_minutes))
    while True:
        db = await collect_database(
            database_url=settings.database_url,
            poll_seconds=settings.market_intel_snapshot_poll_seconds,
        )
        run_row = db["run"]
        completed = (run_row or {}).get("completed_at")
        if (
            wait_minutes <= 0
            or (completed is not None and completed > started)
            or datetime.now(timezone.utc) >= deadline
        ):
            break
        await asyncio.sleep(30)

    reachability = build_component_reachability_audit(
        settings=settings,
        intelligence_run=db["run"],
    )
    checks = evaluate_service_environment(
        units=units,
        env_file=env_file,
        env_file_mtime=env_file_mtime,
        working_directory_dotenv=dotenv,
    )
    stats = db["macro_stats"]
    checks += evaluate_snapshot_and_run(
        now=datetime.now(timezone.utc),
        max_age_seconds=settings.market_intel_snapshot_max_age_seconds,
        latest_snapshot=db["latest_snapshot"],
        snapshots_in_window=db["snapshots_in_window"],
        window_seconds=db["window_seconds"],
        run=db["run"],
        linked_snapshot=db["linked_snapshot"],
        reachability_audit=reachability,
        required_new_run_after=started if wait_minutes > 0 else None,
        recent_failed_runs=db["failed_runs"],
        macro_budget_fallbacks_24h=int(stats.get("budget_fallbacks") or 0),
        macro_provider_calls_24h=int(stats.get("provider_calls") or 0),
        macro_cache_reuses_24h=int(stats.get("cache_reuses") or 0),
    )
    return {
        "summary": summarize_checks(checks),
        "verified_at": datetime.now(timezone.utc).isoformat(),
        "intelligence_run_id": (
            str(db["run"]["id"]) if db["run"] else None
        ),
        "macro_disabled_reasons_24h": db["macro_disabled_reasons_24h"],
        "macro_outputs_24h": stats,
        "checks": checks,
        "units": {
            unit: {
                key: value
                for key, value in info.items()
                if key != "environ"
            }
            | {"environ_readable": info.get("environ") is not None}
            for unit, info in units.items()
        },
        "working_directory": os.getcwd(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--wait-for-new-run-minutes",
        type=int,
        default=0,
        help="wait for an Intelligence run completed after start (read-only)",
    )
    args = parser.parse_args()
    result = asyncio.run(run(args.wait_for_new_run_minutes))
    print(json.dumps(result, indent=2, sort_keys=True, default=str))


if __name__ == "__main__":
    main()
