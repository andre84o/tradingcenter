"""Research Test-Robot: queue, runner resolution, outcomes and verdict approval."""

import asyncio
import importlib.util
import json
from argparse import Namespace
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.knowledge_bank import TESTED_NOT_SUPPORTED
from app.services.knowledge_operator_verdict import (
    VerdictEvidenceError,
    build_experiment_verdict_item,
)

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orchestrator = _load("run_research_orchestrator")
apply_verdict = _load("apply_research_verdict")
step5b = _load("run_breakout_trend_candidates")

BT2_A = "6fce62c9-ee5f-5e3d-8d2e-d82b553aaf19"


@pytest.fixture(autouse=True)
def _no_real_ai_calls(monkeypatch):
    """A rejected entry asks for an AI proposal; tests never reach a provider."""
    import app.ai.providers as providers

    class _NoProvider:
        def __init__(self, settings):
            pass

        async def call(self, **kwargs):
            raise providers.ProviderCallError("no AI provider in tests")

    monkeypatch.setattr(providers, "AIProviderClient", _NoProvider)


def _entry(**changes):
    entry = {
        "id": "bt2-a-2020-2021",
        "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2",
        "test_period": {"start": "2020-01-01", "end": "2021-12-31"},
        "symbols": ["BTC/USD"],
        "status": "pending",
    }
    entry.update(changes)
    return entry


def _queue(tmp_path, *entries):
    path = tmp_path / "queue.json"
    path.write_text(json.dumps({
        "version": orchestrator.QUEUE_VERSION,
        "entries": list(entries),
    }))
    return orchestrator.Queue(path)


def test_example_queue_is_valid_and_resolves_breakout_trend_v2():
    payload = json.loads(
        (SCRIPTS / "research_orchestrator_queue.example.json").read_text()
    )
    orchestrator.validate_queue(payload)
    entry = payload["entries"][0]
    runner = orchestrator.resolve_runner(
        entry["strategy_family"], entry["spec_version"]
    )
    assert runner["script"] == "run_breakout_trend_v2_candidates.py"
    assert runner["label"] == "A"
    assert runner["candidate_id"] == BT2_A


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "Upper Case"},
        {"spec_version": ""},
        {"test_period": {"start": "2021-12-31", "end": "2020-01-01"}},
        {"test_period": {"start": "2020/01/01", "end": "2021-12-31"}},
        {"symbols": []},
        {"symbols": ["btc-usd"]},
        {"symbols": ["BTC/USD", "BTC/USD"]},
        {"status": "done"},
        {"intelligence_poll_seconds": 30},
    ],
)
def test_malformed_entries_fail_closed(changes):
    with pytest.raises(orchestrator.QueueError):
        orchestrator.validate_entry(_entry(**changes))


def test_duplicate_ids_and_unknown_runner_fail_closed():
    with pytest.raises(orchestrator.QueueError, match="duplicate"):
        orchestrator.validate_queue({
            "version": orchestrator.QUEUE_VERSION,
            "entries": [_entry(), _entry()],
        })
    with pytest.raises(orchestrator.QueueError, match="no runner"):
        orchestrator.resolve_runner("breakout-trend-v2-1h", "v9")
    with pytest.raises(orchestrator.QueueError, match="no runner"):
        orchestrator.resolve_runner("unknown-family", "v2")


def test_environment_sets_period_symbols_and_1h_poll():
    entry = _entry(symbols=["BTC/USD", "ETH/USD"])
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    env = orchestrator.entry_environment(entry, runner, base={"KEEP": "1"})
    assert env["KEEP"] == "1"
    assert env["RESEARCH_VALIDATION_START_DATE"] == "2020-01-01"
    assert env["RESEARCH_VALIDATION_END_DATE"] == "2021-12-31"
    assert env["MARKET_DATA_SYMBOLS"] == "BTC/USD,ETH/USD"
    assert env["INTELLIGENCE_POLL_SECONDS"] == "3600"
    assert int(env["NEWS_CACHE_TTL_SECONDS"]) >= 3600
    assert env["PYTHONPATH"].split(":")[0] == str(orchestrator.BACKEND_DIR)


