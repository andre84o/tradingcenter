"""Research Test-Robot: run a queue of frozen research strategies unattended.

The robot automates what an operator did by hand for every research
candidate (docs/architecture.md, "Research orchestrator"): for each
``pending`` entry of a JSON strategy queue it runs the entry's existing
runner script (``create``, ``validate``, ``report``, ``diagnose``,
``persist``) with the entry's test period, symbols and decision cadence,
and records the outcome in the queue. ``persist`` stores one
``research_experiments`` row per symbol, with the diagnose result in
``summary.diagnosis``, so the run shows up in Strategy Lab.

It only tests. It never changes a frozen spec, never retries a rejected
strategy with other settings on its own, never writes a Knowledge
Bank verdict (a rejection only gets a ``proposed_verdict``, approved or
declined by an operator with ``apply_research_verdict.py``) and has zero
PAPER/LIVE authority: nothing here activates, promotes or touches Risk
Guard, PAPER or Champion state.

Each step runs as its own subprocess of the runner script, exactly as the
manual commands, with these environment overrides:

- ``RESEARCH_VALIDATION_START_DATE`` / ``RESEARCH_VALIDATION_END_DATE``:
  the entry's ``test_period``;
- ``MARKET_DATA_SYMBOLS``: the entry's ``symbols``;
- ``INTELLIGENCE_POLL_SECONDS``: the entry's ``intelligence_poll_seconds``;
  else the runtime default 900 for a genome with
  ``research_evaluation_interval_minutes`` (it may only lower that cadence);
  else the signal timeframe (first entry rule; for a Strategy Lab candidate
  the lowest rule timeframe) x 60, never below 900, so
  3600 for a 1h strategy. ``NEWS_CACHE_TTL_SECONDS`` is raised to at least
  that value because settings require it;
- ``PYTHONPATH``: this checkout's ``backend/``.

AI proposals (Research Hub). When an entry is rejected or makes no trades,
the robot asks the ``research_proposal`` AI role (DeepSeek) for one
allow-listed parameter change and stores it in the entry (``ai_proposal``)
and in ``research_ai_proposals``. It never acts on it: only a proposal the
operator approved in the Research Hub becomes a new pending entry with
``parameter_overrides`` (``RESEARCH_PARAMETER_OVERRIDES`` makes the runner
build a derived candidate; the frozen spec is unchanged). For a research
profile test (app.services.research_test_profiles: the backend owns
timeframe, cadence and the fixed test steps) the API queues it at once on
the next step; otherwise the next ``run`` queues it on the next unused period
of the same length. Before validating an entry the robot checks
``historical_candles`` coverage (app.services.research_data_check) and marks
an entry without data ``skipped_insufficient_data`` instead of failing. The
nightly ``tradingcenter-research-orchestrator.timer`` runs ``run`` at 02:00.

Research Validation v2 (validation batches). A profile test is a batch of
block entries (app.services.research_test_profiles.validation_batch_entries)
that share one frozen version. The robot runs a block only after every
earlier block of its batch is terminal (completed, rejected or skipped for
missing data), so the blocks run in order and generation 0's holdout runs
last. A block entry validates with ``RESEARCH_WALK_FORWARD_ANCHOR=test_start``
(its walk-forward test windows tile the block; warmup comes from the real
history before each window) and an exclusive end date of the day after the
block, so contiguous blocks leave no day out. A finished block is always
``completed``: its own challenger gate is kept as ``block_gate`` only, and
the verdict is the unchanged gate over all development blocks' windows
(app.services.research_validation_batches). Once a batch is finished
(generation 0: every block; generation 1+: the development blocks) the robot
makes one ``research_proposal`` analysis of the development blocks only
(never the holdout), stores the validated proposals and acts on none of
them; an operator approval queues the next generation. A block left
``running`` or interrupted by a stop is resumed from its checkpoints (at
most ``MAX_AUTO_RESUMES`` times) instead of failing the batch.

Robustness reports. With ``RESEARCH_ROBUSTNESS_REPORTS_ENABLED`` the robot
stores a Volatility Intelligence profile and a Monte Carlo stress report of
every finished test's experiments (and BTC/ETH together) after each test and
before Strategy Lab learns from it, from stored results and candles only
(app.services.research_robustness, docs/research-robustness.md).

Everything else comes from the caller's environment
(``set -a; source /etc/tradingcenter/.env; set +a``). Run it from a research
clone, never from the deploy checkout ``/opt/tradingcenter/app``.

    $PY scripts/run_research_orchestrator.py add --profile breakout-trend-v2 --symbol BTC/USD
    $PY scripts/run_research_orchestrator.py add --id bt2-a-2020-2021 \\
        --strategy-family breakout-trend-v2-1h --spec-version v2 \\
        --start 2020-01-01 --end 2021-12-31 --symbols BTC/USD
    $PY scripts/run_research_orchestrator.py plan
    $PY scripts/run_research_orchestrator.py run
    $PY scripts/run_research_orchestrator.py list
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
DEFAULT_OUTPUT_DIR = "/var/lib/tradingcenter/research-orchestrator/runs"

# The queue itself (format, validation, locks) is shared with the API.
from app.services.research_queue import (  # noqa: E402
    DEFAULT_QUEUE,
    QUEUE_VERSION,
    STATUSES,
    Queue,
    QueueEntryNotFound,
    QueueError,
    locked as _locked,
    now_iso as _now,
    validate_entry,
    validate_queue,
)
from app.services.research_queue import find_entry as _find_entry  # noqa: E402

# The step 5b runner scripts and their spec-version prefixes (shared with
# Strategy Lab, which names the runner of a candidate). Only these are run;
# each exposes create/validate/report/diagnose/persist with --spec.
from app.services.research_test_profiles import (  # noqa: E402,F401
    RESEARCH_WINDOW_CAPITAL_USD,
    RUNNER_SCRIPTS,
    is_batch_entry,
    is_short_profile,
)

STEPS = ("create", "validate", "report", "diagnose", "persist")
# An interrupted or orphaned block resumes from its checkpoints this often
# before it stays failed (an operator then uses "Kör igen").
MAX_AUTO_RESUMES = 2
RESUMABLE_REASONS = ("orphaned_running_entry", "interrupted")


def find_entry(payload: dict[str, Any], entry_id: str) -> dict[str, Any]:
    try:
        return _find_entry(payload, entry_id)
    except QueueEntryNotFound as exc:
        raise SystemExit(str(exc)) from exc


_MODULES: dict[str, Any] = {}


def _runner_module(script: str):
    if script not in _MODULES:
        spec = importlib.util.spec_from_file_location(
            f"orchestrated_{script[:-3]}", SCRIPTS_DIR / script
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _MODULES[script] = module
    return _MODULES[script]


def resolve_runner(
    strategy_family: str,
    spec_version: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The runner script and frozen candidate for a family and spec.

    With ``overrides`` (an approved AI proposal) the candidate is the
    derived one the runner builds under ``RESEARCH_PARAMETER_OVERRIDES``.

    The family is the candidate lineage (e.g. ``breakout-trend-v2-1h``); the
    spec is the short version the runner's ``--spec`` takes (e.g. ``v2``).
    Fails closed when no allow-listed runner, or more than one, builds it.
    A Strategy Lab family (``strategy-lab-<12 hex>``) is loaded from the
    database by ``run_strategy_lab_candidates.py`` instead.
    """
    from app.services.strategy_lab_spec import LINEAGE_PREFIX

    if strategy_family.startswith(LINEAGE_PREFIX):
        return _resolve_lab_runner(strategy_family, spec_version, overrides)
    matches = []
    for script, prefix in RUNNER_SCRIPTS:
        module = _runner_module(script)
        full = f"{prefix}-{spec_version}"
        if full not in getattr(module, "SPEC_VERSIONS", {}):
            continue
        for candidate in module.build_candidates(full):
            if candidate["lineage"] == strategy_family:
                matches.append((script, full, candidate))
    if not matches:
        raise QueueError(
            f"no runner builds {strategy_family} spec {spec_version}"
        )
    if len(matches) > 1:
        raise QueueError(
            f"{strategy_family} spec {spec_version} is ambiguous: "
            + ", ".join(f"{s} {c['label']}" for s, _, c in matches)
        )
    script, full, candidate = matches[0]
    if overrides:
        from app.services.research_parameter_overrides import derive_candidate

        candidate = derive_candidate(candidate, overrides)
    genome = candidate["genome"]
    if isinstance(genome.get("two_sided"), dict):
        # A two-sided strategy decides on its sides' (shared) signal timeframe.
        genome = genome["two_sided"].get("long") or {}
    rules = genome.get("rule_spec", {}).get("entry_rules") or []
    return {
        "script": script,
        "spec_version": full,
        "spec": spec_version,
        "label": candidate["label"],
        "candidate_id": str(candidate["id"]),
        "fingerprint": candidate["fingerprint"],
        **({"parameter_overrides": dict(overrides)} if overrides else {}),
        "evaluation_interval_minutes": candidate["genome"].get(
            "research_evaluation_interval_minutes"
        ),
        # The step 5b runners put the signal timeframe first.
        "signal_interval_minutes": (
            int(rules[0]["timeframe_minutes"]) if rules else None
        ),
    }


