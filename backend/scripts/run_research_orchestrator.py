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
  else the signal timeframe (first entry rule) x 60, never below 900, so
  3600 for a 1h strategy. ``NEWS_CACHE_TTL_SECONDS`` is raised to at least
  that value because settings require it;
- ``PYTHONPATH``: this checkout's ``backend/``.

AI proposals (Research Hub). When an entry is rejected or makes no trades,
the robot asks the ``research_proposal`` AI role (DeepSeek) for one
allow-listed parameter change and stores it in the entry (``ai_proposal``)
and in ``research_ai_proposals``. It never acts on it: only a proposal the
operator approved in the Research Hub becomes, at the start of the next
``run``, a new pending entry with ``parameter_overrides`` on the next unused
period of the same length (``RESEARCH_PARAMETER_OVERRIDES`` makes the runner
build a derived candidate; the frozen spec is unchanged). The nightly
``tradingcenter-research-orchestrator.timer`` runs ``run`` at 02:00.

Everything else comes from the caller's environment
(``set -a; source /etc/tradingcenter/.env; set +a``). Run it from a research
clone, never from the deploy checkout ``/opt/tradingcenter/app``.

    $PY scripts/run_research_orchestrator.py add --id bt2-a-2020-2021 \\
        --strategy-family breakout-trend-v2-1h --spec-version v2 \\
        --start 2020-01-01 --end 2021-12-31 --symbols BTC/USD
    $PY scripts/run_research_orchestrator.py plan
    $PY scripts/run_research_orchestrator.py run
    $PY scripts/run_research_orchestrator.py list
"""

from __future__ import annotations

import argparse
import fcntl
import importlib.util
import json
import os
import re
import signal
import subprocess
import sys
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterator

BACKEND_DIR = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = BACKEND_DIR / "scripts"
QUEUE_VERSION = "research-orchestrator-queue-v1"
DEFAULT_QUEUE = "/var/lib/tradingcenter/research-orchestrator/queue.json"
DEFAULT_OUTPUT_DIR = "/var/lib/tradingcenter/research-orchestrator/runs"

STATUSES = ("pending", "running", "completed", "rejected", "failed")
# The step 5b runner scripts and their spec-version prefixes. Only these
# are run; each exposes create/validate/report/diagnose/persist with --spec.
RUNNER_SCRIPTS = (
    ("run_breakout_trend_candidates.py", "breakout-trend-candidates"),
    ("run_breakout_trend_v2_candidates.py", "breakout-trend-v2-candidates"),
    ("run_trend_following_candidates.py", "trend-following-candidates"),
    ("run_mean_reversion_candidates.py", "mean-reversion-candidates"),
    ("run_liquidity_sweep_candidates.py", "liquidity-sweep-candidates"),
)
STEPS = ("create", "validate", "report", "diagnose", "persist")
_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{0,79}$")
_SYMBOL = re.compile(r"^[A-Z0-9]+/[A-Z0-9]+$")


class QueueError(ValueError):
    """The strategy queue is malformed; nothing is run."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _day(value: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(value))
    except ValueError as exc:
        raise QueueError(f"{field} must be YYYY-MM-DD, got {value!r}") from exc


def validate_entry(entry: Any) -> dict[str, Any]:
    if not isinstance(entry, dict):
        raise QueueError("every queue entry must be an object")
    entry_id = entry.get("id")
    if not isinstance(entry_id, str) or not _ID.match(entry_id):
        raise QueueError(
            f"entry id {entry_id!r} must be lower-case letters, digits, "
            "'.', '_' or '-' (at most 80)"
        )
    for key in ("strategy_family", "spec_version"):
        if not isinstance(entry.get(key), str) or not entry[key].strip():
            raise QueueError(f"entry {entry_id}: {key} is required")
    period = entry.get("test_period")
    if not isinstance(period, dict):
        raise QueueError(f"entry {entry_id}: test_period is required")
    start = _day(period.get("start"), f"{entry_id}.test_period.start")
    end = _day(period.get("end"), f"{entry_id}.test_period.end")
    if end <= start:
        raise QueueError(f"entry {entry_id}: test_period end <= start")
    symbols = entry.get("symbols")
    if (
        not isinstance(symbols, list)
        or not symbols
        or not all(isinstance(s, str) and _SYMBOL.match(s) for s in symbols)
        or len(set(symbols)) != len(symbols)
    ):
        raise QueueError(
            f"entry {entry_id}: symbols must be distinct pairs like BTC/USD"
        )
    if entry.get("status") not in STATUSES:
        raise QueueError(
            f"entry {entry_id}: status must be one of {', '.join(STATUSES)}"
        )
    if entry.get("parameter_overrides") is not None:
        from app.services.research_parameter_overrides import (
            ParameterOverrideError,
            normalize_overrides,
        )

        try:
            normalize_overrides(entry["parameter_overrides"])
        except ParameterOverrideError as exc:
            raise QueueError(f"entry {entry_id}: {exc}") from exc
    for key in ("parent_id", "proposal_id"):
        if entry.get(key) is not None and not isinstance(entry[key], str):
            raise QueueError(f"entry {entry_id}: {key} must be a string")
    if entry.get("ai_proposal") is not None and not isinstance(entry["ai_proposal"], dict):
        raise QueueError(f"entry {entry_id}: ai_proposal must be an object")
    for key, minimum in (("intelligence_poll_seconds", 60), ("diagnose_days", 1)):
        value = entry.get(key)
        if value is not None and (
            isinstance(value, bool) or not isinstance(value, int)
            or value < minimum
        ):
            raise QueueError(f"entry {entry_id}: {key} must be an integer >= {minimum}")
    return entry