def test_poll_seconds_keep_runtime_default_for_short_cadence_and_reject_too_low():
    runner = orchestrator.resolve_runner("mean-reversion-15m", "v1")
    assert runner["evaluation_interval_minutes"] == 15
    assert orchestrator.poll_seconds_for(_entry(), runner) == 900
    # A 60m signal with a 15-minute research cadence field keeps 900.
    v6 = orchestrator.resolve_runner("mean-reversion-60m", "v6")
    assert orchestrator.poll_seconds_for(_entry(), v6) == 900
    with pytest.raises(orchestrator.QueueError, match="below"):
        orchestrator.poll_seconds_for(_entry(intelligence_poll_seconds=600), v6)
    bt2 = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    assert bt2["evaluation_interval_minutes"] is None
    assert bt2["signal_interval_minutes"] == 60
    # Without the field an explicit 900 reproduces the 15-minute manual runs.
    assert orchestrator.poll_seconds_for(
        _entry(intelligence_poll_seconds=900), bt2
    ) == 900
    env = orchestrator.entry_environment(
        _entry(intelligence_poll_seconds=14400), bt2,
        base={"NEWS_CACHE_TTL_SECONDS": "3600"},
    )
    assert env["INTELLIGENCE_POLL_SECONDS"] == "14400"
    assert env["NEWS_CACHE_TTL_SECONDS"] == "14400"


def test_step_commands_run_the_chain_with_diagnosis_into_persist(tmp_path):
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    steps = orchestrator.step_commands(_entry(diagnose_days=30), runner, tmp_path)
    assert [name for name, _ in steps] == list(orchestrator.STEPS)
    commands = dict(steps)
    assert commands["create"][-1] == "--apply"
    assert ["--spec", "v2"] == commands["validate"][3:5]
    assert commands["diagnose"][-2:] == ["--days", "30"]
    persist = commands["persist"]
    assert persist[persist.index("--diagnosis-file") + 1] == str(
        tmp_path / "diagnose.json"
    )


def _write_outputs(run_dir, *, status="rejected", level="REJECTED",
                   symbols=("BTC/USD",)):
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "validate.json").write_text(json.dumps({"validated": [{
        "id": BT2_A, "status": status,
        "rejection_reason": "insufficient_trades",
        "checkpoint_fingerprint": "fp",
    }]}))
    (run_dir / "report.json").write_text(json.dumps({"candidates": [{
        "evidence_level": {"evidence_level": level, "reason": "no_trades"},
        "per_symbol": {s: {"trade_count": 0, "window_count": 5} for s in symbols},
    }]}))
    (run_dir / "diagnose.json").write_text(json.dumps({
        "trade_diagnosis": [],
        "rule_pass_rates": [{"label": "A", "symbol": "BTC/USD",
                             "all_rules_pass_count": 2}],
    }))
    (run_dir / "persist.json").write_text(json.dumps({"persisted": [
        {"label": "A", "symbol": s, "experiment_id": f"exp-{s}"}
        for s in symbols
    ]}))


def test_rejection_proposes_but_never_applies_a_verdict(tmp_path):
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    _write_outputs(tmp_path)
    changes = orchestrator.outcome_from_outputs(_entry(), runner, tmp_path)
    assert changes["status"] == "rejected"
    assert changes["result"]["all_rules_pass_count"] == {"BTC/USD": 2}
    proposal = changes["proposed_verdict"]
    assert proposal["status"] == "proposed"
    assert proposal["evidence_state"] == TESTED_NOT_SUPPORTED
    assert proposal["experiment_ids"] == ["exp-BTC/USD"]
    assert proposal["timeframe"] == "60m"
    assert proposal["verdict_code"] == (
        "BREAKOUT_TREND_V2_1H_V2_2020_01_01_2021_12_31_NO_EDGE"
    )


