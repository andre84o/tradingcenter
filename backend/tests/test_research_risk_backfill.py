"""Backfill of the research risk analysis (app.services.research_risk_backfill,
scripts/backfill_research_risk_analysis.py).

Covers: the analyses computed from each block's own persisted experiment,
the experiment-to-block link checks, the base interval, data gaps reported
and never filled, idempotence, dry-run, backup, concurrent queue changes,
the run lock, holdout exclusion from everything combined, no AI call and no
PAPER, Risk Guard or LIVE authority.
"""

from __future__ import annotations

import asyncio
import copy
import importlib.util
import inspect
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.services import research_risk_analysis as rra
from app.services import research_risk_backfill as backfill
from app.services import research_validation_batches as batches
from app.services.research_hub_queue import add_profile_test
from app.services.research_queue import Queue
from tests.research_risk_fixtures import block_results
from tests.test_research_validation_v2 import (
    SETTINGS,
    SYMBOL,
    FakeProvider,
    _fake_ai,  # noqa: F401 - autouse: any AI call is recorded, none may happen
    batch,
    new_queue,
    orchestrator,
    result_for,
)

UTC = timezone.utc
DRIFT = {"trend_up": 0.015, "volatile": -0.015}
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "backfill_research_risk_analysis.py"


def _script():
    spec = importlib.util.spec_from_file_location("backfill_cli", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Repos:
    """research_experiment_windows and historical_candles in memory."""

    def __init__(self):
        self.experiments: dict[str, dict] = {}
        self.windows: dict[str, list[dict]] = {}
        self.candles: list[dict] = []
        self.candle_calls: list[int] = []

    async def get_experiment(self, *, experiment_id):
        row = self.experiments.get(str(experiment_id))
        return dict(row) if row else None

    async def get_experiment_windows(self, *, experiment_id):
        return copy.deepcopy(self.windows.get(str(experiment_id), []))

    async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes, start, end):
        self.candle_calls.append(interval_minutes)
        return [r for r in self.candles if start <= datetime.fromisoformat(r["open_time"]) < end]


def _seed_batch(tmp_path, *, entry_timeframe_rule=60, holdout_drift=None):
    """A finished generation-0 batch whose five blocks each point to their
    own persisted experiment, like the Test-Robot leaves it, without any
    research_analysis, and with a completed batch AI analysis."""
    queue = new_queue(tmp_path)
    add_profile_test(queue, profile="breakout-trend-v2", symbol=SYMBOL)
    repos = Repos()
    candidate = "cand-1"
    for entry in batch(queue):
        start = datetime.fromisoformat(entry["test_period"]["start"]).replace(tzinfo=UTC)
        drift = holdout_drift if entry["block"] == 5 and holdout_drift else DRIFT
        results, candles = block_results(start, windows=4, days=90, seed=entry["block"], regime_drift=drift)
        for r in results:
            r["strategy"]["interval_minutes"] = 60
        repos.candles += candles
        experiment_id = str(uuid4())
        repos.experiments[experiment_id] = {
            "id": experiment_id, "symbol": SYMBOL, "candidate_id": candidate, "status": "completed",
            "config_snapshot": {"genome": {"rule_spec": {"entry_rules": [{"timeframe_minutes": entry_timeframe_rule}]}}},
        }
        repos.windows[experiment_id] = [
            {"window_index": r["window"]["index"], "test_start": r["window"]["test_start"],
             "test_end": r["window"]["test_end"], "result": r}
            for r in results
        ]
        stored = result_for(entry)
        stored["candidate_id"] = candidate
        stored["experiments"] = [{"symbol": SYMBOL, "experiment_id": experiment_id}]
        stored["windows"] = {SYMBOL: [
            {"window": {k: r["window"][k] for k in ("index", "test_start", "test_end")},
             "strategy": {"return_pct": r["strategy"]["return_pct"], "trade_count": r["strategy"]["trade_count"],
                          "wins": 0, "losses": 0, "max_drawdown_pct": "1"},
             "benchmarks": {"buy_and_hold": {"return_pct": "0"}, "sma_trend": {"return_pct": "0"}},
             "regime": {"trend_regime": "range", "realized_bar_volatility_pct": "1"}}
            for r in results
        ]}
        queue.update_entry(entry["id"], {"status": "completed", "finished_at": "2026-10-22T03:00:00+00:00",
                                         "result": stored})
    anchor = batch(queue)[0]
    queue.update_entry(anchor["id"], {"batch_analysis": {
        "status": "completed", "explanation": "stored AI analysis", "called_at": "2026-10-22T04:00:00+00:00",
        "proposals": [{"index": 0, "parameter": "trail_atr_multiple", "status": "proposed"}],
    }})
    return queue, repos