def validate_queue(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict) or payload.get("version") != QUEUE_VERSION:
        raise QueueError(f"queue must be an object with version {QUEUE_VERSION}")
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise QueueError("queue entries must be a list")
    seen: set[str] = set()
    for entry in entries:
        validate_entry(entry)
        if entry["id"] in seen:
            raise QueueError(f"duplicate entry id {entry['id']}")
        seen.add(entry["id"])
    return payload


@contextmanager
def _locked(path: Path, *, blocking: bool = True) -> Iterator[None]:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+") as handle:
        flags = fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB)
        try:
            fcntl.flock(handle, flags)
        except BlockingIOError as exc:
            raise SystemExit(
                f"another orchestrator holds {path}; not starting a second run"
            ) from exc
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class Queue:
    """The JSON strategy queue. Every change is a locked read-modify-write,
    so ``add`` and an operator's ``reset`` are safe while a run is active."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.lock_path = self.path.with_name(self.path.name + ".lock")
        self.run_lock_path = self.path.with_name(self.path.name + ".run.lock")

    def _read(self) -> dict[str, Any]:
        if not self.path.exists():
            return {"version": QUEUE_VERSION, "entries": []}
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise QueueError(f"{self.path} is not valid JSON: {exc}") from exc
        return validate_queue(payload)

    def _write(self, payload: dict[str, Any]) -> None:
        validate_queue(payload)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(payload, indent=2, sort_keys=False, default=str) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    def load(self) -> dict[str, Any]:
        with _locked(self.lock_path):
            return self._read()

    def update(self, mutate) -> dict[str, Any]:
        with _locked(self.lock_path):
            payload = self._read()
            result = mutate(payload)
            self._write(payload)
            return result

    def update_entry(self, entry_id: str, changes: dict[str, Any]) -> dict[str, Any]:
        def mutate(payload: dict[str, Any]) -> dict[str, Any]:
            entry = find_entry(payload, entry_id)
            entry.update(changes)
            return dict(entry)

        return self.update(mutate)


def find_entry(payload: dict[str, Any], entry_id: str) -> dict[str, Any]:
    for entry in payload["entries"]:
        if entry["id"] == entry_id:
            return entry
    raise SystemExit(f"no queue entry {entry_id}")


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
    """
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
    rules = candidate["genome"].get("rule_spec", {}).get("entry_rules") or []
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
    env.update(
        {
            "RESEARCH_VALIDATION_START_DATE": entry["test_period"]["start"],
            "RESEARCH_VALIDATION_END_DATE": entry["test_period"]["end"],
            "MARKET_DATA_SYMBOLS": ",".join(entry["symbols"]),
            "INTELLIGENCE_POLL_SECONDS": str(poll),
            "NEWS_CACHE_TTL_SECONDS": str(max(news_ttl, poll)),
            "PYTHONPATH": os.pathsep.join(path),
        }
    )
    # Only an entry with approved overrides passes them to the runner; never
    # inherit them from the caller's environment.
    env.pop(OVERRIDES_ENV, None)
    if entry.get("parameter_overrides"):
        env[OVERRIDES_ENV] = json.dumps(entry["parameter_overrides"], sort_keys=True)
    return env