def test_outcome_records_window_capital_and_money_metrics(tmp_path, monkeypatch):
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    _write_outputs(tmp_path)
    report = json.loads((tmp_path / "report.json").read_text())
    report["candidates"][0]["per_symbol"]["BTC/USD"].update(
        {"fees_and_slippage_usd": 4.5, "gross_pnl_usd": 4.9, "wins": 8, "losses": 7}
    )
    (tmp_path / "report.json").write_text(json.dumps(report))
    monkeypatch.setattr(orchestrator, "_window_test_days", lambda entry=None: 90)
    result = orchestrator.outcome_from_outputs(_entry(), runner, tmp_path)["result"]
    assert result["window_capital_usd"] == "100"
    assert result["window_test_days"] == 90
    metrics = result["per_symbol"]["BTC/USD"]
    assert metrics["fees_and_slippage_usd"] == 4.5 and metrics["wins"] == 8


def test_no_proposal_for_positive_evidence_or_validated_candidate(tmp_path):
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    _write_outputs(tmp_path, level="EXPLORATORY_SIGNAL")
    changes = orchestrator.outcome_from_outputs(_entry(), runner, tmp_path)
    assert changes["status"] == "rejected"
    assert changes["proposed_verdict"] is None
    assert "EXPLORATORY_SIGNAL" in changes["verdict_not_proposed_reason"]
    _write_outputs(tmp_path, status="validated", level="EXPLORATORY_SIGNAL")
    changes = orchestrator.outcome_from_outputs(_entry(), runner, tmp_path)
    assert changes["status"] == "completed"
    assert "proposed_verdict" not in changes
    # A symbol without an experiment blocks the proposal.
    _write_outputs(tmp_path)
    changes = orchestrator.outcome_from_outputs(
        _entry(symbols=["BTC/USD", "ETH/USD"]), runner, tmp_path
    )
    assert changes["proposed_verdict"] is None
    assert "ETH/USD" in changes["verdict_not_proposed_reason"]


def _fake_subprocess(monkeypatch, *, fail_step=None):
    calls = []

    def run(command, cwd, env, stdout, stderr, check):
        step = command[2]
        calls.append((step, env["INTELLIGENCE_POLL_SECONDS"]))
        if step == fail_step:
            return SimpleNamespace(returncode=3)
        if step == "persist":
            run_dir = Path(command[command.index("--output") + 1]).parent
            _write_outputs(run_dir)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(orchestrator.subprocess, "run", run)
    monkeypatch.setattr(orchestrator, "_costs", lambda: {"fee_bps_per_side": 10.0})
    return calls


def test_run_processes_pending_entries_and_records_outcome(tmp_path, monkeypatch):
    calls = _fake_subprocess(monkeypatch)
    queue = _queue(tmp_path, _entry(), _entry(id="done", status="completed"))
    args = Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                     limit=None, entry=None)
    assert orchestrator.cmd_run(args) == 0
    assert [step for step, _ in calls] == list(orchestrator.STEPS)
    assert {poll for _, poll in calls} == {"3600"}
    entries = {e["id"]: e for e in queue.load()["entries"]}
    assert entries["done"]["status"] == "completed"
    entry = entries["bt2-a-2020-2021"]
    assert entry["status"] == "rejected"
    assert entry["run_environment"]["MARKET_DATA_SYMBOLS"] == "BTC/USD"
    assert entry["proposed_verdict"]["status"] == "proposed"
    assert entry["proposed_verdict"]["costs"] == {"fee_bps_per_side": 10.0}


