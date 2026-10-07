"""Read-only verification of the Market Intelligence -> Macro chain.

The chain is:

    tradingcenter-market-intel.service (effective systemd environment)
        -> immutable market_intelligence_snapshots row
        -> Intelligence run FK-linked to that snapshot
        -> Claude Macro output (or an explicit disabled fallback)
        -> component reachability (Macro available / unavailable)

Every check here is diagnostic. Nothing in this module mutates settings,
services, snapshots, Intelligence runs, genomes or PAPER/LIVE state.
"""

from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from typing import Any

from app.services.agent_strategy import (
    macro_unavailable_reason,
    news_unavailable_reason,
)
from app.services.market_intelligence_snapshot import (
    snapshot_content_fingerprint,
)

VERIFICATION_VERSION = "market-intel-macro-chain-verification-v1"

PASS = "PASS"
FAIL = "FAIL"
WARN = "WARN"
UNKNOWN = "UNKNOWN"

MARKET_INTEL_UNIT = "tradingcenter-market-intel.service"
INTELLIGENCE_UNIT = "tradingcenter-intelligence.service"
COLONY_UNIT = "tradingcenter-colony.service"
CHAIN_UNITS = (MARKET_INTEL_UNIT, INTELLIGENCE_UNIT, COLONY_UNIT)

# Keys whose effective value must agree across the services in the chain.
# Secret-bearing keys are compared by fingerprint only and never printed.
CONSISTENCY_KEYS = (
    "MARKET_INTEL_SNAPSHOT_ENABLED",
    "MARKET_INTEL_SNAPSHOT_POLL_SECONDS",
    "MARKET_INTEL_SNAPSHOT_MAX_AGE_SECONDS",
    "MARKET_EVENT_FEEDS_ENABLED",
    "FRED_MACRO_ENABLED",
    "CLAUDE_MACRO_ENABLED",
    "PYTHON_CHIEF_TRADER_ENABLED",
    "DATABASE_BACKEND",
)
SECRET_CONSISTENCY_KEYS = ("DATABASE_URL",)

_TRUE = {"1", "true", "yes", "on"}


def secret_fingerprint(value: str | None) -> str | None:
    if value is None:
        return None
    return sha256(value.encode("utf-8")).hexdigest()[:12]


def parse_env_file(text: str) -> dict[str, str]:
    """Parse a systemd EnvironmentFile-style KEY=VALUE file."""
    result: dict[str, str] = {}
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        result[key.upper()] = value
    return result


def parse_environ_bytes(raw: bytes) -> dict[str, str]:
    """Parse /proc/<pid>/environ (NUL separated)."""
    result: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if not item or b"=" not in item:
            continue
        key, value = item.split(b"=", 1)
        result[key.decode("utf-8", "replace").upper()] = value.decode(
            "utf-8", "replace"
        )
    return result


def _check(
    name: str,
    status: str,
    detail: str,
    **evidence: Any,
) -> dict[str, Any]:
    return {
        "check": name,
        "status": status,
        "detail": detail,
        "evidence": evidence,
    }


def _bool_env(value: str | None) -> bool | None:
    if value is None:
        return None
    return value.strip().lower() in _TRUE


