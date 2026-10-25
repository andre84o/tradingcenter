"""Research Validation v2: validation batches, generations and holdout.

Acceptance criteria (numbers in the test names):
1. generation 0 schedules all five blocks as one logical test;
2. no AI proposal before every relevant block is finished;
3. the holdout result never reaches the improvement evidence;
4. generation 1+ runs exactly the four development blocks;
5. generations can be created repeatedly without a fixed total limit;
6. parent and child are compared on identical periods and conditions;
7. incomplete data is insufficient evidence, never a false pass or fail;
8. an interrupted run resumes without duplicates;
9. PAPER/LIVE protections are unchanged;
10. no validation fails only because a block has few walk-forward windows.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.config import Settings
from app.services import research_validation_batches as batches
from app.services.research_hub_queue import (
    HubQueueConflict,
    add_profile_test,
    append_generation,
    queue_batches,
    queue_jobs,
    remove_job,
    request_run_now,
    reset_job,
)
from app.services.research_queue import Queue
from app.services.research_test_profiles import (
    VALIDATION_BLOCKS,
    VALIDATION_BLOCKS_1M,
    ResearchProfileError,
    validate_profile_entry,
    validation_batch_entries,
)
from app.services.walk_forward import build_walk_forward_windows

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
PROFILE = "breakout-trend-v2"
SYMBOL = "BTC/USD"
SETTINGS = Settings(_env_file=None)


def _load(name):
    spec = importlib.util.spec_from_file_location(f"v2_{name}", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


orchestrator = _load("run_research_orchestrator")


# --- helpers -----------------------------------------------------------------


def windows_for(start: str, end: str, *, ret: float = 1.0, trades: int = 4, bh: float = 0.2, sma: float = 0.1):
    """Walk-forward window rows as the runner stores them, tiled in a block."""
    built = build_walk_forward_windows(
        evaluation_start=datetime.fromisoformat(start).replace(tzinfo=timezone.utc),
        evaluation_end=datetime.fromisoformat(end).replace(tzinfo=timezone.utc) + timedelta(days=1),
        train_days=365, test_days=90, purge_minutes=1440, embargo_minutes=7 * 1440, anchor="test_start",
    )
    rows = []
    for i, w in enumerate(built):
        r = ret + (0.3 if i % 2 else -0.2)  # some variance for the window Sharpe
        rows.append({
            "window": {"index": w.index, "test_start": w.test_start.isoformat(), "test_end": w.test_end.isoformat()},
            "strategy": {"return_pct": str(r), "trade_count": trades, "wins": trades // 2,
                         "losses": trades - trades // 2, "max_drawdown_pct": "3"},
            "benchmarks": {"buy_and_hold": {"return_pct": str(bh)}, "sma_trend": {"return_pct": str(sma)}},
            "regime": {"trend_regime": "uptrend" if i % 2 else "downtrend", "realized_bar_volatility_pct": str(1 + i)},
        })
    return rows


def result_for(entry, *, ret=1.0, trades=4, marker=None, windows=True):
    period = entry["test_period"]
    rows = windows_for(period["start"], period["end"], ret=ret, trades=trades)
    per = {
        "window_count": len(rows), "trade_count": trades * len(rows), "wins": trades * len(rows) // 2,
        "losses": trades * len(rows) - trades * len(rows) // 2, "compound_return_pct": ret * len(rows),
        "mean_return_pct": ret, "buy_hold_mean_return_pct": 0.2, "max_window_drawdown_pct": 3.0,
        "positive_windows": len(rows), "net_pnl_usd": marker if marker is not None else ret * len(rows),
        "gross_pnl_usd": ret * len(rows) + 1, "fees_and_slippage_usd": 1.0, "average_r": 0.3,
        "window_sharpe_annualized": 1.1, "exit_reasons": {"stop_loss_exit": 3},
        "regimes": {"uptrend": {"windows": 2, "mean_return_pct": 1.5, "positive_windows": 2}},
    }
    return {
        "candidate_id": "cand-1", "candidate_status": "rejected",
        "block_gate": {"candidate_status": "rejected", "verdict": False},
        "per_symbol": {SYMBOL: per},
        "windows": {SYMBOL: rows} if windows else {},
        "window_capital_usd": "100", "window_test_days": 90,
        "costs": {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0},
        "experiments": [{"symbol": SYMBOL, "experiment_id": str(uuid4())}],
    }


def finish(queue, entry, **kwargs):
    queue.update_entry(entry["id"], {
        "status": "completed", "finished_at": "2026-10-22T03:00:00+00:00",
        "data_check": {"exchange": "kraken", "version": "v1", "ok": True},
        "result": result_for(entry, **kwargs),
    })


def batch(queue, batch_id=None):
    groups = batches.batch_entries(queue.load())
    return groups[batch_id] if batch_id else next(iter(groups.values()))


def new_queue(tmp_path):
    return Queue(tmp_path / "queue.json")


class FakeAnswer(SimpleNamespace):
    pass


class FakeProvider:
    calls: list[dict] = []
    answer = {"forklaring": "Stoppet är för nära i nedtrender.", "forslag": []}

    def __init__(self, settings):
        pass

    async def call(self, **kwargs):
        FakeProvider.calls.append(kwargs)
        return FakeAnswer(text=json.dumps(FakeProvider.answer), provider="deepseek", model="flash",
                          input_tokens=100, output_tokens=50, estimated_cost_usd="0.0001")


@pytest.fixture(autouse=True)
def _fake_ai(monkeypatch):
    import app.ai.providers as providers

    FakeProvider.calls = []
    FakeProvider.answer = {"forklaring": "Stoppet är för nära i nedtrender.", "forslag": []}
    monkeypatch.setattr(providers, "AIProviderClient", FakeProvider)


# --- 1. generation 0 is one logical test of all five blocks ----------------------


def test_1_generation_zero_schedules_all_five_blocks_as_one_test(tmp_path):
    queue = new_queue(tmp_path)
    first = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    entries = queue.load()["entries"]
    assert [e["block"] for e in entries] == [1, 2, 3, 4, 5]
    assert len({e["batch_id"] for e in entries}) == 1 and first["batch_id"] == entries[0]["batch_id"]
    # One frozen version: same family, spec, overrides, symbol and cadence.
    for key in ("strategy_family", "spec_version", "symbols", "intelligence_poll_seconds", "generation"):
        assert len({json.dumps(e.get(key)) for e in entries}) == 1, key
    assert all(not e.get("parameter_overrides") for e in entries)
    # The blocks cover 2020-01-01 .. 2026-06-30 without gaps or overlap.
    assert entries[0]["test_period"]["start"] == "2020-01-01"
    assert entries[-1]["test_period"]["end"] == "2026-06-30"
    for a, b in zip(entries, entries[1:]):
        assert date.fromisoformat(a["test_period"]["end"]) + timedelta(days=1) == date.fromisoformat(
            b["test_period"]["start"]
        )
    assert [b["kind"] for b in VALIDATION_BLOCKS] == ["development", "development", "validation", "validation", "holdout"]
    # Blocks are partitions, walk-forward windows are inside each block.
    assert all(e["walk_forward"] == {"anchor": "test_start"} for e in entries)


def test_1_blocks_run_in_order_and_the_holdout_last(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    payload = queue.load()
    entries = payload["entries"]
    assert batches.block_is_runnable(payload, entries[0])
    assert not any(batches.block_is_runnable(payload, e) for e in entries[1:])
    finish(queue, entries[0])
    payload = queue.load()
    assert batches.block_is_runnable(payload, payload["entries"][1])
    assert not batches.block_is_runnable(payload, payload["entries"][4])


def test_1_the_robot_runs_every_block_in_order_with_its_own_window_anchor(tmp_path, monkeypatch):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    order = []

    def run(command, cwd, env, stdout, stderr, check):
        step = command[2]
        if step == "create":
            order.append((env["RESEARCH_VALIDATION_START_DATE"], env["RESEARCH_VALIDATION_END_DATE"],
                          env["RESEARCH_WALK_FORWARD_ANCHOR"]))
        if step == "persist":
            run_dir = Path(command[command.index("--output") + 1]).parent
            start = env["RESEARCH_VALIDATION_START_DATE"]
            end = (date.fromisoformat(env["RESEARCH_VALIDATION_END_DATE"]) - timedelta(days=1)).isoformat()
            rows = windows_for(start, end)
            (run_dir / "validate.json").write_text(json.dumps({"validated": [{
                "id": orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")["candidate_id"],
                # The block's own gate: too few windows on its own.
                "status": "rejected", "rejection_reason": "one_or_more_challenger_gates_failed",
                "checkpoint_fingerprint": "fp", "windows": {SYMBOL: rows},
            }]}))
            (run_dir / "report.json").write_text(json.dumps({"candidates": [{
                "evidence_level": {"evidence_level": "EXPLORATORY_SIGNAL"},
                "per_symbol": {SYMBOL: {"trade_count": 16, "window_count": len(rows), "compound_return_pct": 4.0}},
            }]}))
            (run_dir / "diagnose.json").write_text(json.dumps({"rule_pass_rates": []}))
            (run_dir / "persist.json").write_text(json.dumps({"persisted": [
                {"label": "A", "symbol": SYMBOL, "experiment_id": str(uuid4())}]}))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(orchestrator.subprocess, "run", run)
    monkeypatch.setattr(orchestrator, "_costs", lambda: {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0})
    orchestrator.cmd_run(SimpleNamespace(queue=str(queue.path), output_dir=str(tmp_path / "runs"),
                                         limit=None, entry=None))
    expected = [
        (b["start"], (date.fromisoformat(b["end"]) + timedelta(days=1)).isoformat(), "test_start")
        for b in VALIDATION_BLOCKS
    ]
    assert order == expected  # in order, exclusive end = next block's start, holdout last
    entries = queue.load()["entries"]
    # 10. A block is completed even though its own gate (few windows) said
    # rejected; that gate is kept as block_gate only.
    assert {e["status"] for e in entries} == {"completed"}
    assert entries[0]["result"]["block_gate"]["candidate_status"] == "rejected"
    assert "proposed_verdict" not in entries[0]
    # 2. One AI analysis after the whole run, stored on the batch.
    assert len(FakeProvider.calls) == 1
    assert entries[0]["batch_analysis"]["status"] == "completed"
    assert entries[0]["batch_analysis"]["holdout_used"] is False


# --- 2. no AI before the batch is finished ----------------------------------


def test_2_no_ai_analysis_before_every_relevant_block_is_finished(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    entries = batch(queue)
    for entry in entries[:4]:
        finish(queue, entry)
        assert orchestrator.batch_analysis_for(queue, entry["batch_id"], settings=SETTINGS) is None
    # Generation 0: the development blocks alone are not the whole run.
    assert not batches.analysis_ready(batch(queue))
    view = queue_batches(queue.load(), proposals={entries[0]["batch_id"]: [{"id": uuid4(), "status": "proposed"}]},
                         settings=SETTINGS)[0]
    assert view["proposals"] == []  # proposals only after the finished batch
    assert FakeProvider.calls == []
    finish(queue, entries[4])
    assert orchestrator.batch_analysis_for(queue, entries[0]["batch_id"], settings=SETTINGS)["status"] == "completed"
    # Idempotent: a finished analysis is never called again.
    assert orchestrator.batch_analysis_for(queue, entries[0]["batch_id"], settings=SETTINGS) is None
    assert len(FakeProvider.calls) == 1


def test_2_analysis_respects_the_flag_and_the_daily_budget(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue):
        finish(queue, entry)
    off = Settings(_env_file=None, research_ai_proposal_enabled=False)
    batch_id = batch(queue)[0]["batch_id"]
    assert orchestrator.batch_analysis_for(queue, batch_id, settings=off)["status"] == "disabled"
    tight = Settings(_env_file=None, research_ai_proposal_max_analyses_per_day=1)
    queue.update_entry(batch(queue)[0]["id"], {"batch_analysis": {"status": "unavailable", "attempts": 1,
                                                                  "called_at": datetime.now(timezone.utc).isoformat()}})
    assert orchestrator.batch_analysis_for(queue, batch_id, settings=tight)["status"] == "deferred_budget"
    assert FakeProvider.calls == []


# --- 3. the holdout never reaches the improvement evidence -------------------


def test_3_holdout_results_are_never_in_the_ai_evidence(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    entries = batch(queue)
    for entry in entries[:4]:
        finish(queue, entry, ret=1.0)
    finish(queue, entries[4], ret=7.0, marker=987654.321)  # a holdout value to look for
    payload = batches.analysis_payload(
        batch(queue), settings=SETTINGS, current_parameters={}, tested_versions=[],
        parent_comparison=None, variants=1,
    )
    assert [b["block"] for b in payload["blocks"]] == [1, 2, 3, 4]
    text = json.dumps(payload)
    assert "987654.321" not in text and "2025-01-01" not in text
    orchestrator.batch_analysis_for(queue, entries[0]["batch_id"], settings=SETTINGS)
    prompt = FakeProvider.calls[0]["prompt"]
    assert "987654.321" not in prompt and "2026-06-30" not in prompt
    # Research Learning reads the development blocks only.
    dev = batches.development_entry(batch(queue), settings=SETTINGS)
    assert dev["test_period"] == {"start": "2020-01-01", "end": "2024-12-31"}
    assert "987654" not in json.dumps(dev)
    # The holdout is shown to the operator but marked unused.
    view = batches.batch_summary(batch(queue), settings=SETTINGS)
    assert view["holdout"]["used_for_ai"] is False and view["holdout"]["metrics"]["net_pnl_usd"] == 987654.321


def test_3_holdout_exposure_is_tracked_and_a_second_look_is_skipped(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    # The same strategy family on another symbol: its chain already has a
    # holdout look, so the new batch leaves the holdout out.
    second = add_profile_test(queue, profile=PROFILE, symbol="ETH/USD")
    entries = [e for e in queue.load()["entries"] if e["batch_id"] == second["batch_id"]]
    assert [e["block"] for e in entries] == [1, 2, 3, 4]
    assert all(e["holdout_skipped"] == "chain_already_saw_holdout" for e in entries)
    root = batch(queue)[0]["lineage_root"]
    assert batches.holdout_exposure(queue.load()["entries"], root)["holdout_runs"] == 1


# --- 4/5. generations ---------------------------------------------------------


def _finish_dev_and_propose(queue, batch_id, *, parameter="trail_atr_multiple", value):
    for entry in batch(queue, batch_id):
        if entry["status"] == "pending":
            finish(queue, entry)
    anchor = batch(queue, batch_id)[0]
    return {
        "id": uuid4(), "status": "approved", "batch_id": batch_id, "queue_entry_id": anchor["id"],
        "parameter": parameter, "proposed_value": value,
        "base_parameter_overrides": anchor.get("parameter_overrides") or {},
        "resulting_overrides": {**(anchor.get("parameter_overrides") or {}), parameter: str(value)},
    }


def test_4_generation_one_runs_exactly_the_four_development_blocks(tmp_path):
    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    proposal = _finish_dev_and_propose(queue, root["batch_id"], value="4")
    first_id = queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    child = [e for e in queue.load()["entries"] if e.get("proposal_id") == str(proposal["id"])]
    assert first_id == child[0]["id"]
    assert [e["block"] for e in child] == [1, 2, 3, 4]
    assert {e["generation"] for e in child} == {1}
    assert {e["parent_batch_id"] for e in child} == {root["batch_id"]}
    assert {e["lineage_root"] for e in child} == {root["batch_id"]}
    assert all(e["parameter_overrides"] == {"trail_atr_multiple": "4"} for e in child)
    # Generation 1+ may never run the holdout block.
    holdout = {**child[0], "id": "x-b5", "block": 5, "step": 4,
               "test_period": {k: VALIDATION_BLOCKS[4][k] for k in ("start", "end")}}
    with pytest.raises(ResearchProfileError):
        validate_profile_entry(holdout)
    # Approving the same proposal again queues nothing new (idempotent).
    assert queue.update(lambda p: append_generation(p, proposal, added_by="test")) == first_id
    assert len(queue.load()["entries"]) == 9


def test_5_generations_repeat_without_a_fixed_total_limit(tmp_path):
    queue = new_queue(tmp_path)
    current = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)["batch_id"]
    for generation in range(1, 8):
        proposal = _finish_dev_and_propose(queue, current, value=str(2 + generation * 0.5))
        # Only one batch of the lineage waits or runs at once.
        entry_id = queue.update(lambda p, pr=proposal: append_generation(p, pr, added_by="test"))
        current = next(e for e in queue.load()["entries"] if e["id"] == entry_id)["batch_id"]
        assert batch(queue, current)[0]["generation"] == generation
        if generation == 1:
            other = _finish_dev_and_propose(queue, batch(queue)[0]["batch_id"], value="6")
            with pytest.raises(HubQueueConflict):
                queue.update(lambda p, pr=other: append_generation(p, pr, added_by="test"))
    summaries = [batches.batch_summary(e, settings=SETTINGS) for e in batches.batch_entries(queue.load()).values()]
    root = batch(queue)[0]["lineage_root"]
    history = batches.generation_history(summaries, root)
    assert [h["generation"] for h in history] == list(range(0, 8))
    assert history[3]["change"] == {"trail_atr_multiple": {"from": "3", "to": "3.5"}}
    assert batches.variants_tested(summaries, root) == 7  # the last generation still runs


def test_5_proposals_are_validated_and_repeated_versions_refused():
    from app.services.research_parameter_overrides import current_values

    runner = orchestrator.resolve_runner("breakout-trend-v2-1h", "v2")
    genome = orchestrator._candidate_genome({"strategy_family": "breakout-trend-v2-1h"}, runner)
    known = {batches.version_key(current_values(genome))}
    out = batches.validate_proposals(
        [
            {"parameter": "trail_atr_multiple", "value": 4, "rationale": "Trailing too tight in uptrends."},
            {"parameter": "trail_atr_multiple", "value": 4, "rationale": "Same again."},
            {"parameter": "trail_atr_multiple", "value": 3, "rationale": "Unchanged."},
            {"parameter": "risk_guard_limit", "value": 1, "rationale": "Not allowed."},
            {"parameter": "max_hold_days", "value": 500, "rationale": "Out of bounds."},
        ],
        base_genome=genome, current_overrides={}, known_versions=known, max_count=5,
    )
    assert [p["status"] for p in out] == ["proposed", "invalid", "invalid", "invalid", "invalid"]
    assert [p["invalid_reason"] for p in out][1:3] == ["duplicate_version", "no_change"]
    assert out[0]["resulting_overrides"] == {"trail_atr_multiple": "4"}
    assert batches.validate_proposals(
        [{"parameter": "trail_atr_multiple", "value": 4, "rationale": "x"}] * 4,
        base_genome=genome, current_overrides={}, known_versions=set(), max_count=2,
    )[1]["invalid_reason"] == "duplicate_version"


def test_5_the_robot_stores_several_separate_proposals(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue):
        finish(queue, entry)
    FakeProvider.answer = {"forklaring": "För få affärer i block 1.", "forslag": [
        {"parameter": "volume_ratio_min", "nytt_varde": 0.8, "motivering": "Entry triggar sällan."},
        {"parameter": "trail_atr_multiple", "nytt_varde": 4, "motivering": "Trailing stängs för tidigt."},
    ]}
    analysis = orchestrator.batch_analysis_for(queue, batch(queue)[0]["batch_id"], settings=SETTINGS)
    assert [p["status"] for p in analysis["proposals"]] == ["proposed", "proposed"]
    assert [p["parameter"] for p in analysis["proposals"]] == ["volume_ratio_min", "trail_atr_multiple"]
    assert analysis["development_blocks"] == [1, 2, 3, 4]


# --- 6. parent vs child on identical conditions -------------------------------


def test_6_parent_and_child_are_compared_on_identical_blocks_and_conditions(tmp_path):
    queue = new_queue(tmp_path)
    root = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    proposal = _finish_dev_and_propose(queue, root["batch_id"], value="4")
    queue.update(lambda p: append_generation(p, proposal, added_by="test"))
    child_id = next(e for e in queue.load()["entries"] if e.get("generation") == 1)["batch_id"]
    for entry in batch(queue, child_id):
        finish(queue, entry, ret=2.0)
    result = batches.compare_generations(batch(queue, child_id), batch(queue, root["batch_id"]))
    assert result["valid"] and result["verdict"] == "improved"
    assert [b["block"] for b in result["per_block"]] == [1, 2, 3, 4]
    assert result["needs_verification"] is True  # never final proof
    # Other costs on one block: not comparable at all.
    entry = batch(queue, child_id)[2]
    changed = dict(entry["result"], costs={"fee_bps_per_side": 5.0, "slippage_bps_per_side": 5.0})
    queue.update_entry(entry["id"], {"result": changed})
    result = batches.compare_generations(batch(queue, child_id), batch(queue, root["batch_id"]))
    assert not result["valid"] and result["verdict"] == "not_comparable"
    assert "block_3:different_fee_bps_per_side" in result["blockers"]
    view = next(b for b in queue_batches(queue.load(), settings=SETTINGS) if b["batch_id"] == child_id)
    assert view["parent_comparison"]["verdict"] == "not_comparable"


# --- 7. incomplete data -------------------------------------------------------


def test_7_missing_data_and_few_trades_are_insufficient_evidence(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    entries = batch(queue)
    queue.update_entry(entries[0]["id"], {"status": "skipped_insufficient_data",
                                          "data_check": {"ok": False, "missing": ["BTC/USD 60m"]}})
    for entry in entries[1:4]:
        finish(queue, entry)
    evidence = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["evidence"]
    assert evidence["classification"] == batches.INSUFFICIENT_DATA
    assert "block_1_missing_data" in evidence["reasons"]
    # Few trades: insufficient, never "failed".
    for entry in batch(queue)[:4]:
        finish(queue, entry, trades=0, ret=-0.5)
    evidence = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["evidence"]
    assert evidence["classification"] == batches.INSUFFICIENT_TRADES
    # A result without stored windows never gets a guessed verdict.
    for entry in batch(queue)[:4]:
        finish(queue, entry, windows=False)
    summary = batches.batch_summary(batch(queue), settings=SETTINGS)
    assert summary["development"]["gate"]["available"] is False
    assert summary["development"]["evidence"]["classification"] == batches.GATE_UNAVAILABLE


def test_7_partial_coverage_is_insufficient_data(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue)[:4]:
        finish(queue, entry)
    entry = batch(queue)[1]
    result = dict(entry["result"], windows={SYMBOL: entry["result"]["windows"][SYMBOL][:1]})
    queue.update_entry(entry["id"], {"result": result})
    evidence = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["evidence"]
    assert evidence["classification"] == batches.INSUFFICIENT_DATA
    assert evidence["reasons"] == ["block_2_partial_coverage"]


# --- 8. resume without duplicates ------------------------------------------------


def test_8_an_interrupted_block_resumes_from_checkpoints_without_duplicates(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    entries = batch(queue)
    finish(queue, entries[0])
    queue.update_entry(entries[1]["id"], {"status": "running", "current_step": "validate"})
    env_before = orchestrator.entry_environment(entries[1], orchestrator.resolve_runner("breakout-trend-v2-1h", "v2"))

    def orphaned(payload):
        for entry in payload["entries"]:
            if entry["status"] == "running":
                entry.update(status="failed", error={"reason": "orphaned_running_entry"})
        return orchestrator.resume_interrupted_blocks(payload)

    assert queue.update(orphaned) == [entries[1]["id"]]
    after = batch(queue)
    assert after[1]["status"] == "pending" and after[1]["auto_resumes"] == 1
    assert len(queue.load()["entries"]) == 5  # nothing duplicated
    # The rerun has the same environment, hence the same checkpoint
    # fingerprint: its completed windows are reused.
    env_after = orchestrator.entry_environment(after[1], orchestrator.resolve_runner("breakout-trend-v2-1h", "v2"))
    assert {k: env_after[k] for k in orchestrator.ENV_KEYS if k in env_after} == {
        k: env_before[k] for k in orchestrator.ENV_KEYS if k in env_before
    }
    # Bounded: after MAX_AUTO_RESUMES a real failure stays failed.
    for _ in range(orchestrator.MAX_AUTO_RESUMES):
        queue.update(lambda p: [e.update(status="failed", error={"reason": "interrupted"})
                                for e in p["entries"] if e["id"] == entries[1]["id"]])
        queue.update(orchestrator.resume_interrupted_blocks)
    queue.update(lambda p: [e.update(status="failed", error={"reason": "interrupted"})
                            for e in p["entries"] if e["id"] == entries[1]["id"]])
    assert queue.update(orchestrator.resume_interrupted_blocks) == []
    # A failed block holds the later blocks; they never run out of order.
    payload = queue.load()
    assert not batches.block_is_runnable(payload, batch(queue)[2])


def test_8_remove_and_run_now_act_on_the_whole_batch(tmp_path):
    queue = new_queue(tmp_path)
    first = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    request_run_now(queue, first["id"])
    assert all(e.get("run_now_requested_at") for e in queue.load()["entries"])
    removed = remove_job(queue, batch(queue)[3]["id"])
    assert len(removed["removed_entry_ids"]) == 5 and queue.load()["entries"] == []
    first = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    finish(queue, batch(queue)[0])
    with pytest.raises(HubQueueConflict):
        remove_job(queue, first["id"])  # a batch with results stays as the record



def test_8_run_now_after_kor_igen_marks_the_reset_block_and_its_batch(tmp_path):
    # Production 2026-10-25: "Kör igen" sets run_now_requested_at to None and
    # "Kör nu" used setdefault, so the reset block was never picked by
    # `run --requested` and held the later blocks behind it.
    queue = new_queue(tmp_path)
    first = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    queue.update_entry(first["id"], {"status": "failed", "error": {"step": "report", "returncode": 1}})
    reset_job(queue, first["id"])
    assert queue.load()["entries"][0]["run_now_requested_at"] is None
    marked = request_run_now(queue, first["id"])
    assert marked["run_now_requested_at"]
    assert all(e.get("run_now_requested_at") for e in queue.load()["entries"])
    # Idempotent: a second "Kör nu" keeps the first mark.
    again = request_run_now(queue, first["id"])
    assert again["run_now_requested_at"] == marked["run_now_requested_at"]

# --- 9. PAPER/LIVE protections unchanged -------------------------------------------


def test_9_validation_v2_has_no_paper_or_live_authority(tmp_path):
    from app.services import research_hub_queue, research_test_profiles

    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue):
        finish(queue, entry, ret=3.0, trades=8)
    gate = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["gate"]
    assert gate["paper_promotion_allowed"] is False
    forbidden = ("public.paper", "risk_guard", "public.champion", "agent_strategy_assignments",
                 "promotion_gate", "activate_champion", "live_trading")
    for module in (batches, research_hub_queue, research_test_profiles):
        source = inspect.getsource(module).lower()
        for word in forbidden:
            assert word not in source, (module.__name__, word)


# --- 10. no failure only for few windows per block -------------------------------


def test_10_blocks_tile_their_own_windows_and_the_gate_reads_the_union(tmp_path):
    for block in VALIDATION_BLOCKS:
        start = datetime.fromisoformat(block["start"]).replace(tzinfo=timezone.utc)
        end = datetime.fromisoformat(block["end"]).replace(tzinfo=timezone.utc) + timedelta(days=1)
        windows = build_walk_forward_windows(
            evaluation_start=start, evaluation_end=end, train_days=365, test_days=90,
            purge_minutes=1440, embargo_minutes=7 * 1440, anchor="test_start",
        )
        assert len(windows) >= 4
        assert windows[0].test_start == start + timedelta(days=1)  # purge only, no train offset
        assert all(start <= w.test_start and w.test_end <= end for w in windows)
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue)[:4]:
        finish(queue, entry, ret=1.5, trades=4)
    summary = batches.batch_summary(batch(queue), settings=SETTINGS)
    gate = summary["development"]["gate"]
    assert gate["available"] and gate["window_count"] == 16
    assert gate["eligible"] is True  # each block alone would be borderline
    assert summary["development"]["evidence"]["classification"] == batches.GATE_PASSED
    # The default (train-anchored) placement is unchanged for other callers.
    legacy = build_walk_forward_windows(
        evaluation_start=datetime(2020, 1, 1, tzinfo=timezone.utc),
        evaluation_end=datetime(2021, 12, 31, tzinfo=timezone.utc),
        train_days=365, test_days=90, purge_minutes=1440, embargo_minutes=7 * 1440,
    )
    assert legacy[0].test_start == datetime(2020, 12, 31, tzinfo=timezone.utc) + timedelta(days=1)


def test_10_the_anchor_is_part_of_the_checkpoint_identity_only_when_set():
    from app.services.research_validation_checkpoint import validation_checkpoint_fingerprint

    candidate = {"id": str(uuid4()), "lineage": "x", "genome": {}}
    default = validation_checkpoint_fingerprint(candidate=candidate, settings=Settings(_env_file=None))
    same = validation_checkpoint_fingerprint(
        candidate=candidate, settings=Settings(_env_file=None, research_walk_forward_anchor="train"),
    )
    anchored = validation_checkpoint_fingerprint(
        candidate=candidate, settings=Settings(_env_file=None, research_walk_forward_anchor="test_start"),
    )
    assert default == same != anchored
    with pytest.raises(ValueError):
        Settings(_env_file=None, research_walk_forward_anchor="middle")


# --- 1m stays on its verified periods ------------------------------------------------


def test_one_minute_keeps_its_three_verified_periods_as_blocks():
    key = "strategy-lab-aaaaaaaaaaaa-v1-1m"
    lab = {key: {"strategy_family": "strategy-lab-aaaaaaaaaaaa", "spec_version": "v1-1m",
                 "timeframe_minutes": 1, "intelligence_poll_seconds": 900, "symbols": (SYMBOL,),
                 "label": "1m", "strategy_lab_proposal_id": "p1"}}
    entries = validation_batch_entries(key, symbol=SYMBOL, existing_ids=set(), lab_profiles=lab)
    assert [e["test_period"] for e in entries] == [{"start": b["start"], "end": b["end"]} for b in VALIDATION_BLOCKS_1M]
    assert entries[0]["walk_forward"]["test_days"] == 2 and entries[0]["walk_forward"]["anchor"] == "test_start"
    jobs = queue_jobs({"entries": entries})
    assert [j["step_kind"] for j in reversed(jobs)] == ["development", "validation", "holdout"]


def test_7_a_block_refused_before_any_window_is_blocked_not_insufficient(tmp_path):
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    for entry in batch(queue)[:4]:
        finish(queue, entry)
    entry = batch(queue)[0]
    refused = dict(entry["result"], windows={}, per_symbol={SYMBOL: {"trade_count": 0}},
                   block_gate={"candidate_status": "rejected", "rejection_reason": "invalid_research_exit_policy",
                               "verdict": False})
    queue.update_entry(entry["id"], {"result": refused})
    evidence = batches.batch_summary(batch(queue), settings=SETTINGS)["development"]["evidence"]
    assert evidence == {"classification": batches.BLOCKED, "reasons": ["block_1:invalid_research_exit_policy"]}


# --- PostgreSQL: several proposals per batch (migration 103) ---------------------

DATABASE_URL = __import__("os").getenv("TEST_DATABASE_URL")


@pytest.mark.skipif(not DATABASE_URL, reason="TEST_DATABASE_URL is not configured")
def test_batch_proposals_round_trip_decline_and_approve():
    import asyncio

    from app.services.research_ai_proposals import PostgresResearchProposalRepository

    async def run():
        repo = PostgresResearchProposalRepository(database_url=DATABASE_URL)
        anchor = {"id": f"ci-{uuid4().hex[:12]}-b1", "strategy_family": "breakout-trend-v2-1h",
                  "spec_version": "v2", "symbols": [SYMBOL], "parameter_overrides": {}}
        batch_info = {"batch_id": anchor["id"][:-3], "generation": 0, "lineage_root": anchor["id"][:-3],
                      "variants_tested": 1, "period": {"start": "2020-01-01", "end": "2024-12-31"}}
        analysis = {"explanation": "För få affärer.", "provider": "deepseek", "model": "flash",
                    "input_tokens": 10, "output_tokens": 5, "estimated_cost_usd": "0.0002"}
        rows = await repo.save_batch(
            anchor=anchor, batch=batch_info, analysis=analysis, experiment_ids=[],
            proposals=[
                {"status": "proposed", "parameter": "trail_atr_multiple", "current_value": "3",
                 "proposed_value": "4", "explanation": "Trailing för tight.",
                 "resulting_overrides": {"trail_atr_multiple": "4"}},
                {"status": "invalid", "parameter": "max_hold_days", "invalid_reason": "duplicate_version",
                 "explanation": ""},
            ],
        )
        assert [r["proposal_index"] for r in rows] == [0, 1]
        assert rows[1]["estimated_cost_usd"] == 0 and rows[0]["estimated_cost_usd"] > 0
        # Idempotent per entry and index.
        again = await repo.save_batch(anchor=anchor, batch=batch_info, analysis=analysis, experiment_ids=[],
                                      proposals=[{"status": "proposed", "parameter": "trail_atr_multiple",
                                                  "current_value": "3", "proposed_value": "4",
                                                  "explanation": "x", "resulting_overrides": {"trail_atr_multiple": "4"}}])
        assert again[0]["id"] == rows[0]["id"]
        grouped = await repo.for_batches(batch_ids=[batch_info["batch_id"]])
        assert len(grouped[batch_info["batch_id"]]) == 2
        assert await repo.for_entries(entry_ids=[anchor["id"]]) == {}  # batch rows are not legacy rows
        assert await repo.lineage_versions(lineage_root=batch_info["lineage_root"]) == [{"trail_atr_multiple": "4"}]
        declined = await repo.decline(proposal_id=rows[0]["id"], declined_by=None)
        assert declined["status"] == "declined" and declined["declined_at"] is not None
        assert await repo.decline(proposal_id=rows[0]["id"], declined_by=None) is None
        assert await repo.approve(proposal_id=rows[0]["id"], approved_by=None) is None

    asyncio.run(run())


def test_starta_test_queues_btc_and_eth_as_one_test_with_one_holdout_decision(tmp_path):
    # Operator decision 2026-10-24: "Starta test" tests BTC/USD and ETH/USD
    # together. Queuing BTC first must not make ETH skip the holdout.
    from app.services.research_evidence_status import entry_is_holdout
    from app.services.research_hub_queue import HubQueueConflict, add_profile_tests

    queue = new_queue(tmp_path)
    result = add_profile_tests(queue, profile=PROFILE)
    assert [e["symbols"] for e in result["entries"]] == [["BTC/USD"], ["ETH/USD"]]
    assert result["skipped"] == [] and result["missing_symbols"] == []
    entries = queue.load()["entries"]
    for symbol in ("BTC/USD", "ETH/USD"):
        mine = [e for e in entries if e["symbols"] == [symbol]]
        assert any(entry_is_holdout(e) for e in mine)
        assert not any(e.get("holdout_skipped") for e in mine)
    # Both already queued: nothing new is a conflict; one queued: the other is added.
    with pytest.raises(HubQueueConflict):
        add_profile_tests(queue, profile=PROFILE)


def test_starta_test_on_a_development_only_profile_never_queues_a_holdout(tmp_path):
    from app.services.research_hub_queue import add_profile_tests

    queue = new_queue(tmp_path)
    result = add_profile_tests(queue, profile="multi-factor-trend-a-4h-adx")
    assert [e["symbols"] for e in result["entries"]] == [["BTC/USD"], ["ETH/USD"]]
    # A development-only profile never runs the holdout, for either symbol.
    assert all(not e.get("block") == 5 for e in queue.load()["entries"])


def test_a_research_hub_card_is_archived_and_restored_without_deleting(tmp_path):
    from app.services.research_hub_queue import HubQueueConflict, archive_lineage, queue_batches

    queue = new_queue(tmp_path)
    first = add_profile_test(queue, profile=PROFILE, symbol=SYMBOL)
    root = first["lineage_root"]
    # A waiting block: the card cannot be archived yet.
    with pytest.raises(HubQueueConflict, match="test_running"):
        archive_lineage(queue, root, archive=True, actor="owner")
    for entry in queue.load()["entries"]:
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "x"})
    before = len(queue.load()["entries"])
    assert archive_lineage(queue, root, archive=True, actor="owner")["archived"] is True
    entries = queue.load()["entries"]
    assert len(entries) == before and all(e["archived_by"] == "owner" for e in entries)
    assert all(b["archived"] for b in queue_batches(queue.load(), settings=SETTINGS))
    assert archive_lineage(queue, root, archive=False, actor="owner")["archived"] is False
    assert not any(b["archived"] for b in queue_batches(queue.load(), settings=SETTINGS))
    with pytest.raises(HubQueueConflict, match="not_archived"):
        archive_lineage(queue, root, archive=False, actor="owner")