def test_every_step_gets_the_entrys_own_run_summary_file(tmp_path, monkeypatch):
    # The runner keeps the entry's validation in the run directory, never on
    # the candidate row; a stale file and an inherited value are not used.
    seen = []

    def run(command, cwd, env, stdout, stderr, check):
        seen.append((command[2], env.get(orchestrator.RUN_SUMMARY_ENV)))
        if command[2] == "persist":
            _write_outputs(Path(command[command.index("--output") + 1]).parent)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(orchestrator.subprocess, "run", run)
    monkeypatch.setattr(orchestrator, "_costs", lambda: {"fee_bps_per_side": 10.0})
    monkeypatch.setenv(orchestrator.RUN_SUMMARY_ENV, "/elsewhere/summary.json")
    queue = _queue(tmp_path, _entry())
    stale = tmp_path / "runs" / "bt2-a-2020-2021" / "validation_summary.json"
    stale.parent.mkdir(parents=True)
    stale.write_text("{}", encoding="utf-8")
    orchestrator.cmd_run(Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                   limit=None, entry=None))
    assert {path for _, path in seen} == {str(stale)}
    assert not stale.exists()
    env = orchestrator.entry_environment(_entry(), {"signal_interval_minutes": 60})
    assert orchestrator.RUN_SUMMARY_ENV not in env


def test_failed_step_marks_entry_failed_and_reset_requeues(tmp_path, monkeypatch):
    calls = _fake_subprocess(monkeypatch, fail_step="validate")
    queue = _queue(tmp_path, _entry())
    args = Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                     limit=None, entry=None)
    orchestrator.cmd_run(args)
    assert [step for step, _ in calls] == ["create", "validate"]
    entry = queue.load()["entries"][0]
    assert entry["status"] == "failed"
    assert entry["error"]["step"] == "validate"
    orchestrator.cmd_reset(Namespace(queue=str(queue.path), id=entry["id"]))
    assert queue.load()["entries"][0]["status"] == "pending"
    queue.update_entry(entry["id"], {"status": "rejected"})
    with pytest.raises(SystemExit):
        orchestrator.cmd_reset(Namespace(queue=str(queue.path), id=entry["id"]))


def test_orphaned_running_entry_fails_closed(tmp_path, monkeypatch):
    calls = _fake_subprocess(monkeypatch)
    queue = _queue(tmp_path, _entry(status="running"))
    orchestrator.cmd_run(Namespace(queue=str(queue.path),
                                   output_dir=str(tmp_path / "runs"),
                                   limit=None, entry=None))
    assert calls == []
    entry = queue.load()["entries"][0]
    assert entry["status"] == "failed"
    assert entry["error"]["reason"] == "orphaned_running_entry"


def test_add_appends_pending_entry_once(tmp_path):
    path = tmp_path / "queue.json"
    args = Namespace(
        queue=str(path), id="bt2-b", strategy_family="breakout-trend-v2-1h-adx",
        spec_version="v2", start="2020-01-01", end="2021-12-31",
        symbols="BTC/USD,ETH/USD", intelligence_poll_seconds=None,
        diagnose_days=None,
    )
    orchestrator.cmd_add(args)
    entry = orchestrator.Queue(path).load()["entries"][0]
    assert entry["status"] == "pending"
    assert entry["symbols"] == ["BTC/USD", "ETH/USD"]
    with pytest.raises(SystemExit):
        orchestrator.cmd_add(args)


def test_persist_diagnosis_summary_filters_candidate_and_symbol(tmp_path):
    diagnosis = {
        "trade_diagnosis": [
            {"label": "A", "symbol": "BTC/USD", "exit_reasons": {"stop": 3}},
            {"label": "B", "symbol": "BTC/USD"},
            {"label": "A", "symbol": "ETH/USD"},
        ],
        "rule_pass_rates": [
            {"label": "A", "symbol": "BTC/USD", "rule_pass_rate": {"x": 0.5}},
        ],
        "no_history": [{"symbol": "BTC/USD", "status": "no_history"}],
    }
    summary = step5b.diagnosis_summary(diagnosis, label="A", symbol="BTC/USD")
    assert summary["version"] == step5b.DIAGNOSIS_SUMMARY_VERSION
    assert summary["trade_diagnosis"] == [diagnosis["trade_diagnosis"][0]]
    assert summary["rule_pass_rates"] == diagnosis["rule_pass_rates"]
    assert summary["no_history"] == diagnosis["no_history"]
    assert step5b.load_diagnosis(None) is None
    path = tmp_path / "d.json"
    path.write_text(json.dumps(diagnosis))
    assert step5b.load_diagnosis(str(path)) == diagnosis
    path.write_text("[]")
    with pytest.raises(SystemExit):
        step5b.load_diagnosis(str(path))
    with pytest.raises(SystemExit):
        step5b.load_diagnosis(str(tmp_path / "missing.json"))