def _outputs_by_role(run: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    if not isinstance(run, dict):
        return {}
    return {
        str(item.get("role") or ""): item
        for item in run.get("outputs") or []
        if isinstance(item, dict)
    }


def _as_datetime(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return None


def evaluate_service_environment(
    *,
    units: dict[str, dict[str, Any]],
    env_file: dict[str, str] | None,
    env_file_mtime: datetime | None,
    working_directory_dotenv: dict[str, str] | None,
) -> list[dict[str, Any]]:
    """Evaluate systemd unit state and effective runtime environment.

    ``units`` maps unit name to::

        {
          "active_state", "sub_state", "main_pid",
          "drop_in_paths": [...], "environment_files": "...",
          "started_at": datetime | None,
          "environ": dict | None,     # /proc/<pid>/environ when readable
        }
    """
    checks: list[dict[str, Any]] = []
    market_intel = units.get(MARKET_INTEL_UNIT) or {}

    active = (
        market_intel.get("active_state") == "active"
        and market_intel.get("sub_state") == "running"
        and int(market_intel.get("main_pid") or 0) > 0
    )
    checks.append(
        _check(
            "market_intel_unit_running",
            PASS if active else FAIL,
            (
                "market-intel unit is active/running"
                if active
                else "market-intel unit is not active/running"
            ),
            active_state=market_intel.get("active_state"),
            sub_state=market_intel.get("sub_state"),
            main_pid=market_intel.get("main_pid"),
            result=market_intel.get("result"),
        )
    )

    environs: dict[str, dict[str, str]] = {
        unit: info["environ"]
        for unit, info in units.items()
        if isinstance(info.get("environ"), dict)
    }
    unreadable = sorted(
        unit for unit in units if unit not in environs
    )

    mi_env = environs.get(MARKET_INTEL_UNIT)
    if mi_env is None:
        checks.append(
            _check(
                "market_intel_effective_flag",
                UNKNOWN,
                "market-intel process environment unreadable; rerun with "
                "sudo to read /proc/<pid>/environ",
            )
        )
    else:
        flag = _bool_env(mi_env.get("MARKET_INTEL_SNAPSHOT_ENABLED"))
        checks.append(
            _check(
                "market_intel_effective_flag",
                PASS if flag else FAIL,
                (
                    "running market-intel process has "
                    "MARKET_INTEL_SNAPSHOT_ENABLED=true"
                    if flag
                    else "running market-intel process does not have "
                    "MARKET_INTEL_SNAPSHOT_ENABLED=true in its effective "
                    "environment (worker idles without persisting snapshots)"
                ),
                process_value=mi_env.get("MARKET_INTEL_SNAPSHOT_ENABLED"),
                env_file_value=(env_file or {}).get(
                    "MARKET_INTEL_SNAPSHOT_ENABLED"
                ),
            )
        )

    mismatches: list[dict[str, Any]] = []
    if env_file is not None:
        for unit, environ in environs.items():
            for key in CONSISTENCY_KEYS:
                if environ.get(key) != env_file.get(key):
                    mismatches.append(
                        {
                            "unit": unit,
                            "key": key,
                            "process_value": environ.get(key),
                            "env_file_value": env_file.get(key),
                        }
                    )
            for key in SECRET_CONSISTENCY_KEYS:
                if environ.get(key) != env_file.get(key):
                    mismatches.append(
                        {
                            "unit": unit,
                            "key": key,
                            "process_fingerprint": secret_fingerprint(
                                environ.get(key)
                            ),
                            "env_file_fingerprint": secret_fingerprint(
                                env_file.get(key)
                            ),
                        }
                    )
    checks.append(
        _check(
            "effective_environment_matches_env_file",
            (
                UNKNOWN
                if env_file is None or not environs
                else FAIL
                if mismatches
                else PASS
            ),
            (
                "effective process environment differs from "
                "/etc/tradingcenter/.env"
                if mismatches
                else "effective process environment matches "
                "/etc/tradingcenter/.env for chain keys"
            ),
            mismatches=mismatches,
            unreadable_units=unreadable,
        )
    )

    stale_processes: list[dict[str, Any]] = []
    if env_file_mtime is not None:
        for unit, info in units.items():
            started = _as_datetime(info.get("started_at"))
            if started is not None and started < env_file_mtime:
                stale_processes.append(
                    {
                        "unit": unit,
                        "started_at": started.isoformat(),
                        "env_file_mtime": env_file_mtime.isoformat(),
                    }
                )
    checks.append(
        _check(
            "processes_started_after_env_change",
            (
                UNKNOWN
                if env_file_mtime is None
                else WARN
                if stale_processes
                else PASS
            ),
            (
                "process started before the last /etc/tradingcenter/.env "
                "change; settings are cached for the process lifetime "
                "(get_settings lru_cache) so the unit needs a restart"
                if stale_processes
                else "all chain processes started after the last env change"
            ),
            stale_processes=stale_processes,
        )
    )

    drop_ins = {
        unit: list(info.get("drop_in_paths") or [])
        for unit, info in units.items()
        if info.get("drop_in_paths")
    }
    checks.append(
        _check(
            "no_systemd_drop_in_overrides",
            WARN if drop_ins else PASS,
            (
                "systemd drop-ins can override Environment= for a unit"
                if drop_ins
                else "no systemd drop-ins on chain units"
            ),
            drop_ins=drop_ins,
        )
    )

    dotenv_overlap: list[str] = []
    dotenv_only: list[str] = []
    if working_directory_dotenv:
        for key in (*CONSISTENCY_KEYS, *SECRET_CONSISTENCY_KEYS):
            if key not in working_directory_dotenv:
                continue
            if env_file is not None and key in env_file:
                dotenv_overlap.append(key)
            else:
                dotenv_only.append(key)
    checks.append(
        _check(
            "working_directory_dotenv_fallback",
            (
                FAIL
                if dotenv_only
                else WARN
                if working_directory_dotenv
                else PASS
            ),
            (
                "backend/.env supplies chain keys missing from "
                "/etc/tradingcenter/.env (silent fallback)"
                if dotenv_only
                else "backend/.env exists; process env wins but any key "
                "later removed from /etc/tradingcenter/.env would silently "
                "fall back to it"
                if working_directory_dotenv
                else "no backend/.env fallback file"
            ),
            dotenv_only_keys=dotenv_only,
            overlapping_keys=dotenv_overlap,
        )
    )
    return checks


def evaluate_snapshot_and_run(
    *,
    now: datetime,
    max_age_seconds: int,
    latest_snapshot: dict[str, Any] | None,
    snapshots_in_window: int,
    window_seconds: int,
    run: dict[str, Any] | None,
    linked_snapshot: dict[str, Any] | None,
    reachability_audit: dict[str, Any] | None,
    required_new_run_after: datetime | None = None,
    recent_failed_runs: list[dict[str, Any]] | None = None,
    macro_budget_fallbacks_24h: int = 0,
    macro_provider_calls_24h: int = 0,
    macro_cache_reuses_24h: int = 0,
) -> list[dict[str, Any]]:
    checks: list[dict[str, Any]] = []

    if latest_snapshot is None:
        checks.append(
            _check(
                "latest_snapshot_fresh",
                FAIL,
                "no market intelligence snapshot exists",
            )
        )
    else:
        observed = _as_datetime(latest_snapshot.get("observed_at"))
        age = (
            (now - observed).total_seconds()
            if observed is not None
            else None
        )
        fresh = age is not None and age <= max_age_seconds
        checks.append(
            _check(
                "latest_snapshot_fresh",
                PASS if fresh else FAIL,
                (
                    "latest snapshot is within max age"
                    if fresh
                    else "latest snapshot is stale; Intelligence will use a "
                    "neutral disabled Macro/News fallback"
                ),
                snapshot_id=str(latest_snapshot.get("id")),
                observed_at=observed.isoformat() if observed else None,
                age_seconds=age,
                max_age_seconds=max_age_seconds,
                snapshot_fingerprint=latest_snapshot.get(
                    "snapshot_fingerprint"
                ),
                content_fingerprint=snapshot_content_fingerprint(
                    latest_snapshot
                ),
            )
        )
        macro_context = latest_snapshot.get("macro_context") or {}
        fred_ok = bool(
            isinstance(macro_context, dict)
            and macro_context.get("available")
        )
        checks.append(
            _check(
                "snapshot_fred_context_available",
                PASS if fred_ok else WARN,
                (
                    "snapshot carries point-in-time FRED context"
                    if fred_ok
                    else "snapshot FRED context unavailable; Claude Macro "
                    "runs without deterministic macro grounding"
                ),
                fred_enabled=(macro_context or {}).get("enabled"),
                series_count=(macro_context or {}).get("series_count"),
                errors=(macro_context or {}).get("errors"),
                error=(macro_context or {}).get("error"),
            )
        )

    checks.append(
        _check(
            "snapshot_cadence",
            PASS if snapshots_in_window > 0 else FAIL,
            (
                f"{snapshots_in_window} snapshots persisted in the last "
                f"{window_seconds}s"
            ),
            snapshots_in_window=snapshots_in_window,
            window_seconds=window_seconds,
        )
    )

    if run is None:
        checks.append(
            _check(
                "intelligence_run_present",
                FAIL,
                "no completed Intelligence run",
            )
        )
        return checks

    completed_at = _as_datetime(run.get("completed_at"))
    if required_new_run_after is not None:
        is_new = (
            completed_at is not None
            and completed_at > required_new_run_after
        )
        checks.append(
            _check(
                "new_intelligence_run",
                PASS if is_new else FAIL,
                (
                    "verified run completed after the verification start"
                    if is_new
                    else "latest completed run predates the verification "
                    "start; wait for the next Intelligence cycle"
                ),
                run_id=str(run.get("id")),
                completed_at=(
                    completed_at.isoformat() if completed_at else None
                ),
                required_after=required_new_run_after.isoformat(),
            )
        )

    outputs = _outputs_by_role(run)
    news_row = outputs.get("news") or {}
    macro_row = outputs.get("macro") or {}
    news = news_row.get("output") or {}
    macro = macro_row.get("output") or {}
    news_snapshot = (
        news.get("market_intel_snapshot")
        if isinstance(news, dict)
        else None
    ) or {}
    macro_det = (
        macro.get("deterministic_macro_context")
        if isinstance(macro, dict)
        else None
    ) or {}

    linked_id = (
        str(linked_snapshot.get("id"))
        if isinstance(linked_snapshot, dict)
        else None
    )
    checks.append(
        _check(
            "run_linked_to_snapshot",
            PASS if linked_id else FAIL,
            (
                "Intelligence run is FK-linked to a snapshot"
                if linked_id
                else "Intelligence run has no snapshot link"
            ),
            run_id=str(run.get("id")),
            linked_snapshot_id=linked_id,
        )
    )

    news_reason = news_unavailable_reason(news)
    news_snapshot_id = str(news_snapshot.get("id") or "") or None
    checks.append(
        _check(
            "news_uses_linked_snapshot",
            (
                PASS
                if news_reason is None
                and linked_id is not None
                and news_snapshot_id == linked_id
                else FAIL
            ),
            (
                "News output was built from the linked snapshot"
                if news_reason is None and news_snapshot_id == linked_id
                else "News output is a fallback or references another "
                "snapshot"
            ),
            unavailable_reason=news_reason,
            news_snapshot_id=news_snapshot_id,
            linked_snapshot_id=linked_id,
        )
    )

    macro_reason = macro_unavailable_reason(macro)
    checks.append(
        _check(
            "macro_not_disabled_fallback",
            PASS if macro_reason is None else FAIL,
            (
                "Macro output is a real Claude Macro interpretation"
                if macro_reason is None
                else "Macro output is a neutral disabled/budget fallback"
            ),
            agent_disabled=bool(
                isinstance(macro, dict) and macro.get("agent_disabled")
            ),
            disabled_reason=(
                macro.get("disabled_reason")
                if isinstance(macro, dict)
                else None
            ),
            provider=macro_row.get("provider"),
            model=macro_row.get("model"),
            reused_cache=macro_row.get("reused_cache"),
            macro_regime=(
                macro.get("macro_regime")
                if isinstance(macro, dict)
                else None
            ),
        )
    )

    macro_snapshot_fp = macro_det.get("market_intel_snapshot_fingerprint")
    macro_content_fp = macro_det.get(
        "market_intel_snapshot_content_fingerprint"
    )
    linked_fp = (
        linked_snapshot.get("snapshot_fingerprint")
        if isinstance(linked_snapshot, dict)
        else None
    )
    linked_content_fp = snapshot_content_fingerprint(linked_snapshot)
    exact = bool(linked_fp) and macro_snapshot_fp == linked_fp
    content_equal = bool(linked_content_fp) and (
        macro_content_fp == linked_content_fp
    )
    checks.append(
        _check(
            "macro_grounded_in_linked_snapshot",
            (
                PASS
                if exact
                else WARN
                if content_equal
                else FAIL
            ),
            (
                "Macro deterministic context fingerprint equals the linked "
                "snapshot"
                if exact
                else "Macro reused a cached interpretation of a "
                "content-identical earlier snapshot"
                if content_equal
                else "Macro deterministic context does not match the linked "
                "snapshot (missing fingerprint or different evidence)"
            ),
            macro_snapshot_id=macro_det.get("market_intel_snapshot_id"),
            macro_snapshot_fingerprint=macro_snapshot_fp,
            macro_content_fingerprint=macro_content_fp,
            linked_snapshot_fingerprint=linked_fp,
            linked_content_fingerprint=linked_content_fp,
        )
    )

    components = (
        (reachability_audit or {}).get("components") or {}
    )
    macro_component = components.get("macro") or {}
    news_component = components.get("news") or {}
    checks.append(
        _check(
            "reachability_macro_available",
            (
                PASS
                if macro_component.get("availability") == "available"
                else FAIL
            ),
            (
                "component reachability reports Macro available"
                if macro_component.get("availability") == "available"
                else "component reachability does not report Macro "
                "available"
            ),
            macro=macro_component,
        )
    )
    checks.append(
        _check(
            "reachability_news_available",
            (
                PASS
                if news_component.get("availability") == "available"
                else WARN
            ),
            "News component availability",
            news=news_component,
        )
    )

    failed = list(recent_failed_runs or [])
    checks.append(
        _check(
            "recent_failed_intelligence_runs",
            WARN if failed else PASS,
            f"{len(failed)} failed Intelligence runs in the last 24h",
            failures=failed[:10],
        )
    )
    checks.append(
        _check(
            "macro_budget_fallbacks_24h",
            WARN if macro_budget_fallbacks_24h else PASS,
            (
                f"{macro_budget_fallbacks_24h} Macro provider-budget "
                "fallbacks in the last 24h"
            ),
            macro_budget_fallbacks_24h=macro_budget_fallbacks_24h,
            macro_provider_calls_24h=macro_provider_calls_24h,
            macro_cache_reuses_24h=macro_cache_reuses_24h,
        )
    )
    return checks


def summarize_checks(checks: list[dict[str, Any]]) -> dict[str, Any]:
    counts = {PASS: 0, FAIL: 0, WARN: 0, UNKNOWN: 0}
    for item in checks:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    if counts[FAIL]:
        verdict = "MACRO_CHAIN_BROKEN"
    elif counts[UNKNOWN]:
        verdict = "MACRO_CHAIN_PARTIALLY_VERIFIED"
    else:
        verdict = "MACRO_CHAIN_HEALTHY"
    return {
        "verification_version": VERIFICATION_VERSION,
        "verdict": verdict,
        "counts": counts,
        "failed_checks": [
            item["check"] for item in checks if item["status"] == FAIL
        ],
        "authority": {
            "service_mutation": False,
            "settings_mutation": False,
            "paper": False,
            "live": False,
        },
    }