LAB_RUNNER = "run_strategy_lab_candidates.py"


def _lab_candidates(strategy_family: str, spec_version: str) -> list[dict[str, Any]]:
    module = _runner_module(LAB_RUNNER)
    try:
        return module.load_candidates(strategy_family, spec_version)
    except module.StrategyLabCandidateMissing as exc:
        raise QueueError(str(exc)) from exc


def _resolve_lab_runner(
    strategy_family: str,
    spec_version: str,
    overrides: dict[str, Any] | None,
) -> dict[str, Any]:
    candidate = _lab_candidates(strategy_family, spec_version)[0]
    if overrides:
        from app.services.research_parameter_overrides import derive_candidate

        candidate = derive_candidate(candidate, overrides)
    rule_spec = candidate["genome"].get("rule_spec", {})
    frames = [
        int(rule["timeframe_minutes"])
        for rule in (rule_spec.get("entry_rules") or []) + (rule_spec.get("exit_rules") or [])
    ]
    module = _runner_module(LAB_RUNNER)
    return {
        "script": LAB_RUNNER,
        "spec_version": module.design_version(spec_version),
        "spec": spec_version,
        "family": strategy_family,
        "label": candidate["label"],
        "candidate_id": str(candidate["id"]),
        "fingerprint": candidate["fingerprint"],
        **({"parameter_overrides": dict(overrides)} if overrides else {}),
        "evaluation_interval_minutes": candidate["genome"].get(
            "research_evaluation_interval_minutes"
        ),
        # The lowest rule timeframe: the Strategy Lab only allows confirmation
        # rules above the signal timeframe, and the compiler keeps the spec's
        # rule order (a 4h filter may come first), so the first rule is not
        # the signal. Validation replays on the same lowest timeframe.
        "signal_interval_minutes": min(frames) if frames else None,
    }


def _window_test_days(entry: dict[str, Any] | None = None) -> int | None:
    """The walk-forward test window length the runners validated with (same
    settings and environment as their subprocesses; a 1m entry's own
    windows)."""
    windows = (entry or {}).get("walk_forward") or {}
    if windows.get("test_days") is not None:
        return int(windows["test_days"])
    try:
        from app.config import get_settings

        return int(get_settings().research_walk_forward_test_days)
    except Exception:
        return None


def _runtime_default(field: str) -> int:
    from app.config import Settings

    return int(Settings.model_fields[field].default)


def poll_seconds_for(entry: dict[str, Any], runner: dict[str, Any]) -> int:
    """INTELLIGENCE_POLL_SECONDS for the entry's validation subprocesses.

    A genome with ``research_evaluation_interval_minutes`` (which may only
    lower the runtime cadence; validation rejects a longer one as
    ``invalid_research_evaluation_interval``) keeps the runtime default.
    Without it the replay decides every poll // 60 minutes, so the poll is
    the signal timeframe: 3600 for a 1h strategy, decided on every closed
    1h candle. Never below the runtime default.
    """
    field = runner.get("evaluation_interval_minutes")
    explicit = entry.get("intelligence_poll_seconds")
    if explicit is not None:
        if field and explicit < int(field) * 60:
            raise QueueError(
                f"entry {entry['id']}: intelligence_poll_seconds {explicit} "
                f"is below the genome's {field}-minute research cadence"
            )
        return int(explicit)
    cadence = field or runner.get("signal_interval_minutes")
    if not cadence:
        raise QueueError(
            f"entry {entry['id']}: no research cadence or entry rule "
            "timeframe; set intelligence_poll_seconds explicitly"
        )
    return max(int(cadence) * 60, _runtime_default("intelligence_poll_seconds"))


def entry_environment(
    entry: dict[str, Any],
    runner: dict[str, Any],
    base: dict[str, str] | None = None,
) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    poll = poll_seconds_for(entry, runner)
    news_ttl = int(
        env.get("NEWS_CACHE_TTL_SECONDS")
        or _runtime_default("news_cache_ttl_seconds")
    )
    path = [str(BACKEND_DIR)]
    if env.get("PYTHONPATH"):
        path.append(env["PYTHONPATH"])
    end = entry["test_period"]["end"]
    if is_batch_entry(entry):
        # Blocks are inclusive periods; validation's end date is exclusive.
        end = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
    env.update(
        {
            "RESEARCH_VALIDATION_START_DATE": entry["test_period"]["start"],
            "RESEARCH_VALIDATION_END_DATE": end,
            "MARKET_DATA_SYMBOLS": ",".join(entry["symbols"]),
            "INTELLIGENCE_POLL_SECONDS": str(poll),
            "NEWS_CACHE_TTL_SECONDS": str(max(news_ttl, poll)),
            "PYTHONPATH": os.pathsep.join(path),
        }
    )
    # Only an entry with approved overrides passes them to the runner; never
    # inherit them from the caller's environment.
    env.pop(OVERRIDES_ENV, None)
    # Set per entry by run_entry; never inherited either.
    env.pop(RUN_SUMMARY_ENV, None)
    env.pop(VALIDATION_CONTEXT_ENV, None)
    # A 1m entry validates with its profile's short walk-forward windows
    # (research_test_profiles.ONE_MINUTE_WALK_FORWARD); every other entry
    # keeps the runtime settings.
    env.pop(WALK_FORWARD_ENV["anchor"], None)
    for name, key in WALK_FORWARD_ENV.items():
        value = (entry.get("walk_forward") or {}).get(name)
        if value is not None:
            env[key] = str(value) if name == "anchor" else str(int(value))
    if entry.get("parameter_overrides"):
        env[OVERRIDES_ENV] = json.dumps(entry["parameter_overrides"], sort_keys=True)
    return env


OVERRIDES_ENV = "RESEARCH_PARAMETER_OVERRIDES"
# The entry's own validation result (run_breakout_trend_candidates):
RUN_SUMMARY_ENV = "RESEARCH_RUN_SUMMARY_FILE"
RUN_SUMMARY_NAME = "validation_summary"
# A full candidate validation (app.services.full_candidate_validation)
# writes the candidate row and passes its context to the runner.
FULL_VALIDATION_KIND = "candidate_validation"
VALIDATION_CONTEXT_ENV = "RESEARCH_VALIDATION_CONTEXT"


def is_full_validation(entry: dict[str, Any]) -> bool:
    return entry.get("kind") == FULL_VALIDATION_KIND
WALK_FORWARD_ENV = {
    "train_days": "RESEARCH_WALK_FORWARD_TRAIN_DAYS",
    "test_days": "RESEARCH_WALK_FORWARD_TEST_DAYS",
    "purge_minutes": "RESEARCH_WALK_FORWARD_PURGE_MINUTES",
    "embargo_days": "RESEARCH_WALK_FORWARD_EMBARGO_DAYS",
    "anchor": "RESEARCH_WALK_FORWARD_ANCHOR",
}
ENV_KEYS = (
    OVERRIDES_ENV,
    *WALK_FORWARD_ENV.values(),
    "RESEARCH_VALIDATION_START_DATE",
    "RESEARCH_VALIDATION_END_DATE",
    "MARKET_DATA_SYMBOLS",
    "INTELLIGENCE_POLL_SECONDS",
    "NEWS_CACHE_TTL_SECONDS",
    "PYTHONPATH",
)