def _experiment(symbol="BTC/USD", **changes):
    experiment = {
        "id": f"00000000-0000-0000-0000-00000000000{len(symbol)}",
        "candidate_id": BT2_A,
        "status": "completed",
        "symbol": symbol,
        "evaluation_start": datetime(2020, 1, 1, tzinfo=timezone.utc),
        "evaluation_end": datetime(2021, 12, 31, tzinfo=timezone.utc),
        "config_snapshot": {"experiment_fingerprint": "e",
                            "validation_fingerprint": "v"},
        "summary": {
            "evidence_level": "REJECTED",
            "window_count": 5,
            "strategy": {"trade_count": 0, "mean_return_pct": None},
        },
    }
    experiment.update(changes)
    return experiment


def _rejected_entry():
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    entry = _entry(status="rejected")
    entry["proposed_verdict"] = {
        "status": "proposed",
        "verdict_code": "BT2_NO_EDGE",
        "candidate_id": runner["candidate_id"],
        "experiment_ids": [_experiment()["id"]],
        "timeframe": "60m",
        "reason": "no_trades",
        "rejection_reason": "insufficient_trades",
        "costs": {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0},
        "proposed_at": "2026-10-20T22:00:00+00:00",
        "proposed_by": "research-orchestrator",
    }
    return entry


def test_experiment_verdict_item_is_scoped_and_deterministic():
    entry = _rejected_entry()
    kwargs = dict(
        verdict_code="BT2_NO_EDGE",
        verdict=apply_verdict.verdict_definition(entry),
        candidate_id=BT2_A,
        version="breakout-trend-v2-candidates-v2",
        timeframe="60m",
        experiments=[_experiment()],
    )
    item = build_experiment_verdict_item(**kwargs)
    assert item == build_experiment_verdict_item(**kwargs)
    assert item["evidence_state"] == TESTED_NOT_SUPPORTED
    assert item["subject_key"] == "strategy_family:breakout-trend-v2-1h"
    assert item["scope"]["symbols"] == ["BTC/USD"]
    assert item["scope"]["costs"]["fee_bps_per_side"] == 10.0
    assert item["provenance"]["queue_entry_id"] == entry["id"]
    assert item["provenance"]["decided_by"] == "operator"
    assert item["provenance"]["promotion_allowed"] is False
    assert item["evidence_period_start"].year == 2020


@pytest.mark.parametrize(
    "experiments",
    [
        [],
        [None],
        [_experiment(status="running")],
        [_experiment(candidate_id="other")],
        [_experiment(summary={"evidence_level": "EXPLORATORY_SIGNAL"})],
        [_experiment(), _experiment()],
    ],
)
def test_experiment_verdict_fails_closed(experiments):
    with pytest.raises(VerdictEvidenceError):
        build_experiment_verdict_item(
            verdict_code="X", verdict=apply_verdict.verdict_definition(
                _rejected_entry()
            ),
            candidate_id=BT2_A, version="v2", timeframe="60m",
            experiments=experiments,
        )


class _Results:
    async def get_experiment(self, *, experiment_id):
        return _experiment()


class _Knowledge:
    calls = []

    def __init__(self, database_url):
        pass

    async def project_items(self, **kwargs):
        self.calls.append(kwargs)
        return {"projection_run_id": "run-1", "reused": False}


def _apply_args(queue, **changes):
    args = dict(queue=str(queue.path), entry="bt2-a-2020-2021",
                apply=False, decline=False, note=None)
    args.update(changes)
    return Namespace(**args)