OVERRIDES_ENV = "RESEARCH_PARAMETER_OVERRIDES"
ENV_KEYS = (
    OVERRIDES_ENV,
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
                "max_window_drawdown_pct", "exit_reasons",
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
        "all_rules_pass_count": {
            item["symbol"]: item.get("all_rules_pass_count")
            for item in diagnosis.get("rule_pass_rates") or []
            if item.get("symbol") in entry["symbols"]
        },
        "experiments": experiments,
        "run_dir": str(run_dir),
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

    settings = get_settings()
    return {
        "fee_bps_per_side": float(settings.paper_fee_bps),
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
    for candidate in module.build_candidates(runner["spec_version"]):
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
            if any(e.get("proposal_id") == str(proposal["id"]) for e in payload["entries"]):
                return next(e["id"] for e in payload["entries"] if e.get("proposal_id") == str(proposal["id"]))
            entry = rerun_entry(
                proposal,
                existing_ids={e["id"] for e in payload["entries"]},
                today=today or datetime.now(timezone.utc).date(),
            )
            entry["added_at"] = _now()
            validate_entry(entry)
            resolve_runner(entry["strategy_family"], entry["spec_version"], entry["parameter_overrides"])
            payload["entries"].append(entry)
            return entry["id"]

        try:
            entry_id = queue.update(mutate)
        except (QueueError, ValueError) as exc:
            print(f"proposal={proposal['id']} not queued: {exc}", flush=True)
            continue
        asyncio.run(repository.mark_queued(proposal_id=proposal["id"], rerun_entry_id=entry_id))
        added.append(entry_id)
        print(f"proposal={proposal['id']} queued entry={entry_id}", flush=True)
    return added


def run_entry(queue: Queue, entry: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    runner = resolve_runner(
        entry["strategy_family"], entry["spec_version"], entry.get("parameter_overrides")
    )
    env = entry_environment(entry, runner)
    run_dir = output_dir / entry["id"]
    run_dir.mkdir(parents=True, exist_ok=True)
    for name in ("validate", "report", "diagnose", "persist"):
        (run_dir / f"{name}.json").unlink(missing_ok=True)
    queue.update_entry(
        entry["id"],
        {
            "status": "running",
            "started_at": _now(),
            "finished_at": None,
            "error": None,
            "current_step": None,
            "run_environment": {key: env[key] for key in ENV_KEYS if key in env},
            "runner": runner,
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
        queue.update(orphaned)
        import_approved_proposals(queue)
        done = 0
        while args.limit is None or done < args.limit:
            payload = queue.load()
            pending = [
                e for e in payload["entries"]
                if e["status"] == "pending"
                and (not args.entry or e["id"] in args.entry)
            ]
            if not pending:
                break
            entry = pending[0]
            try:
                final = run_entry(queue, entry, output_dir)
            except (Interrupted, KeyboardInterrupt) as exc:
                queue.update_entry(entry["id"], {
                    "status": "failed", "finished_at": _now(),
                    "error": {"reason": "interrupted", "detail": str(exc)},
                })
                raise
            except Exception as exc:
                final = queue.update_entry(entry["id"], {
                    "status": "failed", "finished_at": _now(),
                    "error": {"reason": type(exc).__name__, "detail": str(exc)},
                })
            done += 1
            print(f"entry={final['id']} status={final['status']}"
                  + (" proposed_verdict=TESTED_NOT_SUPPORTED"
                     if (final.get("proposed_verdict") or {}).get("status") == "proposed"
                     else ""), flush=True)
    print(f"entries_run={done}")
    return 0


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
            f"{entry['strategy_family']} {entry['spec_version']} "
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


def cmd_reset(args) -> int:
    """Put a failed entry back to pending. Completed and rejected entries
    stay as they are: rerunning a finished test is a new entry."""

    def mutate(payload):
        entry = find_entry(payload, args.id)
        if entry["status"] != "failed":
            raise SystemExit(
                f"entry {args.id} is {entry['status']}; only failed entries reset"
            )
        entry.update({"status": "pending", "reset_at": _now()})

    Queue(args.queue).update(mutate)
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
    plan = sub.add_parser("plan", help="Show what run would do; runs nothing.")
    plan.add_argument("--output-dir", default=DEFAULT_OUTPUT_DIR)
    sub.add_parser("list", help="One line per queue entry.")
    add = sub.add_parser("add", help="Append a pending entry.")
    add.add_argument("--id", required=True)
    add.add_argument("--strategy-family", required=True)
    add.add_argument("--spec-version", required=True)
    add.add_argument("--start", required=True)
    add.add_argument("--end", required=True)
    add.add_argument("--symbols", required=True, help="e.g. BTC/USD,ETH/USD")
    add.add_argument("--intelligence-poll-seconds", type=int)
    add.add_argument("--diagnose-days", type=int)
    reset = sub.add_parser("reset", help="Set a failed entry back to pending.")
    reset.add_argument("id")
    args = parser.parse_args()
    handlers = {"run": cmd_run, "plan": cmd_plan, "list": cmd_list,
                "add": cmd_add, "reset": cmd_reset}
    try:
        raise SystemExit(handlers[args.command](args))
    except QueueError as exc:
        raise SystemExit(f"queue error: {exc}") from exc


if __name__ == "__main__":
    main()