def step_commands(
    entry: dict[str, Any],
    runner: dict[str, Any],
    run_dir: Path,
) -> list[tuple[str, list[str]]]:
    script = str(SCRIPTS_DIR / runner["script"])
    label = runner["label"]
    base = [sys.executable, script]
    spec = ["--spec", runner["spec"]]
    if runner.get("family"):
        spec = ["--family", runner["family"], *spec]
    diagnose = [*base, "diagnose", *spec, "--candidate", label,
                "--output", str(run_dir / "diagnose.json")]
    if entry.get("diagnose_days"):
        diagnose += ["--days", str(entry["diagnose_days"])]
    return [
        ("create", [*base, "create", *spec, "--only", label, "--apply"]),
        ("validate", [*base, "validate", *spec, "--only", label,
                      "--output", str(run_dir / "validate.json")]),
        # report reads baselines from the runner's own default --output-dir.
        ("report", [*base, "report", *spec, "--only", label,
                    "--output", str(run_dir / "report.json")]),
        ("diagnose", diagnose),
        ("persist", [*base, "persist", *spec, "--only", label, "--apply",
                     "--diagnosis-file", str(run_dir / "diagnose.json"),
                     "--output", str(run_dir / "persist.json")]),
    ]


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"missing or unreadable {path.name}: {exc}") from exc


def _verdict_code(entry: dict[str, Any]) -> str:
    raw = "-".join(
        [
            entry["strategy_family"],
            entry["spec_version"],
            entry["test_period"]["start"],
            entry["test_period"]["end"],
        ]
    )
    return re.sub(r"[^A-Z0-9]+", "_", raw.upper()).strip("_") + "_NO_EDGE"


def research_analyses(diagnosis: dict[str, Any], symbols: list[str]) -> dict[str, Any]:
    """Per symbol: the research risk analysis of the current run's diagnose
    row (a ``run: previous`` comparison row is left out)."""
    return {
        str(item["symbol"]): item["research_analysis"]
        for item in diagnosis.get("trade_diagnosis") or []
        if isinstance(item, dict) and item.get("symbol") in symbols
        and item.get("run", "current") == "current"
        and isinstance(item.get("research_analysis"), dict)
    }