def test_verdict_needs_operator_apply(tmp_path, monkeypatch):
    import app.services.knowledge_repository as knowledge_module
    import app.services.repository_factory as factory

    monkeypatch.setattr(factory, "create_research_results_repository",
                        lambda settings: _Results())
    monkeypatch.setattr(knowledge_module, "PostgresKnowledgeRepository", _Knowledge)
    _Knowledge.calls.clear()
    queue = _queue(tmp_path, _rejected_entry())

    dry = asyncio.run(apply_verdict.run(_apply_args(queue)))
    assert dry["applied"] is False and _Knowledge.calls == []
    assert queue.load()["entries"][0]["proposed_verdict"]["status"] == "proposed"

    applied = asyncio.run(apply_verdict.run(_apply_args(queue, apply=True)))
    assert applied["applied"] is True
    assert len(_Knowledge.calls) == 1
    stored = queue.load()["entries"][0]["proposed_verdict"]
    assert stored["status"] == "applied"
    assert stored["projection_run_id"] == "run-1"
    with pytest.raises(SystemExit):
        asyncio.run(apply_verdict.run(_apply_args(queue, decline=True)))


def test_declined_verdict_writes_nothing(tmp_path, monkeypatch):
    queue = _queue(tmp_path, _rejected_entry())
    asyncio.run(apply_verdict.run(_apply_args(queue, decline=True, note="later")))
    stored = queue.load()["entries"][0]["proposed_verdict"]
    assert stored["status"] == "declined" and stored["note"] == "later"
    with pytest.raises(SystemExit):
        asyncio.run(apply_verdict.run(_apply_args(queue, apply=True)))
    entry = _entry(status="completed")
    queue = _queue(tmp_path, entry)
    with pytest.raises(SystemExit):
        asyncio.run(apply_verdict.run(_apply_args(queue)))


# --- AI proposals and approved reruns (Research Hub) -----------------------


def test_entry_overrides_are_validated_and_passed_to_the_runner():
    entry = _entry(parameter_overrides={"stop_min_distance_atr": 0.6})
    orchestrator.validate_entry(entry)
    with pytest.raises(orchestrator.QueueError):
        orchestrator.validate_entry(_entry(parameter_overrides={"risk_per_trade_pct": 0.1}))
    frozen = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    derived = orchestrator.resolve_runner(
        "breakout-trend-v2-1h", "v2", entry["parameter_overrides"]
    )
    assert derived["candidate_id"] != frozen["candidate_id"] == BT2_A
    assert derived["parameter_overrides"] == {"stop_min_distance_atr": 0.6}
    env = orchestrator.entry_environment(entry, derived, base={"RESEARCH_PARAMETER_OVERRIDES": "{}"})
    assert json.loads(env["RESEARCH_PARAMETER_OVERRIDES"]) == {"stop_min_distance_atr": 0.6}
    # An entry without overrides never inherits them from the caller.
    plain = orchestrator.entry_environment(_entry(), frozen, base={"RESEARCH_PARAMETER_OVERRIDES": '{"x": 1}'})
    assert "RESEARCH_PARAMETER_OVERRIDES" not in plain


def test_rejected_run_stores_an_ai_proposal_but_queues_nothing(tmp_path, monkeypatch):
    _fake_subprocess(monkeypatch)
    seen = {}

    def fake_proposal(entry, runner, changes, run_dir):
        seen["status"] = changes["status"]
        return {"status": "proposed", "parameter": "stop_min_distance_atr",
                "proposed_value": "0.6", "explanation": "Stoppet ligger för nära.",
                "proposal_id": "p-1"}

    monkeypatch.setattr(orchestrator, "ai_proposal_for", fake_proposal)
    monkeypatch.setattr(orchestrator, "import_approved_proposals", lambda queue: [])
    queue = _queue(tmp_path, _entry())
    orchestrator.cmd_run(Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                   limit=None, entry=None))
    entries = queue.load()["entries"]
    assert seen == {"status": "rejected"}
    assert len(entries) == 1
    assert entries[0]["status"] == "rejected"
    assert entries[0]["ai_proposal"]["parameter"] == "stop_min_distance_atr"