def _services(repos):
    return {"settings": SETTINGS, "results_repository": repos, "candle_repository": repos, "exchange": "kraken"}


def _run(queue, repos, *extra):
    cli = _script()
    args = cli._parse(["--queue", str(queue.path), *extra])
    return asyncio.run(cli.run(args, services=_services(repos)))


def _without_analysis(payload):
    out = copy.deepcopy(payload)
    for entry in out["entries"]:
        (entry.get("result") or {}).pop("research_analysis", None)
    return out


# --- dry-run and computation ---------------------------------------------------------


def test_dry_run_computes_every_block_and_writes_nothing(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    before = queue.path.read_bytes()
    report = _run(queue, repos)
    assert queue.path.read_bytes() == before and report["written"] == [] and report["backup"] is None
    assert [p["action"] for p in report["planned"]] == ["candidate"] * 5
    assert [c["outcome"] for c in report["computed"]] == ["ready"] * 5
    for item in report["computed"]:
        checks = item["checks"]
        assert checks["windows"] == 4 and checks["trades"] > 0
        assert checks["base_interval_minutes"] == 60
        assert checks["regimes"]["point_in_time_regime"] == checks["regimes"]["trades"]
        assert checks["missing_candles"] == 0 and checks["fill_candles_missing"] == 0
    preview = report["batches_after"][0]
    assert preview["analysis_ready"] is True
    assert preview["development_blocks"] == [1, 2, 3, 4] and preview["holdout_in_combined"] is False
    assert preview["combined"]["risk"]["status"] == "ok"
    assert preview["batch_ai_analysis_status"] == "completed"
    assert FakeProvider.calls == []  # no AI call


def test_the_analysis_equals_analyze_block_on_the_experiments_own_windows(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry = batch(queue)[0]
    experiment_id = entry["result"]["experiments"][0]["experiment_id"]
    out = asyncio.run(backfill.compute(
        entry, results_repository=repos, candle_repository=repos, exchange="kraken",
        scenarios=rra.DEFAULT_STRESS_SCENARIOS, computed_at="t",
    ))
    windows = backfill.window_results(repos.windows[experiment_id])
    first, last = windows[0]["window"]["test_start"], windows[-1]["window"]["test_end"]
    own = [c for c in repos.candles if first <= c["open_time"] < last]
    direct = rra.analyze_block(windows, candles=own, interval_minutes=60)
    produced = {k: v for k, v in out["analysis"].items() if k != "provenance"}
    assert produced == direct
    assert out["analysis"]["provenance"]["source"] == "research_experiment_windows.result"
    assert out["analysis"]["provenance"]["experiment_id"] == experiment_id
    assert out["analysis"]["version"] == rra.RISK_ANALYSIS_VERSION


def test_candles_come_from_the_base_interval_not_the_entry_timeframe(tmp_path):
    queue, repos = _seed_batch(tmp_path, entry_timeframe_rule=240)
    report = _run(queue, repos, "--entry-id", batch(queue)[0]["id"])
    checks = report["computed"][0]["checks"]
    assert checks["entry_timeframe_minutes"] == 240 and checks["base_interval_minutes"] == 60
    assert set(repos.candle_calls) == {60}


# --- apply, idempotence, backup -------------------------------------------------------


def test_apply_writes_only_the_analysis_and_a_second_run_changes_nothing(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    original_bytes = queue.path.read_bytes()
    original = queue.load()
    report = _run(queue, repos, "--apply")
    assert [w["outcome"] for w in report["written"]] == ["written"] * 5
    backup = Path(report["backup"])
    assert backup.read_bytes() == original_bytes  # exactly what was replaced
    after = queue.load()
    # Every test result, verdict, AI analysis and proposal is unchanged.
    assert _without_analysis(after) == _without_analysis(original)
    assert batches.analysis_of(batch(queue))["explanation"] == "stored AI analysis"
    for entry in batch(queue):
        assert rra.is_block_analysis(entry["result"]["research_analysis"][SYMBOL])
    # Idempotent: nothing left to do, no write, no new backup.
    mtime = queue.path.stat().st_mtime_ns
    again = _run(queue, repos, "--apply")
    assert [p["action"] for p in again["planned"]] == ["already_present"] * 5
    assert again["computed"] == [] and again["written"] == [] and again["backup"] is None
    assert queue.path.stat().st_mtime_ns == mtime
    # The Research Hub reads it through the existing batch summary.
    summary = batches.batch_summary(batch(queue), settings=SETTINGS)
    assert summary["development"]["analysis"]["blocks"] == [1, 2, 3, 4]


def test_a_recorded_failure_is_kept_unless_retried(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry = batch(queue)[0]
    result = dict(entry["result"], research_analysis={SYMBOL: {"status": "unavailable", "reason": "boom"}})
    queue.update_entry(entry["id"], {"result": result})
    plan = {p["entry_id"]: p["action"] for p in backfill.plan(queue.load())}
    assert plan[entry["id"]] == "recorded_failure_kept"
    plan = {p["entry_id"]: p["action"] for p in backfill.plan(queue.load(), retry_unavailable=True)}
    assert plan[entry["id"]] == "candidate"


def test_an_entry_changed_after_it_was_read_is_not_overwritten(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    payload = queue.load()
    planned = backfill.plan(payload)
    computed = [
        asyncio.run(backfill.compute(
            next(e for e in payload["entries"] if e["id"] == p["entry_id"]),
            results_repository=repos, candle_repository=repos, exchange="kraken",
            scenarios=rra.DEFAULT_STRESS_SCENARIOS, computed_at="t",
        ))
        for p in planned[:2]
    ]
    # Meanwhile an operator reset block 1 (or a run changed it).
    first = batch(queue)[0]
    queue.update_entry(first["id"], {"finished_at": "2026-10-22T09:00:00+00:00"})
    outcomes, written = backfill.apply(queue, computed, planned, backup_to=tmp_path / "b.bak")
    assert written is True
    assert {o["entry_id"]: o["outcome"] for o in outcomes} == {
        planned[0]["entry_id"]: "conflict_entry_changed", planned[1]["entry_id"]: "written",
    }
    assert "research_analysis" not in batch(queue)[0]["result"]


def test_apply_refuses_while_the_test_robot_holds_its_run_lock(tmp_path):
    from app.services.research_queue import locked

    queue, repos = _seed_batch(tmp_path)
    before = queue.path.read_bytes()
    with locked(queue.run_lock_path):
        with pytest.raises(SystemExit) as exc:
            _run(queue, repos, "--apply")
    assert exc.value.code == 75
    assert queue.path.read_bytes() == before


def test_the_backfill_never_triggers_a_new_batch_ai_analysis(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    _run(queue, repos, "--apply")
    assert orchestrator.batch_analysis_for(queue, batch(queue)[0]["batch_id"], settings=SETTINGS) is None
    assert FakeProvider.calls == []


# --- link checks ---------------------------------------------------------------------


def _first(queue, repos):
    entry = batch(queue)[0]
    return entry, entry["result"]["experiments"][0]["experiment_id"]


def _compute(entry, repos):
    return asyncio.run(backfill.compute(
        entry, results_repository=repos, candle_repository=repos, exchange="kraken",
        scenarios=rra.DEFAULT_STRESS_SCENARIOS, computed_at="t",
    ))


def test_another_candidates_experiment_is_refused(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, experiment_id = _first(queue, repos)
    repos.experiments[experiment_id]["candidate_id"] = "someone-else"
    out = _compute(entry, repos)
    assert out["outcome"] == "refused" and "experiment_candidate_mismatch" in out["reasons"]


def test_windows_that_differ_from_the_blocks_stored_result_are_refused(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, experiment_id = _first(queue, repos)
    # A later rerun overwrote the window: its result no longer is the block's.
    repos.windows[experiment_id][1]["result"]["strategy"]["return_pct"] = "42"
    out = _compute(entry, repos)
    assert out["outcome"] == "refused"
    assert any(r.endswith("_result_differs_from_block") for r in out["reasons"])
    assert "trade_sample_pnl_reconciliation_mismatch" in out["reasons"]


def test_a_window_outside_the_block_and_a_missing_experiment_are_refused(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, experiment_id = _first(queue, repos)
    late = repos.windows[experiment_id][-1]
    late["result"]["window"]["test_end"] = "2021-06-30T00:00:00+00:00"
    out = _compute(entry, repos)
    assert any(r.endswith("_outside_block_period") for r in out["reasons"])
    del repos.experiments[experiment_id]
    reasons = _compute(entry, repos)["reasons"]
    assert "experiment_not_found" in reasons and "trade_sample_no_windows" in reasons


def test_an_unknown_or_inconsistent_base_interval_is_refused(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, experiment_id = _first(queue, repos)
    repos.windows[experiment_id][0]["result"]["strategy"]["interval_minutes"] = 15
    assert "base_interval_inconsistent" in _compute(entry, repos)["reasons"]
    for row in repos.windows[experiment_id]:
        row["result"]["strategy"]["interval_minutes"] = 240  # entries at 02:00 are off the 4h grid
    assert any(r.startswith("entries_not_on_240m_grid") for r in _compute(entry, repos)["reasons"])


# --- data gaps -------------------------------------------------------------------------


def test_missing_candles_are_reported_and_a_missing_fill_candle_is_insufficient(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, experiment_id = _first(queue, repos)
    trade = repos.windows[experiment_id][0]["result"]["strategy"]["trade_audit"][0]
    entry_close = datetime.fromisoformat(trade["entry_time"])
    gone = {(entry_close - timedelta(hours=1)).isoformat()}
    repos.candles = [c for c in repos.candles if c["open_time"] not in gone]
    out = _compute(entry, repos)
    assert out["outcome"] == "ready"
    assert out["checks"]["missing_candles"] == 1 and out["checks"]["fill_candles_missing"] == 1
    scenarios = out["analysis"]["liquidity_stress"]["scenarios"]
    assert scenarios["thin_order_book"]["trades"]["capacity_unknown"] == 1
    combined = rra.combine_blocks([(1, "development", out["analysis"])])
    thin = combined["liquidity_stress"]["scenarios"]["thin_order_book"]
    assert thin["status"] == "insufficient_evidence" and thin["edge_survives"] is None
    assert combined["liquidity_stress"]["scenarios"]["higher_fees"]["status"] == "ok"
    assert combined["liquidity_stress"]["worst_scenario"] != "thin_order_book"
    assert combined["data_quality"]["missing_candles"] == 1


def test_many_gaps_at_day_ends_make_the_cvar_insufficient_without_a_figure(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, _ = _first(queue, repos)
    # Remove the last candle of every day: every day-end mark is stale.
    repos.candles = [c for c in repos.candles if not c["open_time"].endswith("T23:00:00+00:00")]
    out = _compute(entry, repos)
    risk = out["analysis"]["risk"]
    assert out["checks"]["stale_mark_days"] > 0
    assert risk["status"] == "insufficient_evidence" and "mark_to_market_data_gaps" in risk["reasons"]
    assert risk["cvar_95_pct"] is None and risk["var_95_pct"] is None
    combined = rra.combine_blocks([(1, "development", out["analysis"]), (3, "validation", out["analysis"])])
    assert "mark_to_market_data_gaps" in combined["risk"]["reasons"]


def test_a_few_gaps_within_tolerance_keep_the_cvar_but_are_reported(tmp_path):
    queue, repos = _seed_batch(tmp_path)
    entry, _ = _first(queue, repos)
    days = sorted({c["open_time"][:10] for c in repos.candles})[10:12]
    drop = {f"{d}T23:00:00+00:00" for d in days}
    repos.candles = [c for c in repos.candles if c["open_time"] not in drop]
    out = _compute(entry, repos)
    assert out["analysis"]["risk"]["mark_gaps"] >= 1
    assert "mark_to_market_data_gaps" not in out["analysis"]["risk"]["reasons"]


# --- holdout -------------------------------------------------------------------------


def test_the_holdout_block_is_analysed_alone_and_never_combined_ranked_or_sent_to_ai(tmp_path):
    crash = {"trend_up": -0.2, "range": -0.2, "volatile": -0.2}  # unmistakable holdout result
    queue, repos = _seed_batch(tmp_path, holdout_drift=crash)
    report = _run(queue, repos, "--apply")
    assert len(report["written"]) == 5
    holdout = batch(queue)[4]
    assert holdout["block"] == 5 and rra.is_block_analysis(holdout["result"]["research_analysis"][SYMBOL])
    combined = batches.development_analysis(batch(queue))
    assert combined["blocks"] == [1, 2, 3, 4] and combined["holdout_included"] is False
    direct = rra.combine_blocks([
        (e["block"], "development" if e["block"] <= 2 else "validation", e["result"]["research_analysis"][SYMBOL])
        for e in batch(queue)[:4]
    ])
    assert combined["risk"] == direct["risk"] and combined["regimes"] == direct["regimes"]
    payload = batches.analysis_payload(batch(queue), settings=SETTINGS, current_parameters={},
                                       tested_versions=[], parent_comparison=None, variants=1)
    assert payload["analyses"]["risk"] == rra.ai_summary(direct)["risk"]
    holdout_net = holdout["result"]["research_analysis"][SYMBOL]["liquidity_stress"]["scenarios"]["baseline"]["net_pnl_usd"]
    assert str(holdout_net) not in json.dumps(payload)
    profiles = batches.research_strategy_profiles(queue.load(), settings=SETTINGS)
    assert profiles["holdout_included"] is False
    assert profiles["profiles"][0]["analysis"]["blocks"] == [1, 2, 3, 4]


# --- authority ---------------------------------------------------------------------------


def test_the_backfill_has_no_paper_risk_guard_live_or_ai_authority():
    for module in (backfill, _script()):
        source = inspect.getsource(module).lower()
        for word in ("public.paper", "risk_guard", "agent_strategy_assignments", "promotion_gate",
                     "activate_champion", "live_trading", "execute_paper_order", "insert into",
                     "update public", "aiproviderclient", "analyze_batch", "run_multitimeframe_backtest",
                     "execute_walk_forward"):
            assert word not in source, (module.__name__, word)