def outcome_from_outputs(
    entry: dict[str, Any],
    runner: dict[str, Any],
    run_dir: Path,
    *,
    costs: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Queue changes from the step outputs: status, result and, for a
    rejection without any positive symbol, a proposed (never applied)
    TESTED_NOT_SUPPORTED verdict."""
    validated = (_read_json(run_dir / "validate.json").get("validated") or [{}])[0]
    report = (_read_json(run_dir / "report.json").get("candidates") or [{}])[0]
    persisted = _read_json(run_dir / "persist.json").get("persisted") or []
    diagnosis = _read_json(run_dir / "diagnose.json")
    if str(validated.get("id")) != runner["candidate_id"]:
        raise RuntimeError("validate.json is for another candidate")
    candidate_status = str(validated.get("status") or "")
    evidence = report.get("evidence_level") or {}
    experiments = [
        {"symbol": item["symbol"], "experiment_id": item["experiment_id"]}
        for item in persisted
        if item.get("symbol") in entry["symbols"]
    ]
    per_symbol = {
        symbol: {
            key: metrics.get(key)
            for key in (
                "window_count", "trade_count", "win_rate_pct", "average_r",
                "compound_return_pct", "positive_windows",
                "max_window_drawdown_pct", "exit_reasons", "net_pnl_usd",
                "gross_pnl_usd", "fees_and_slippage_usd", "wins", "losses",
                # For Strategy Comparison: risk-adjusted window return and
                # the buy-and-hold benchmark on the same windows.
                "window_sharpe_annualized", "mean_return_pct",
                "buy_hold_mean_return_pct",
                # Per market regime (window returns), for Research Learning.
                "regimes",
            )
        }
        for symbol, metrics in sorted((report.get("per_symbol") or {}).items())
        if symbol in entry["symbols"]
    }
    result = {
        "candidate_id": runner["candidate_id"],
        "candidate_label": runner["label"],
        "runner_script": runner["script"],
        "spec_version": runner["spec_version"],
        "candidate_status": candidate_status,
        "rejection_reason": validated.get("rejection_reason"),
        "checkpoint_fingerprint": validated.get("checkpoint_fingerprint"),
        "evidence_level": evidence,
        "per_symbol": per_symbol,
        # What the money figures are measured against (Research Hub).
        "window_capital_usd": format(RESEARCH_WINDOW_CAPITAL_USD, "f"),
        "window_test_days": _window_test_days(entry),
        "costs": costs,
        "all_rules_pass_count": {
            item["symbol"]: item.get("all_rules_pass_count")
            for item in diagnosis.get("rule_pass_rates") or []
            if item.get("symbol") in entry["symbols"]
        },
        "experiments": experiments,
        "run_dir": str(run_dir),
        # CVaR, liquidity stress and decision-time regimes of this test
        # (research_risk_analysis, computed by diagnose from the stored
        # windows). A batch combines its development blocks; the holdout
        # block's analysis is stored but never combined or sent to an AI.
        "research_analysis": research_analyses(diagnosis, entry["symbols"]),
    }
    if is_batch_entry(entry):
        # A block is one part of a validation batch: its own challenger gate
        # (a few windows) is recorded, never the verdict. The batch verdict
        # is the gate over every development block's windows.
        result["block_gate"] = {
            "candidate_status": candidate_status,
            "rejection_reason": validated.get("rejection_reason"),
            "verdict": False,
        }
        result["windows"] = {
            symbol: rows
            for symbol, rows in (validated.get("windows") or {}).items()
            if symbol in entry["symbols"] and isinstance(rows, list)
        }
        return {
            "status": "completed",
            "finished_at": _now(),
            "result": result,
            "error": None,
        }
    changes: dict[str, Any] = {
        "status": "rejected" if candidate_status == "rejected" else "completed",
        "finished_at": _now(),
        "result": result,
        "error": None,
    }
    if candidate_status != "rejected":
        return changes
    missing = sorted(set(entry["symbols"]) - {e["symbol"] for e in experiments})
    if evidence.get("evidence_level") != "REJECTED" or missing or not experiments:
        changes["proposed_verdict"] = None
        changes["verdict_not_proposed_reason"] = (
            f"missing experiments for {', '.join(missing)}"
            if missing or not experiments
            else f"evidence level {evidence.get('evidence_level')!r} is not "
            "REJECTED; an operator decides"
        )
        return changes
    changes["verdict_not_proposed_reason"] = None
    changes["proposed_verdict"] = {
        "status": "proposed",
        "evidence_state": "TESTED_NOT_SUPPORTED",
        "verdict_code": _verdict_code(entry),
        "reason": evidence.get("reason"),
        "rejection_reason": validated.get("rejection_reason"),
        "candidate_id": runner["candidate_id"],
        "experiment_ids": [e["experiment_id"] for e in experiments],
        "timeframe": (
            f"{runner['signal_interval_minutes']}m"
            if runner.get("signal_interval_minutes")
            else None
        ),
        "costs": costs,
        "proposed_at": _now(),
        "proposed_by": "research-orchestrator",
    }
    return changes


class Interrupted(Exception):
    pass


def _on_sigterm(signum, frame):  # pragma: no cover - signal handler
    raise Interrupted(f"signal {signum}")


def _costs() -> dict[str, Any]:
    from app.config import get_settings
    from app.services.backtest_fees import backtest_fee_bps

    settings = get_settings()
    return {
        "fee_bps_per_side": float(backtest_fee_bps(settings)),
        "slippage_bps_per_side": float(settings.paper_slippage_bps),
    }


def _check_app_import() -> None:
    import app

    loaded = Path(app.__file__).resolve().parent
    if loaded != BACKEND_DIR / "app":
        raise SystemExit(
            f"app is imported from {loaded}, not this checkout; run with "
            f"PYTHONPATH={BACKEND_DIR}"
        )


def _candidate_genome(entry: dict[str, Any], runner: dict[str, Any]) -> dict[str, Any]:
    module = _runner_module(runner["script"])
    built = (
        _lab_candidates(runner["family"], runner["spec"])
        if runner.get("family")
        else module.build_candidates(runner["spec_version"])
    )
    for candidate in built:
        if candidate["label"] == runner["label"] and candidate["lineage"] == entry["strategy_family"]:
            if entry.get("parameter_overrides"):
                from app.services.research_parameter_overrides import derive_candidate

                candidate = derive_candidate(candidate, entry["parameter_overrides"])
            return candidate["genome"]
    raise QueueError(f"entry {entry['id']}: candidate genome not found")


def ai_proposal_for(
    entry: dict[str, Any],
    runner: dict[str, Any],
    changes: dict[str, Any],
    run_dir: Path,
) -> dict[str, Any] | None:
    """Ask DeepSeek for one allow-listed change after a rejected or
    no-trade entry and store it; the robot never acts on it. Failures are
    recorded, never raised, so the entry keeps its outcome."""
    import asyncio

    from app.ai.providers import AIProviderClient
    from app.config import get_settings
    from app.services.research_ai_proposals import (
        PostgresResearchProposalRepository,
        needs_proposal,
        propose,
    )

    if is_batch_entry(entry):
        return None  # a batch is analysed as a whole (batch_analysis_for)
    result = changes.get("result") or {}
    if not needs_proposal(changes.get("status", ""), result):
        return None
    settings = get_settings()
    if not settings.research_ai_proposal_enabled:
        return {"status": "unavailable", "reason": "RESEARCH_AI_PROPOSAL_ENABLED is false"}
    postgres = settings.database_backend.strip().lower() == "postgres" and bool(settings.database_url)
    try:
        genome = _candidate_genome(entry, runner)
        diagnosis = json.loads((run_dir / "diagnose.json").read_text(encoding="utf-8"))
        proposal = asyncio.run(
            propose(
                entry=entry,
                result=result,
                genome=genome,
                diagnosis=diagnosis,
                providers=AIProviderClient(settings),
                database_url=settings.database_url if postgres else None,
            )
        )
        if postgres:
            row = asyncio.run(
                PostgresResearchProposalRepository(database_url=settings.database_url).save(
                    entry=entry,
                    proposal=proposal,
                    experiment_ids=[e["experiment_id"] for e in result.get("experiments") or []],
                )
            )
            proposal["proposal_id"] = str(row["id"])
        proposal["created_at"] = _now()
        return proposal
    except Exception as exc:  # noqa: BLE001 - the test outcome stands
        return {"status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"[:500]}


def import_approved_proposals(queue: Queue, *, today: date | None = None) -> list[str]:
    """Approved Research Hub proposals become pending entries (once each)."""
    import asyncio

    from app.config import get_settings
    from app.services.research_ai_proposals import (
        PostgresResearchProposalRepository,
        rerun_entry,
    )

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return []
    repository = PostgresResearchProposalRepository(database_url=settings.database_url)
    added: list[str] = []
    for proposal in asyncio.run(repository.approved()):
        def mutate(payload, proposal=proposal):
            if proposal.get("batch_id"):
                from app.services.research_hub_queue import append_generation

                entry_id = append_generation(payload, proposal, added_by="research-orchestrator-approval")
                first = next(e for e in payload["entries"] if e["id"] == entry_id)
                resolve_runner(first["strategy_family"], first["spec_version"], first["parameter_overrides"])
                return entry_id
            if any(e.get("proposal_id") == str(proposal["id"]) for e in payload["entries"]):
                return next(e["id"] for e in payload["entries"] if e.get("proposal_id") == str(proposal["id"]))
            entry = rerun_entry(
                proposal,
                existing_ids={e["id"] for e in payload["entries"]},
                today=today or datetime.now(timezone.utc).date(),
                parent=next(
                    (e for e in payload["entries"] if e["id"] == proposal["queue_entry_id"]),
                    None,
                ),
            )
            entry["added_at"] = _now()
            validate_entry(entry)
            resolve_runner(entry["strategy_family"], entry["spec_version"], entry["parameter_overrides"])
            payload["entries"].append(entry)
            return entry["id"]

        try:
            entry_id = queue.update(mutate)
        except (QueueError, ValueError) as exc:
            # HubQueueConflict is a ValueError: e.g. another generation of
            # the lineage still runs; the next run tries again.
            print(f"proposal={proposal['id']} not queued: {exc}", flush=True)
            continue
        asyncio.run(repository.mark_queued(proposal_id=proposal["id"], rerun_entry_id=entry_id))
        added.append(entry_id)
        print(f"proposal={proposal['id']} queued entry={entry_id}", flush=True)
    return added


def block_is_runnable(payload: dict[str, Any], entry: dict[str, Any]) -> bool:
    from app.services.research_validation_batches import block_is_runnable as runnable

    return runnable(payload, entry)


def resume_interrupted_blocks(payload: dict[str, Any]) -> list[str]:
    """A block that was orphaned or interrupted goes back to pending (its
    completed windows are checkpointed, so only the unfinished one reruns),
    at most MAX_AUTO_RESUMES times. A step that failed for any other reason
    stays failed."""
    resumed = []
    for entry in payload["entries"]:
        if not is_batch_entry(entry) or entry["status"] != "failed":
            continue
        reason = (entry.get("error") or {}).get("reason")
        tries = int(entry.get("auto_resumes") or 0)
        if reason not in RESUMABLE_REASONS or tries >= MAX_AUTO_RESUMES:
            continue
        entry.update({
            "status": "pending", "auto_resumes": tries + 1, "resumed_at": _now(),
            "resumed_from": entry.get("error"), "error": None, "current_step": None,
            "finished_at": None,
        })
        resumed.append(entry["id"])
    return resumed


def _lineage_versions(database_url: str, entries, root, base_genome) -> set:
    """Effective parameter versions the lineage tested or was offered."""
    import asyncio

    from app.services.research_ai_proposals import PostgresResearchProposalRepository
    from app.services.research_parameter_overrides import apply_overrides, current_values
    from app.services.research_validation_batches import version_key

    overrides = [
        e.get("parameter_overrides") or {}
        for e in entries
        if is_batch_entry(e) and e.get("lineage_root") == root
    ]
    if database_url:
        overrides += asyncio.run(
            PostgresResearchProposalRepository(database_url=database_url)
            .lineage_versions(lineage_root=root)
        )
    versions = set()
    for item in overrides:
        try:
            genome = apply_overrides(base_genome, item) if item else base_genome
        except ValueError:
            continue
        versions.add(version_key(current_values(genome)))
    return versions


def batch_analysis_for(queue: Queue, batch_id: str, *, settings=None) -> dict[str, Any] | None:
    """One AI analysis of a finished batch (development blocks only), once.

    Idempotent: a batch with a stored analysis is never analysed again; a
    failed call is retried at most twice. Disabled or over the daily budget
    is recorded and retried by a later run without counting as an attempt.
    The robot never acts on a proposal."""
    import asyncio

    from app.ai.providers import AIProviderClient
    from app.config import get_settings
    from app.services.research_ai_proposals import (
        PostgresResearchProposalRepository,
        analyze_batch,
        batch_prompt_parameters,
        ground_citations,
    )
    from app.services.research_risk_analysis import analysis_basis, usable_analyses
    from app.services.research_validation_batches import (
        analyses_in_last_day,
        analysis_anchor,
        analysis_of,
        analysis_payload,
        analysis_ready,
        batch_entries,
        batch_summary,
        compare_generations,
        validate_proposals,
        variants_tested,
    )

    settings = settings or get_settings()
    payload = queue.load()
    groups = batch_entries(payload)
    entries = groups.get(batch_id) or []
    if not analysis_ready(entries):
        return None
    if is_short_profile((entries[0] or {}).get("profile")):
        # The owner's SHORT strategies on Kraken prices: no AI analysis yet
        # (the prompt reads LONG benchmarks, and a proposal could not be
        # rerun; run_futures_short_candidates.py refuses overrides).
        return None
    stored = analysis_of(entries) or {}
    if (
        stored.get("status") in ("completed", "skipped") and not cut_off_analysis(stored)
    ) or int(stored.get("attempts") or 0) >= 2:
        return None
    anchor = analysis_anchor(entries)

    def store(analysis: dict[str, Any]) -> dict[str, Any]:
        queue.update_entry(anchor["id"], {"batch_analysis": analysis})
        return analysis

    base = {"version": "research-batch-analysis-v1", "attempts": int(stored.get("attempts") or 0)}
    if not settings.research_ai_proposal_enabled:
        return store({**base, "status": "disabled", "reason": "RESEARCH_AI_PROPOSAL_ENABLED is false"})
    budget = int(settings.research_ai_proposal_max_analyses_per_day)
    if analyses_in_last_day(payload) >= budget:
        return store({**base, "status": "deferred_budget",
                      "reason": f"{budget} batch analyses in the last 24 hours"})
    postgres = settings.database_backend.strip().lower() == "postgres" and bool(settings.database_url)
    root = str(anchor.get("lineage_root"))
    attempt = {**base, "attempts": base["attempts"] + 1, "called_at": _now()}
    try:
        runner = resolve_runner(anchor["strategy_family"], anchor["spec_version"])
        base_genome = _candidate_genome({**anchor, "parameter_overrides": None}, runner)
        tested_genome = _candidate_genome(anchor, runner)
        summaries = [batch_summary(group, settings=settings) for group in groups.values()]
        variants = variants_tested(summaries, root)
        parent_id = anchor.get("parent_batch_id")
        comparison = (
            compare_generations(
                entries, groups[parent_id],
                min_trades=int(settings.research_challenger_min_trades),
                solid_trades=int(settings.research_challenger_symbol_min_trades),
            )
            if parent_id in groups else None
        )
        known = _lineage_versions(
            settings.database_url if postgres else "", payload["entries"], root, base_genome,
        )
        evidence = analysis_payload(
            entries,
            settings=settings,
            current_parameters=batch_prompt_parameters(tested_genome),
            tested_versions=[dict(v) for v in sorted(known)],
            parent_comparison=comparison,
            variants=variants,
        )
        max_count = int(settings.research_ai_proposal_max_per_analysis)
        answer = asyncio.run(analyze_batch(
            payload=evidence,
            providers=AIProviderClient(settings),
            database_url=settings.database_url if postgres else None,
            max_count=max_count,
        ))
        # A cited analysis without sufficient evidence never backs a change.
        answer = ground_citations(answer, usable_analyses(evidence["analyses"]))
        proposals = validate_proposals(
            answer["proposals"],
            base_genome=base_genome,
            current_overrides=anchor.get("parameter_overrides") or {},
            known_versions=known,
            max_count=max_count,
        )
        experiment_ids = [
            x["experiment_id"]
            for e in entries if int(e.get("block") or 0) in set(evidence_blocks(evidence))
            for x in (e.get("result") or {}).get("experiments") or []
        ]
        rows = []
        if postgres and proposals:
            dev_periods = [b["period"] for b in evidence["blocks"]]
            rows = asyncio.run(
                PostgresResearchProposalRepository(database_url=settings.database_url).save_batch(
                    anchor=anchor,
                    batch={
                        "batch_id": batch_id,
                        "generation": int(anchor.get("generation") or 0),
                        "lineage_root": root,
                        "variants_tested": variants,
                        "period": {"start": dev_periods[0]["start"], "end": dev_periods[-1]["end"]},
                    },
                    analysis=answer,
                    proposals=proposals,
                    experiment_ids=experiment_ids,
                )
            )
        ids = {int(r["proposal_index"]): str(r["id"]) for r in rows}
        return store({
            **attempt,
            "status": "completed",
            "explanation": answer["explanation"],
            "evidence": evidence["evidence"],
            "variants_tested": variants,
            "development_blocks": evidence_blocks(evidence),
            "holdout_used": False,
            # The research analyses the AI read and the risks it named.
            "analysis_basis": analysis_basis(evidence["analyses"]),
            "risks": answer.get("risks") or [],
            "proposals": [
                {**{k: p.get(k) for k in ("status", "parameter", "current_value", "proposed_value",
                                         "invalid_reason", "explanation", "resulting_overrides",
                                         "analyses_used", "unsupported_analyses")},
                 "index": i, "proposal_id": ids.get(i)}
                for i, p in enumerate(proposals)
            ],
            "provider": answer["provider"],
            "model": answer["model"],
            "input_tokens": answer["input_tokens"],
            "output_tokens": answer["output_tokens"],
            "estimated_cost_usd": answer["estimated_cost_usd"],
        })
    except Exception as exc:  # noqa: BLE001 - the test results stand
        return store({**attempt, "status": "unavailable", "reason": f"{type(exc).__name__}: {exc}"[:500]})


def cut_off_analysis(stored: dict[str, Any]) -> bool:
    """A batch analysis stored as "completed" before 2026-10-24 whose AI
    answer was cut off at the 700-token limit: its explanation is the raw,
    unparsed JSON and it has no risks. It gets one more attempt (within the
    usual two and the daily budget)."""
    return (
        stored.get("status") == "completed"
        and str(stored.get("explanation") or "").lstrip().startswith("{")
        and not stored.get("risks")
    )


def evidence_blocks(evidence: dict[str, Any]) -> list[int]:
    return [int(b["block"]) for b in evidence.get("blocks") or []]


def pending_batch_analyses(queue: Queue) -> list[str]:
    """Analyse every finished batch that has no analysis yet. Never raises."""
    from app.services.research_validation_batches import analysis_of, analysis_ready, batch_entries

    done = []
    try:
        groups = batch_entries(queue.load())
    except (QueueError, OSError):
        return done
    for batch_id, entries in groups.items():
        stored = analysis_of(entries) or {}
        if not analysis_ready(entries) or stored.get("status") in ("completed", "skipped"):
            continue
        try:
            outcome = batch_analysis_for(queue, batch_id)
        except Exception as exc:  # noqa: BLE001
            print(f"batch={batch_id} analysis failed: {type(exc).__name__}: {exc}", flush=True)
            continue
        if outcome:
            done.append(f"{batch_id}={outcome.get('status')}")
    if done:
        print("batch_analyses " + " ".join(done), flush=True)
    return done


def strategy_lab_services(settings):
    """Repository, candidate repository, Capability Center bridge and data
    check for the Strategy Lab builder (PostgreSQL only)."""
    from app.services.research_repository import PostgresResearchRepository
    from app.services.strategy_candidate_repository import PostgresStrategyCandidateRepository
    from app.services.strategy_lab_proposals import (
        CapabilityCenterBridge,
        PostgresStrategyLabRepository,
    )

    candidates = PostgresStrategyCandidateRepository(database_url=settings.database_url)
    return {
        "repository": PostgresStrategyLabRepository(database_url=settings.database_url),
        "candidate_repository": candidates,
        "capability_center": CapabilityCenterBridge(
            research_repository=PostgresResearchRepository(database_url=settings.database_url),
            candidate_repository=candidates,
            settings=settings,
        ),
        "data_check": lambda symbols, timeframes: build_data_check(settings, symbols, timeframes),
    }


async def build_data_check(settings, symbols: list[str], timeframes: list[int]) -> dict[str, Any]:
    """Per timeframe: the symbols with candles for the test periods."""
    from app.services.strategy_lab_discovery import testable_symbols_by_timeframe

    return await testable_symbols_by_timeframe(
        database_url=settings.database_url,
        exchange=settings.market_data_provider.lower(),
        symbols=symbols,
        timeframes=timeframes,
    )


def strategy_lab_maintenance(queue: Queue, *, discover: bool = True, force: bool = False) -> dict[str, Any]:
    """Resume interrupted Strategy Lab builds, record missing test
    learnings, run discovery when it is due, then the research-only
    autopilot when it is enabled. Never raises: a Strategy Lab problem must
    not stop the tests."""
    import asyncio

    from app.config import get_settings

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return {"status": "unavailable", "reason": "PostgreSQL is required"}
    outcome: dict[str, Any] = {"resumed_builds": []}
    try:
        from app.services.strategy_lab_proposals import build_proposal

        services = strategy_lab_services(settings)

        async def resume() -> list[str]:
            done = []
            for row in await services["repository"].builds_to_resume():
                built = await build_proposal(
                    repository=services["repository"],
                    candidate_repository=services["candidate_repository"],
                    proposal_id=row["id"],
                    actor="research-orchestrator",
                    capability_center=services["capability_center"],
                    data_check=services["data_check"],
                )
                done.append(f"{row['id']}={built['status']}")
            return done

        outcome["resumed_builds"] = asyncio.run(resume())
    except Exception as exc:  # noqa: BLE001
        outcome["resume_error"] = f"{type(exc).__name__}: {exc}"[:300]
    # Robustness reports, then Research Learning (which reads their
    # volatility states), so discovery reads every finished test.
    outcome["robustness"] = research_robustness(settings, queue)
    outcome["learnings"] = strategy_lab_learn(settings, queue)
    if discover:
        try:
            outcome["discovery"] = run_strategy_lab_discovery(settings, queue, force=force)
        except Exception as exc:  # noqa: BLE001
            outcome["discovery"] = {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}
    outcome["autopilot"] = strategy_lab_autopilot(settings, queue, build=True)
    print("strategy_lab " + json.dumps(outcome, default=str, sort_keys=True), flush=True)
    return outcome


def _lab_jobs(repository, payload) -> list[dict[str, Any]]:
    """Queue jobs with their evidence status (Strategy Lab provenance)."""
    import asyncio

    from app.services.research_evidence_status import lab_chains, lab_provenance
    from app.services.research_hub_queue import queue_jobs

    rows = asyncio.run(repository.list(limit=500))
    runs = asyncio.run(repository.runs_by_ids(run_ids=[r.get("discovery_run_id") for r in rows]))
    provenance = {
        str(r["id"]): lab_provenance(r, runs.get(str(r.get("discovery_run_id") or ""))) for r in rows
    }
    return queue_jobs(payload, provenance=provenance, chains=lab_chains(rows))


def strategy_lab_learn(settings, queue: Queue) -> dict[str, Any]:
    """Research Learning of every finished Strategy Lab test without a
    learning for its current result (deterministic, no AI, idempotent).
    Never raises; a failure is reported, never as success."""
    import asyncio

    from app.services.research_robustness import PostgresResearchRobustnessRepository
    from app.services.strategy_lab_learning import record_learnings
    from app.services.strategy_lab_proposals import PostgresStrategyLabRepository

    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return {"status": "unavailable", "reason": "PostgreSQL is required"}
    try:
        repository = PostgresStrategyLabRepository(database_url=settings.database_url)
        payload = queue.load()
        stored = asyncio.run(record_learnings(
            repository=repository, payload=payload, jobs=_lab_jobs(repository, payload),
            min_trades=settings.research_challenger_min_trades,
            solid_trades=settings.research_challenger_symbol_min_trades,
            # Stored volatility profiles only; without migration 103 or the
            # reports the learning simply has no volatility states.
            robustness_repository=(
                PostgresResearchRobustnessRepository(database_url=settings.database_url)
                if settings.research_robustness_reports_enabled
                else None
            ),
        ))
        return {"status": "completed",
                "stored": [f"{r['queue_entry_id']}={r['verdict']}" for r in stored]}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}


def research_robustness(settings, queue: Queue, *, first: str | None = None) -> dict[str, Any]:
    """Volatility Intelligence and Monte Carlo stress reports of finished
    tests that have none yet (research_robustness), when enabled; at most
    RESEARCH_ROBUSTNESS_MAX_ENTRIES_PER_RUN entries, ``first`` before the
    backlog. Reads stored results and candles only (no backtest, no AI).
    Never raises; a failure is reported, never as success."""
    import asyncio

    from app.services.repository_factory import (
        create_backtest_repository,
        create_research_results_repository,
    )
    from app.services.research_robustness import (
        PostgresResearchRobustnessRepository,
        record_pending_reports,
    )

    if not settings.research_robustness_reports_enabled:
        return {"status": "disabled"}
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return {"status": "unavailable", "reason": "PostgreSQL is required"}
    try:
        stored = asyncio.run(record_pending_reports(
            payload=queue.load(),
            results_repository=create_research_results_repository(settings),
            candle_repository=create_backtest_repository(settings),
            robustness_repository=PostgresResearchRobustnessRepository(database_url=settings.database_url),
            exchange=settings.market_data_provider.lower(),
            max_entries=settings.research_robustness_max_entries_per_run,
            simulations=settings.research_monte_carlo_simulations,
            first=first,
        ))
        return {"status": "completed", "stored": stored}
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}


def research_robustness_after_test(queue: Queue, entry: dict[str, Any]) -> None:
    """After any finished test (fixed profile or Strategy Lab): its
    robustness reports, before Strategy Lab learns from it."""
    from app.config import get_settings

    if entry.get("status") not in ("completed", "rejected"):
        return
    settings = get_settings()
    if not settings.research_robustness_reports_enabled:
        return
    outcome = research_robustness(settings, queue, first=entry.get("id"))
    print("research_robustness " + json.dumps(outcome, default=str, sort_keys=True), flush=True)


def strategy_lab_autopilot(settings, queue: Queue, *, build: bool) -> dict[str, Any]:
    """The research-only autopilot (strategy_lab_autopilot), when enabled."""
    import asyncio

    from app.services.strategy_lab_autopilot import run_autopilot

    if not settings.strategy_lab_autopilot_enabled:
        return {"status": "disabled"}
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return {"status": "unavailable", "reason": "PostgreSQL is required"}
    try:
        services = strategy_lab_services(settings)
        return asyncio.run(run_autopilot(
            settings=settings, queue=queue, repository=services["repository"],
            candidate_repository=services["candidate_repository"],
            capability_center=services["capability_center"], data_check=services["data_check"],
            build=build,
        ))
    except Exception as exc:  # noqa: BLE001
        return {"status": "failed", "reason": f"{type(exc).__name__}: {exc}"[:300]}


def strategy_lab_after_test(queue: Queue, entry: dict[str, Any]) -> None:
    """After a Strategy Lab test: learn from it and, with the autopilot,
    queue the next period of a promising strategy (run this same night)."""
    from app.config import get_settings
    from app.services.research_test_profiles import is_lab_profile

    if not is_lab_profile(entry.get("profile")) or entry.get("status") not in ("completed", "rejected"):
        return
    settings = get_settings()
    outcome = {"learnings": strategy_lab_learn(settings, queue),
               "autopilot": strategy_lab_autopilot(settings, queue, build=False)}
    print("strategy_lab_after_test " + json.dumps(outcome, default=str, sort_keys=True), flush=True)


def run_strategy_lab_discovery(settings, queue: Queue, *, force: bool = False) -> dict[str, Any]:
    import asyncio

    from app.ai.providers import AIProviderClient
    from app.services.research_explain import _record_usage
    from app.services.strategy_lab_discovery import (
        PostgresDiscoveryEvidenceReader,
        run_discovery,
        testable_universe,
    )
    from app.services.strategy_lab_proposals import PostgresStrategyLabRepository

    exchange = settings.market_data_provider.lower()
    try:
        payload = queue.load()
    except (QueueError, OSError):
        payload = None

    async def universe(symbols, timeframes):
        return await testable_universe(
            database_url=settings.database_url, exchange=exchange,
            symbols=symbols, timeframes=timeframes,
        )

    async def record(answer, purpose):
        await _record_usage(settings.database_url, answer, purpose)

    return asyncio.run(
        run_discovery(
            settings=settings,
            repository=PostgresStrategyLabRepository(database_url=settings.database_url),
            reader=PostgresDiscoveryEvidenceReader(database_url=settings.database_url, exchange=exchange),
            providers=AIProviderClient(settings),
            queue_payload=payload,
            trigger="manual" if force else "scheduled",
            universe_loader=universe,
            record_usage=record,
            force=force,
        )
    )


def data_check_for(entry: dict[str, Any], runner: dict[str, Any]) -> dict[str, Any] | None:
    """historical_candles coverage for the entry (research_data_check);
    None where there is no PostgreSQL to check (local runs, tests)."""
    import asyncio

    from app.config import get_settings
    from app.services.research_data_check import check_entry_data
    from app.services.strategy_registry import required_timeframes_for_genome

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return None
    return asyncio.run(
        check_entry_data(
            database_url=settings.database_url,
            exchange=settings.market_data_provider.lower(),
            symbols=list(entry["symbols"]),
            timeframes=required_timeframes_for_genome(_candidate_genome(entry, runner)),
            start=entry["test_period"]["start"],
            end=entry["test_period"]["end"],
        )
    )


def check_profile_timeframe(entry: dict[str, Any], runner: dict[str, Any]) -> None:
    """A profile owns the timeframe: the resolved candidate must have it."""
    if not entry.get("profile"):
        return
    from app.services.research_test_profiles import (
        get_profile,
        is_lab_profile,
        parse_lab_profile_key,
    )

    if is_lab_profile(entry["profile"]):
        expected = parse_lab_profile_key(entry["profile"])["timeframe_minutes"]
        check_lab_symbols(entry)
    else:
        expected = get_profile(entry["profile"])["timeframe_minutes"]
    if runner.get("signal_interval_minutes") != expected:
        raise QueueError(
            f"entry {entry['id']}: candidate signal timeframe "
            f"{runner.get('signal_interval_minutes')} is not profile "
            f"{entry['profile']}'s {expected}"
        )


def check_lab_symbols(entry: dict[str, Any]) -> None:
    """A Strategy Lab entry may only test symbols its proposal names, or
    BTC/USD and ETH/USD (the queue cannot check that without the database)."""
    import asyncio

    from app.config import get_settings
    from app.services.strategy_lab_proposals import PostgresStrategyLabRepository

    settings = get_settings()
    if settings.database_backend.strip().lower() != "postgres" or not settings.database_url:
        return
    proposal_id = entry.get("strategy_lab_proposal_id")
    if not proposal_id:
        raise QueueError(f"entry {entry['id']}: Strategy Lab entry without proposal id")
    proposal = asyncio.run(
        PostgresStrategyLabRepository(database_url=settings.database_url).get(
            proposal_id=proposal_id
        )
    )
    if proposal is None or proposal["status"] != "ready_for_test":
        raise QueueError(f"entry {entry['id']}: Strategy Lab proposal is not ready for test")
    # BTC/USD and ETH/USD are always testable on a lab profile (lab_profile);
    # missing candles are the data check's job, never a reason to guess.
    from app.services.research_test_profiles import STANDARD_TEST_SYMBOLS

    outside = sorted(
        set(entry["symbols"]) - set(proposal.get("symbols") or []) - set(STANDARD_TEST_SYMBOLS)
    )
    if outside:
        raise QueueError(
            f"entry {entry['id']}: {', '.join(outside)} not in the Strategy Lab proposal"
        )


def run_entry(queue: Queue, entry: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    runner = resolve_runner(
        entry["strategy_family"], entry["spec_version"], entry.get("parameter_overrides")
    )
    check_profile_timeframe(entry, runner)
    if is_full_validation(entry) and str(runner.get("candidate_id")) != str(entry.get("candidate_id")):
        # The tested version must resolve to exactly the requested candidate.
        raise QueueError(
            f"entry {entry['id']}: resolves to candidate {runner.get('candidate_id')}, "
            f"not the requested {entry.get('candidate_id')}"
        )
    env = entry_environment(entry, runner)
    # Fail-soft: without the candles for the period there is nothing to
    # validate; record why and let the run continue with the next entry.
    check = data_check_for(entry, runner)
    if check is not None and not check["ok"]:
        print(f"entry={entry['id']} skipped_insufficient_data "
              + "; ".join(check["missing"]), flush=True)
        return queue.update_entry(
            entry["id"],
            {
                "status": "skipped_insufficient_data",
                "finished_at": _now(),
                "error": None,
                "data_check": check,
                "runner": runner,
            },
        )
    run_dir = output_dir / entry["id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    for name in ("validate", "report", "diagnose", "persist", RUN_SUMMARY_NAME):
        (run_dir / f"{name}.json").unlink(missing_ok=True)
    if is_full_validation(entry):
        # The one Test-Robot run that writes the candidate row: no run
        # summary file; its context goes into the candidate's summary.
        env[VALIDATION_CONTEXT_ENV] = json.dumps(entry.get("validation_context") or {}, sort_keys=True)
    else:
        # The runner keeps this entry's validation in the run directory,
        # never on the candidate row (run_breakout_trend_candidates.RUN_SUMMARY_ENV).
        env[RUN_SUMMARY_ENV] = str(run_dir / f"{RUN_SUMMARY_NAME}.json")
    queue.update_entry(
        entry["id"],
        {
            "status": "running",
            "started_at": _now(),
            "run_now_requested_at": None,
            "finished_at": None,
            "error": None,
            "current_step": None,
            "run_environment": {key: env[key] for key in ENV_KEYS if key in env},
            "runner": runner,
            "data_check": check,
        },
    )
    print(f"entry={entry['id']} runner={runner['script']} "
          f"candidate={runner['label']} id={runner['candidate_id']}", flush=True)
    for step, command in step_commands(entry, runner, run_dir):
        queue.update_entry(entry["id"], {"current_step": step})
        log_path = run_dir / f"{step}.log"
        print(f"entry={entry['id']} step={step} log={log_path}", flush=True)
        with log_path.open("w", encoding="utf-8") as log:
            code = subprocess.run(
                command, cwd=BACKEND_DIR, env=env, stdout=log,
                stderr=subprocess.STDOUT, check=False,
            ).returncode
        if code != 0:
            return queue.update_entry(
                entry["id"],
                {
                    "status": "failed",
                    "finished_at": _now(),
                    "error": {"step": step, "returncode": code,
                              "log": str(log_path)},
                },
            )
    changes = outcome_from_outputs(entry, runner, run_dir, costs=_costs())
    changes["current_step"] = None
    if is_full_validation(entry):
        # Not a research step: no Knowledge Bank verdict and no AI change;
        # the operator decides on promotion in Strategy Lab.
        changes["proposed_verdict"] = None
        changes["verdict_not_proposed_reason"] = "full candidate validation"
        return queue.update_entry(entry["id"], changes)
    proposal = ai_proposal_for(entry, runner, changes, run_dir)
    if proposal is not None:
        changes["ai_proposal"] = proposal
    return queue.update_entry(entry["id"], changes)


def cmd_run(args) -> int:
    _check_app_import()
    queue = Queue(args.queue)
    output_dir = Path(args.output_dir)
    signal.signal(signal.SIGTERM, _on_sigterm)
    with _locked(queue.run_lock_path, blocking=False):
        # Holding the run lock, a `running` entry was left by a run that
        # died: fail it closed instead of guessing where it stopped.
        def orphaned(payload):
            for entry in payload["entries"]:
                if entry["status"] == "running":
                    entry.update({
                        "status": "failed",
                        "finished_at": _now(),
                        "error": {"step": entry.get("current_step"),
                                  "reason": "orphaned_running_entry"},
                    })
            resume_interrupted_blocks(payload)
        queue.update(orphaned)
        if not getattr(args, "requested", False) and not args.entry:
            # Strategy Lab: resume interrupted builds and propose new
            # strategies (when enabled and due) before the tests run.
            strategy_lab_maintenance(queue)
        import_approved_proposals(queue)
        # Batches that finished while the AI was off, over budget or failed.
        pending_batch_analyses(queue)
        done = 0
        while args.limit is None or done < args.limit:
            payload = queue.load()
            pending = [
                e for e in payload["entries"]
                if e["status"] == "pending"
                and (not args.entry or e["id"] in args.entry)
                and (not getattr(args, "requested", False)
                     or e.get("run_now_requested_at"))
                # A block waits for every earlier block of its batch.
                and block_is_runnable(payload, e)
            ]
            if not pending:
                break
            entry = pending[0]
            try:
                final = run_entry(queue, entry, output_dir)
            except (Interrupted, KeyboardInterrupt) as exc:
                queue.update_entry(entry["id"], {
                    "status": "failed", "finished_at": _now(),
                    "error": {"reason": "interrupted", "detail": str(exc),
                              "step": entry.get("current_step")},
                })
                raise
            except QueueEntryNotFound:
                # Removed from the Research Hub before it started.
                print(f"entry={entry['id']} removed before it ran", flush=True)
                continue
            except Exception as exc:
                try:
                    final = queue.update_entry(entry["id"], {
                        "status": "failed", "finished_at": _now(),
                        "error": {"reason": type(exc).__name__, "detail": str(exc)},
                    })
                except QueueEntryNotFound:
                    print(f"entry={entry['id']} removed while it ran", flush=True)
                    continue
            done += 1
            if is_batch_entry(final):
                try:
                    batch_analysis_for(queue, final["batch_id"])
                except Exception as exc:  # noqa: BLE001 - the test outcome stands
                    print(f"batch_analysis failed: {type(exc).__name__}: {exc}", flush=True)
            try:
                research_robustness_after_test(queue, final)
            except Exception as exc:  # noqa: BLE001 - the test outcome stands
                print(f"research_robustness_after_test failed: {type(exc).__name__}: {exc}", flush=True)
            try:
                strategy_lab_after_test(queue, final)
            except Exception as exc:  # noqa: BLE001 - the test outcome stands
                print(f"strategy_lab_after_test failed: {type(exc).__name__}: {exc}", flush=True)
            print(f"entry={final['id']} status={final['status']}"
                  + (" proposed_verdict=TESTED_NOT_SUPPORTED"
                     if (final.get("proposed_verdict") or {}).get("status") == "proposed"
                     else ""), flush=True)
    print(f"entries_run={done}")
    return 0


def cmd_discover(args) -> int:
    """Strategy Lab discovery now (with interrupted builds, missing test
    learnings and, when enabled, the research-only autopilot), outside the
    nightly run. --force skips the interval and unchanged-evidence checks;
    the flag, the daily cost cap, the open-proposal cap and the AI budget
    still apply."""
    _check_app_import()
    queue = Queue(args.queue)
    # The discovery timer (00/06/12/18) and a manual run never overlap; a
    # discovery already running makes this one exit as a skip (exit 75).
    with _locked(queue.discover_lock_path, blocking=False):
        outcome = strategy_lab_maintenance(queue, force=args.force)
    discovery = outcome.get("discovery") or {}
    return 1 if discovery.get("status") == "failed" else 0


def cmd_plan(args) -> int:
    _check_app_import()
    payload = Queue(args.queue).load()
    output_dir = Path(args.output_dir)
    plans = []
    for entry in payload["entries"]:
        if entry["status"] != "pending":
            continue
        try:
            runner = resolve_runner(
                entry["strategy_family"], entry["spec_version"], entry.get("parameter_overrides")
            )
            env = entry_environment(entry, runner)
            plans.append({
                "id": entry["id"],
                "runner": runner,
                "environment": {key: env[key] for key in ENV_KEYS if key in env},
                "steps": [
                    " ".join(cmd[1:])
                    for _, cmd in step_commands(entry, runner, output_dir / entry["id"])
                ],
            })
        except QueueError as exc:
            plans.append({"id": entry["id"], "error": str(exc)})
    print(json.dumps({"pending": plans}, indent=2, default=str))
    return 1 if any("error" in item for item in plans) else 0


def cmd_list(args) -> int:
    for entry in Queue(args.queue).load()["entries"]:
        result = entry.get("result") or {}
        verdict = entry.get("proposed_verdict") or {}
        print(
            f"{entry['id']:<32} {entry['status']:<9} "
            + (f"{entry['profile']} step {entry['step']} " if entry.get("profile") else "")
            + f"{entry['strategy_family']} {entry['spec_version']} "
            f"{entry['test_period']['start']}..{entry['test_period']['end']} "
            f"{','.join(entry['symbols'])}"
            + (f" evidence={(result.get('evidence_level') or {}).get('evidence_level')}"
               if result else "")
            + (f" verdict={verdict.get('status')}" if verdict else "")
            + (f" ai_proposal={(entry.get('ai_proposal') or {}).get('status')}"
               if entry.get("ai_proposal") else "")
            + (f" overrides={entry['parameter_overrides']}"
               if entry.get("parameter_overrides") else "")
        )
    return 0


def cmd_add(args) -> int:
    if getattr(args, "profile", None):
        return cmd_add_profile(args)
    missing = [
        flag for flag, value in (
            ("--id", args.id), ("--strategy-family", args.strategy_family),
            ("--spec-version", args.spec_version), ("--start", args.start),
            ("--end", args.end), ("--symbols", args.symbols),
        )
        if not value
    ]
    if missing:
        raise SystemExit(
            "add needs --profile and --symbol, or a free-form entry with "
            + ", ".join(missing)
        )
    entry = validate_entry({
        "id": args.id,
        "strategy_family": args.strategy_family,
        "spec_version": args.spec_version,
        "test_period": {"start": args.start, "end": args.end},
        "symbols": [s.strip() for s in args.symbols.split(",") if s.strip()],
        "status": "pending",
        **({"intelligence_poll_seconds": args.intelligence_poll_seconds}
           if args.intelligence_poll_seconds else {}),
        **({"diagnose_days": args.diagnose_days} if args.diagnose_days else {}),
        "added_at": _now(),
    })
    resolve_runner(entry["strategy_family"], entry["spec_version"])

    def mutate(payload):
        if any(e["id"] == entry["id"] for e in payload["entries"]):
            raise SystemExit(f"entry {entry['id']} already exists")
        payload["entries"].append(entry)

    Queue(args.queue).update(mutate)
    print(f"added {entry['id']}")
    return 0


def cmd_add_profile(args) -> int:
    """A validation batch of a research profile (every block, generation 0):
    the profile owns timeframe, blocks and cadence
    (app.services.research_test_profiles)."""
    from app.services.research_test_profiles import (
        ResearchProfileError,
        validation_batch_entries,
    )

    if not args.symbol:
        raise SystemExit("add --profile needs --symbol, e.g. BTC/USD")

    def mutate(payload):
        # Research Validation v2: every block of the profile, generation 0.
        entries = validation_batch_entries(
            args.profile,
            symbol=args.symbol,
            existing_ids={e["id"] for e in payload["entries"]},
        )
        resolve_runner(entries[0]["strategy_family"], entries[0]["spec_version"])
        for entry in entries:
            entry["added_at"] = _now()
            entry["added_by"] = "operator-cli"
        payload["entries"].extend(entries)
        return entries[0]["batch_id"]

    try:
        entry_id = Queue(args.queue).update(mutate)
    except ResearchProfileError as exc:
        raise SystemExit(str(exc)) from exc
    print(f"added {entry_id}")
    return 0


def cmd_remove(args) -> int:
    """Remove a pending, failed or skipped_insufficient_data entry (as the
    Research Hub's "Ta bort"); running, completed and rejected entries stay."""
    from app.services.research_hub_queue import HubQueueConflict, remove_job

    try:
        removed = remove_job(Queue(args.queue), args.id)
    except (HubQueueConflict, QueueEntryNotFound) as exc:
        raise SystemExit(str(exc)) from exc
    print(f"removed {removed['id']} ({removed['status']})")
    return 0


def cmd_reset(args) -> int:
    """Put a failed entry, or one skipped for missing data, back to pending
    (as the Research Hub's "Kör igen"). Completed and rejected entries stay
    as they are: rerunning a finished test is a new entry."""
    from app.services.research_hub_queue import HubQueueConflict, reset_job

    try:
        reset_job(Queue(args.queue), args.id)
    except (HubQueueConflict, QueueEntryNotFound) as exc:
        raise SystemExit(str(exc)) from exc
    print(f"reset {args.id}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Research Test-Robot: run queued frozen research strategies "
            "through validate/report/diagnose/persist. Research-only; zero "
            "PAPER/LIVE authority; verdicts need apply_research_verdict.py."
        )
    )
    parser.add_argument("--queue", default=DEFAULT_QUEUE)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run pending entries in queue order.")
    run.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    run.add_argument("--limit", type=int, help="At most this many entries.")
    run.add_argument("--entry", action="append", help="Only these entry ids.")
    run.add_argument(
        "--requested", action="store_true",
        help="Only entries the Research Hub asked to run now (\"Kör nu\").",
    )
    plan = sub.add_parser("plan", help="Show what run would do; runs nothing.")
    plan.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    sub.add_parser("list", help="One line per queue entry.")
    discover = sub.add_parser(
        "discover",
        help="Strategy Lab: resume interrupted builds and propose new "
        "strategies (needs STRATEGY_LAB_DISCOVERY_ENABLED).",
    )
    discover.add_argument("--force", action="store_true",
                          help="Ignore the interval and unchanged-evidence checks.")
    add = sub.add_parser(
        "add",
        help="Append a pending entry: a profile test (--profile --symbol) "
        "or a free-form operator entry.",
    )
    add.add_argument("--profile", help="Research profile, e.g. breakout-trend-v2.")
    add.add_argument("--symbol", help="With --profile: one symbol, e.g. BTC/USD.")
    add.add_argument("--id")
    add.add_argument("--strategy-family")
    add.add_argument("--spec-version")
    add.add_argument("--start")
    add.add_argument("--end")
    add.add_argument("--symbols", help="e.g. BTC/USD,ETH/USD")
    add.add_argument("--intelligence-poll-seconds", type=int)
    add.add_argument("--diagnose-days", type=int)
    reset = sub.add_parser(
        "reset", help="Set a failed or skipped_insufficient_data entry back to pending."
    )
    reset.add_argument("id")
    remove = sub.add_parser(
        "remove", help="Remove a pending, failed or skipped_insufficient_data entry."
    )
    remove.add_argument("id")
    args = parser.parse_args()
    handlers = {"run": cmd_run, "plan": cmd_plan, "list": cmd_list,
                "discover": cmd_discover,
                "add": cmd_add, "reset": cmd_reset, "remove": cmd_remove}
    try:
        raise SystemExit(handlers[args.command](args))
    except QueueError as exc:
        raise SystemExit(f"queue error: {exc}") from exc


if __name__ == "__main__":
    main()