def test_ai_proposal_is_skipped_for_trading_tests_and_recorded_when_unavailable(tmp_path):
    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    traded = {"status": "completed", "result": {"per_symbol": {"BTC/USD": {"trade_count": 9}}}}
    assert orchestrator.ai_proposal_for(_entry(), runner, traded, tmp_path) is None
    _write_outputs(tmp_path)
    changes = orchestrator.outcome_from_outputs(_entry(), runner, tmp_path)
    # Without a provider key or budget database the proposal is unavailable,
    # never raised: the entry keeps its outcome.
    proposal = orchestrator.ai_proposal_for(_entry(), runner, changes, tmp_path)
    assert proposal["status"] == "unavailable"
    assert "ProviderCallError" in proposal["reason"]


class _FakeProposals:
    def __init__(self, approved):
        self._approved = approved
        self.queued = []

    async def approved(self):
        return [p for p in self._approved if p["id"] not in {q for q, _ in self.queued}]

    async def mark_queued(self, *, proposal_id, rerun_entry_id):
        self.queued.append((proposal_id, rerun_entry_id))


def test_approved_proposal_becomes_one_pending_entry(tmp_path, monkeypatch):
    from datetime import date
    from decimal import Decimal
    from uuid import uuid4

    import app.config as config
    import app.services.research_ai_proposals as proposals_module

    proposal = {
        "id": uuid4(), "queue_entry_id": "bt2-a-2020-2021", "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2", "symbols": ["BTC/USD"],
        "test_period_start": date(2020, 1, 1), "test_period_end": date(2021, 12, 31),
        "base_parameter_overrides": {}, "parameter": "stop_min_distance_atr",
        "proposed_value": Decimal("0.6"),
    }
    fake = _FakeProposals([proposal])
    monkeypatch.setattr(proposals_module, "PostgresResearchProposalRepository", lambda database_url: fake)
    monkeypatch.setattr(config, "get_settings", lambda: SimpleNamespace(
        database_backend="postgres", database_url="postgresql://x/y"))
    queue = _queue(tmp_path, _entry(status="rejected"))
    added = orchestrator.import_approved_proposals(queue, today=date(2026, 10, 21))
    assert added == ["bt2-a-2020-2021-ai1"]
    # A second run does not queue it again.
    assert orchestrator.import_approved_proposals(queue, today=date(2026, 10, 21)) == []
    entries = {e["id"]: e for e in queue.load()["entries"]}
    rerun = entries["bt2-a-2020-2021-ai1"]
    assert rerun["status"] == "pending"
    assert rerun["parameter_overrides"] == {"stop_min_distance_atr": "0.6"}
    # Same length (730 days, 2020 is a leap year), starting after the old end.
    assert rerun["test_period"] == {"start": "2022-01-01", "end": "2024-01-01"}
    assert rerun["parent_id"] == "bt2-a-2020-2021"
    assert entries["bt2-a-2020-2021"]["status"] == "rejected"
    assert fake.queued == [(proposal["id"], "bt2-a-2020-2021-ai1")]


# --- Schedule: overlapping runs are skips, discovery holds its own lock -----


def test_busy_run_lock_exits_as_a_skip_not_a_failure(tmp_path, monkeypatch):
    import app.services.research_queue as rq

    def busy(handle, flags):
        if flags & rq.fcntl.LOCK_NB:
            raise BlockingIOError("held")

    monkeypatch.setattr(rq.fcntl, "flock", busy)
    with pytest.raises(SystemExit) as raised:
        with rq.locked(tmp_path / "queue.json.run.lock", blocking=False):
            pass
    # 75 = EX_TEMPFAIL, listed as SuccessExitStatus in the systemd units.
    assert raised.value.code == rq.LOCK_BUSY_EXIT_CODE == 75


def test_discover_runs_under_its_own_non_blocking_lock(tmp_path, monkeypatch):
    queue = _queue(tmp_path)
    taken = []

    from contextlib import contextmanager

    @contextmanager
    def fake_locked(path, *, blocking=True):
        taken.append((Path(path).name, blocking))
        yield

    monkeypatch.setattr(orchestrator, "_locked", fake_locked)
    monkeypatch.setattr(orchestrator, "_check_app_import", lambda: None)
    monkeypatch.setattr(orchestrator, "strategy_lab_maintenance", lambda q, force=False: {"discovery": {"status": "completed"}})
    code = orchestrator.cmd_discover(Namespace(queue=str(queue.path), force=False))
    assert code == 0
    assert taken == [("queue.json.discover.lock", False)]


def test_a_full_validation_writes_the_candidate_and_proposes_nothing(tmp_path, monkeypatch):
    # app.services.full_candidate_validation: no run summary file (so the
    # runner writes the candidate row), the context goes to the runner, no
    # Knowledge Bank verdict and no AI change are proposed.
    seen = []

    def run(command, cwd, env, stdout, stderr, check):
        seen.append((command[2], env.get(orchestrator.RUN_SUMMARY_ENV),
                     env.get(orchestrator.VALIDATION_CONTEXT_ENV)))
        if command[2] == "persist":
            _write_outputs(Path(command[command.index("--output") + 1]).parent)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(orchestrator.subprocess, "run", run)
    monkeypatch.setattr(orchestrator, "_costs", lambda: {"fee_bps_per_side": 10.0})
    monkeypatch.setattr(orchestrator, "ai_proposal_for",
                        lambda *a, **k: pytest.fail("no AI proposal for a full validation"))
    full = _entry(id="fullval-bt2-a", kind="candidate_validation", candidate_id=BT2_A,
                  validation_context={"holdout_independent": False})
    queue = _queue(tmp_path, full)
    orchestrator.cmd_run(Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                   limit=None, entry=None))
    assert {path for _, path, _ in seen} == {None}
    assert {json.loads(ctx)["holdout_independent"] for _, _, ctx in seen} == {False}
    [entry] = queue.load()["entries"]
    assert entry["status"] == "rejected"
    assert entry["proposed_verdict"] is None
    assert entry["verdict_not_proposed_reason"] == "full candidate validation"


def test_a_full_validation_of_another_candidate_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(orchestrator.subprocess, "run",
                        lambda *a, **k: pytest.fail("nothing may run"))
    queue = _queue(tmp_path, _entry(id="fullval-x", kind="candidate_validation",
                                    candidate_id="00000000-0000-4000-8000-000000000000"))
    orchestrator.cmd_run(Namespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                   limit=None, entry=None))
    [entry] = queue.load()["entries"]
    assert entry["status"] == "failed" and "not the requested" in entry["error"]["detail"]


def test_an_older_research_hub_card_is_archived_as_a_whole_chain(tmp_path):
    # Pre-v2 cards are chains of step jobs linked by parent_id (2026-10-24).
    from app.services.research_hub_queue import HubQueueConflict, archive_chain, queue_jobs

    queue = _queue(tmp_path, _entry(id="a-s0", status="rejected"),
                   _entry(id="a-s1", status="pending", parent_id="a-s0"),
                   _entry(id="other", status="rejected"))
    with pytest.raises(HubQueueConflict, match="test_running"):
        archive_chain(queue, "a-s0", archive=True, actor="owner")
    queue.update_entry("a-s1", {"status": "completed"})
    assert archive_chain(queue, "a-s1", archive=True, actor="owner") == {
        "chain_root": "a-s0", "archived": True, "entries": 2,
    }
    jobs = {j["id"]: j for j in queue_jobs(queue.load())}
    assert jobs["a-s0"]["archived"] and jobs["a-s1"]["archived"] and not jobs["other"]["archived"]
    archive_chain(queue, "a-s0", archive=False, actor="owner")
    assert not any(j["archived"] for j in queue_jobs(queue.load()))
    with pytest.raises(HubQueueConflict, match="not_archived"):
        archive_chain(queue, "a-s0", archive=False, actor="owner")
