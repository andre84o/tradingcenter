"""Research robustness reports: offline orchestration, storage, the
read-only API, Strategy Lab Learning, the Test-Robot hook and migration 104."""

from __future__ import annotations

import asyncio
import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

import app.main as main_module
import app.services.research_robustness as robustness
from app.config import Settings
from app.dependencies.auth import require_authenticated_user
from app.main import app
from app.services.research_queue import Queue
from app.services.research_robustness import (
    analyze_entry_experiments,
    evidence_partition,
    experiment_timeframe,
    pending_entries,
    record_pending_reports,
    report_view,
)
from app.services.strategy_lab_knowledge import learning_item
from app.services.strategy_lab_learning import analyze_entry
from app.services.strategy_lab_proposals import learning_view
from tests.robustness_fixtures import walk_forward

# Shares the session-cached walk_forward() backtests with the other
# robustness modules; keep them on one pytest-xdist worker (--dist loadgroup).
pytestmark = pytest.mark.xdist_group("robustness_walk_forward")

ROOT = Path(__file__).resolve().parents[1]
BTC = UUID("11111111-1111-4111-8111-111111111111")
ETH = UUID("22222222-2222-4222-8222-222222222222")
START = datetime(2024, 1, 1, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def stored():
    return {"BTC/USD": walk_forward("BTC/USD", 1), "ETH/USD": walk_forward("ETH/USD", 2)}


class FakeResults:
    def __init__(self, stored):
        self.experiments = {
            BTC: {"id": BTC, "symbol": "BTC/USD", "status": "completed"},
            ETH: {"id": ETH, "symbol": "ETH/USD", "status": "completed"},
        }
        for experiment in self.experiments.values():
            experiment.update(
                evaluation_start=START, evaluation_end=START + timedelta(days=165),
                config_snapshot={"genome": {"rule_spec": {"entry_rules": [{"timeframe_minutes": 60}]}}},
            )
        self.windows = {BTC: stored["BTC/USD"][0], ETH: stored["ETH/USD"][0]}

    async def get_experiment(self, *, experiment_id):
        return self.experiments.get(experiment_id)

    async def get_experiment_windows(self, *, experiment_id):
        return self.windows[experiment_id]


class FakeCandles:
    def __init__(self, stored):
        self.rows = {s: stored[s][1] for s in stored}
        self.calls = []

    async def get_historical_candles_between(self, *, exchange, symbol, interval_minutes, start, end):
        self.calls.append((exchange, symbol, interval_minutes, start, end))
        return [
            r for r in self.rows[symbol]
            if start <= datetime.fromisoformat(r["open_time"]) < end
        ]


class FakeRobustness:
    def __init__(self):
        self.rows = []

    async def insert_report(self, *, row):
        key = (row["report_kind"], row["report_version"], row["input_fingerprint"])
        if any((r["report_kind"], r["report_version"], r["input_fingerprint"]) == key for r in self.rows):
            return None
        saved = {**row, "id": f"r{len(self.rows)}", "created_at": datetime(2026, 10, 22, tzinfo=timezone.utc)}
        self.rows.append(saved)
        return saved

    async def analysed_experiment_ids(self):
        kinds: dict[str, set[str]] = {}
        for r in self.rows:
            if r["experiment_id"]:
                kinds.setdefault(r["experiment_id"], set()).add(r["report_kind"])
        return {e for e, k in kinds.items() if len(k) == 2}

    async def latest_reports(self, *, experiment_ids):
        return [r for r in self.rows if set(r["experiment_ids"]) & set(experiment_ids)]


def entry(entry_id="e-1", period=("2022-01-01", "2023-12-31"), symbols=("BTC/USD", "ETH/USD"), status="completed"):
    return {
        "id": entry_id, "status": status, "finished_at": "2026-10-22T03:00:00+00:00",
        "profile": "strategy-lab-aaaaaaaaaaaa-v1-1h", "symbols": list(symbols),
        "test_period": {"start": period[0], "end": period[1]},
        "result": {"experiments": [
            {"symbol": s, "experiment_id": str(BTC if s == "BTC/USD" else ETH)} for s in symbols
        ], "per_symbol": {}},
    }


def run(coro):
    return asyncio.run(coro)


def test_entry_reports_per_symbol_and_joint_are_stored_once(stored):
    results, candles, repo = FakeResults(stored), FakeCandles(stored), FakeRobustness()
    rows = run(analyze_entry_experiments(
        results_repository=results, candle_repository=candles, robustness_repository=repo,
        exchange="kraken", entry=entry(), simulations=200, apply=True,
    ))
    kinds = [r["report_kind"] for r in rows]
    assert kinds == ["volatility_profile", "monte_carlo_stress"] * 2 + ["joint_stress"]
    assert all(r["stored"] for r in rows)
    by_kind = {(r["report_kind"], r["symbol"]): r for r in rows}
    stress = by_kind[("monte_carlo_stress", "BTC/USD")]
    assert stress["seed"] == 20261022 and stress["simulations"] == 200 and stress["sample_size"] > 0
    assert stress["report"]["source"] == "research_experiment_windows.result.strategy.trade_audit"
    profile = by_kind[("volatility_profile", "BTC/USD")]
    assert profile["timeframe_minutes"] == 60
    assert profile["report"]["candle_source"]["table"] == "historical_candles"
    joint = by_kind[("joint_stress", None)]
    assert joint["experiment_id"] is None and joint["experiment_ids"] == [str(BTC), str(ETH)]
    # The candle request starts the volatility warm-up before the period.
    assert candles.calls[0][3] < START
    again = run(analyze_entry_experiments(
        results_repository=results, candle_repository=candles, robustness_repository=repo,
        exchange="kraken", entry=entry(), simulations=200, apply=True,
    ))
    assert [r["stored"] for r in again] == [False] * 5
    assert len(repo.rows) == 5


def test_without_apply_nothing_is_stored(stored):
    repo = FakeRobustness()
    rows = run(analyze_entry_experiments(
        results_repository=FakeResults(stored), candle_repository=FakeCandles(stored),
        robustness_repository=repo, exchange="kraken", entry=entry(symbols=("BTC/USD",)), simulations=200,
    ))
    assert [r["report_kind"] for r in rows] == ["volatility_profile", "monte_carlo_stress"]
    assert repo.rows == []


def test_an_unfinished_experiment_is_refused(stored):
    results = FakeResults(stored)
    results.experiments[BTC]["status"] = "running"
    with pytest.raises(robustness.ResearchRobustnessError):
        run(analyze_entry_experiments(
            results_repository=results, candle_repository=FakeCandles(stored),
            robustness_repository=FakeRobustness(), exchange="kraken", entry=entry(symbols=("BTC/USD",)),
        ))


def test_pending_reports_are_bounded_and_isolated(stored):
    repo = FakeRobustness()
    payload = {"entries": [
        entry("old", symbols=("BTC/USD",)),
        entry("broken", symbols=("BTC/USD",)) | {"result": {"experiments": [{"experiment_id": "not-a-uuid"}]}},
        entry("new", symbols=("ETH/USD",)),
        entry("pending", status="pending"),
        entry("failed", status="failed"),
    ]}
    assert [e["id"] for e in pending_entries(payload, set())] == ["old", "broken", "new"]
    done = run(record_pending_reports(
        payload=payload, results_repository=FakeResults(stored), candle_repository=FakeCandles(stored),
        robustness_repository=repo, exchange="kraken", max_entries=2, simulations=200, first="new",
    ))
    assert done[0].startswith("new=volatility_profile:")
    assert done[1].startswith("old=")
    assert len(done) == 2
    assert pending_entries(payload, run(repo.analysed_experiment_ids())) == [payload["entries"][1]]
    failed = run(record_pending_reports(
        payload=payload, results_repository=FakeResults(stored), candle_repository=FakeCandles(stored),
        robustness_repository=repo, exchange="kraken", max_entries=2, simulations=200,
    ))
    assert failed[0].startswith("broken=failed:")


def test_timeframe_and_evidence_partition():
    assert experiment_timeframe({"config_snapshot": {"genome": {"rule_spec": {"entry_rules": [{"timeframe_minutes": 240}]}}}}, []) == 240
    assert experiment_timeframe({}, [{"result": {"strategy": {"interval_minutes": 15}}}]) == 15
    assert experiment_timeframe({}, []) is None
    holdout = evidence_partition({"evaluation_start": "2024-01-01T00:00:00+00:00", "evaluation_end": "2026-06-30T00:00:00+00:00"})
    assert holdout["holdout"] is True
    development = evidence_partition({"evaluation_start": "2020-01-01T00:00:00+00:00", "evaluation_end": "2021-12-31T00:00:00+00:00"})
    assert development["holdout"] is False
    # Validation block 4 ends 2024-12-31; its stored end is exclusive
    # (2025-01-01, the holdout's first day) and must not count as holdout.
    block_4 = evidence_partition({"evaluation_start": "2023-10-01T00:00:00+00:00",
                                  "evaluation_end": "2025-01-01T00:00:00+00:00"}, 60)
    assert block_4 == {"period": {"start": "2023-10-01", "end": "2024-12-31"}, "holdout": False}
    holdout_block = evidence_partition({"evaluation_start": "2025-01-01T00:00:00+00:00",
                                        "evaluation_end": "2026-07-01T00:00:00+00:00"}, 60)
    assert holdout_block["holdout"] is True


# ---- read-only API --------------------------------------------------------


def _client(monkeypatch, repo, backend="postgres"):
    async def authenticated_user():
        return {"id": "22222222-2222-4222-8222-222222222222"}

    app.dependency_overrides[require_authenticated_user] = authenticated_user
    monkeypatch.setattr(main_module, "get_settings",
                        lambda: SimpleNamespace(database_backend=backend, database_url="postgresql://test"))
    monkeypatch.setattr(robustness, "PostgresResearchRobustnessRepository", lambda database_url: repo)
    return TestClient(app)


def test_api_reads_stored_reports_only(monkeypatch, stored):
    repo = FakeRobustness()
    run(analyze_entry_experiments(
        results_repository=FakeResults(stored), candle_repository=FakeCandles(stored),
        robustness_repository=repo, exchange="kraken", entry=entry(), simulations=200, apply=True,
    ))
    client = _client(monkeypatch, repo)
    try:
        response = client.get(f"/v1/research/experiments/{BTC}/robustness")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 200
    body = response.json()
    assert body["authority"]["simulated_observations_are_evidence"] is False
    kinds = sorted(r["report_kind"] for r in body["reports"])
    assert kinds == ["joint_stress", "monte_carlo_stress", "volatility_profile"]
    assert all(len(r["input_fingerprint"]) == 64 for r in body["reports"])


def test_api_refuses_without_postgres_and_reports_unavailable(monkeypatch):
    class Broken:
        async def latest_reports(self, *, experiment_ids):
            raise RuntimeError("relation does not exist")

    client = _client(monkeypatch, Broken(), backend="supabase")
    try:
        assert client.get(f"/v1/research/experiments/{BTC}/robustness").status_code == 409
    finally:
        app.dependency_overrides.clear()
    client = _client(monkeypatch, Broken())
    try:
        response = client.get(f"/v1/research/experiments/{BTC}/robustness")
    finally:
        app.dependency_overrides.clear()
    assert response.status_code == 503
    assert response.json()["detail"] == "Research robustness reports unavailable"


def test_report_view_shape():
    view = report_view({
        "id": UUID(int=1), "report_kind": "monte_carlo_stress", "report_version": "v", "input_fingerprint": "f" * 64,
        "experiment_id": BTC, "experiment_ids": [BTC], "status": "READY",
        "created_at": datetime(2026, 10, 22, tzinfo=timezone.utc), "report": {"a": 1},
    })
    assert view["experiment_id"] == str(BTC) and view["experiment_ids"] == [str(BTC)]
    assert view["created_at"].startswith("2026-10-22")


# ---- Strategy Lab Learning --------------------------------------------------


def _profile_row(holdout, status="READY", experiment=BTC, symbol="BTC/USD"):
    return {
        "id": "r1", "report_kind": "volatility_profile", "experiment_id": str(experiment),
        "experiment_ids": [str(experiment)], "symbol": symbol, "status": status,
        "report": {"version": "volatility-intelligence-v1", "input_fingerprint": "a" * 64,
                   "states_worked": ["compressed"], "states_failed": ["expanded"],
                   "evidence_partition": {"holdout": holdout}},
    }


def test_learning_takes_volatility_states_of_the_same_partition_only():
    lab = entry(symbols=("BTC/USD",))
    learning = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None,
                             volatility_profiles=[_profile_row(False)])
    analysis = learning["analysis"]
    assert analysis["volatility_states_worked"] == ["compressed"]
    assert analysis["volatility_states_failed"] == ["expanded"]
    assert analysis["volatility_profiles"][0]["report_id"] == "r1"
    assert analysis["independent"] is False
    # A holdout profile never reaches a development/validation learning.
    mixed = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None,
                          volatility_profiles=[_profile_row(True)])
    assert "volatility_states_worked" not in mixed["analysis"]
    # A thin profile is referenced but gives no states.
    thin = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None,
                         volatility_profiles=[_profile_row(False, status="INSUFFICIENT_DATA")])
    assert thin["analysis"]["volatility_states_worked"] == []
    assert len(thin["analysis"]["volatility_profiles"]) == 1
    # Without profiles the learning is exactly as before.
    plain = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None)
    assert "volatility_profiles" not in plain["analysis"]
    assert plain["result_fingerprint"] == learning["result_fingerprint"]


def test_multi_symbol_learning_prefixes_states_and_views_show_them():
    lab = entry()
    learning = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None, volatility_profiles=[
        _profile_row(False), _profile_row(False, experiment=ETH, symbol="ETH/USD"),
    ])
    assert learning["analysis"]["volatility_states_worked"] == ["BTC/USD:compressed", "ETH/USD:compressed"]
    row = {"id": "l1", "queue_entry_id": "e-1", "verdict": learning["verdict"], "metrics": learning["metrics"],
           "analysis": learning["analysis"], "symbols": ["BTC/USD", "ETH/USD"]}
    assert learning_view(row)["volatility_states_failed"] == ["BTC/USD:expanded", "ETH/USD:expanded"]
    assert learning_item(row)["item"]["volatility_states_worked"] == ["BTC/USD:compressed", "ETH/USD:compressed"]
    assert "volatility_states_worked" not in learning_item({**row, "analysis": {}})["item"]


def test_holdout_entry_learning_keeps_holdout_profile():
    lab = entry(period=("2024-01-01", "2026-06-30"), symbols=("BTC/USD",))
    learning = analyze_entry(lab, job=None, entries=[lab], jobs=[], proposal=None,
                             volatility_profiles=[_profile_row(True)])
    assert learning["holdout"] is True
    assert learning["analysis"]["volatility_states_worked"] == ["compressed"]


# ---- Test-Robot hook ---------------------------------------------------------


def _orchestrator():
    path = ROOT / "scripts" / "run_research_orchestrator.py"
    spec = importlib.util.spec_from_file_location("orchestrator_robustness_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_robot_hook_is_off_by_default_and_never_claims_success_without_a_database(tmp_path):
    orchestrator = _orchestrator()
    queue = Queue(tmp_path / "queue.json")
    assert orchestrator.research_robustness(Settings(_env_file=None), queue) == {"status": "disabled"}
    on = Settings(_env_file=None, research_robustness_reports_enabled=True)
    assert orchestrator.research_robustness(on, queue)["status"] == "unavailable"
    broken = Settings(_env_file=None, research_robustness_reports_enabled=True, database_backend="postgres",
                      database_url="postgresql://nobody@127.0.0.1:1/none")
    assert orchestrator.research_robustness(broken, queue)["status"] == "failed"


def test_robot_hook_runs_after_finished_tests_only(monkeypatch, tmp_path):
    orchestrator = _orchestrator()
    calls = []
    monkeypatch.setattr(orchestrator, "research_robustness",
                        lambda settings, queue, first=None: calls.append(first) or {"status": "completed"})
    import app.config as config

    monkeypatch.setattr(config, "get_settings", lambda: Settings(_env_file=None, research_robustness_reports_enabled=True))
    queue = Queue(tmp_path / "queue.json")
    orchestrator.research_robustness_after_test(queue, {"id": "a", "status": "failed"})
    orchestrator.research_robustness_after_test(queue, {"id": "b", "status": "completed"})
    orchestrator.research_robustness_after_test(queue, {"id": "c", "status": "rejected"})
    assert calls == ["b", "c"]
    monkeypatch.setattr(config, "get_settings", lambda: Settings(_env_file=None))
    orchestrator.research_robustness_after_test(queue, {"id": "d", "status": "completed"})
    assert calls == ["b", "c"]


def test_settings_bounds():
    with pytest.raises(ValueError):
        Settings(_env_file=None, research_monte_carlo_simulations=50)
    with pytest.raises(ValueError):
        Settings(_env_file=None, research_robustness_max_entries_per_run=0)
    assert Settings(_env_file=None).research_robustness_reports_enabled is False


# ---- migration 104 ----------------------------------------------------------


def test_migration_is_append_only_research_storage():
    sql = (ROOT / "postgres" / "migrations" / "104_research_robustness_reports.sql").read_text()
    assert "create table if not exists public.research_robustness_reports" in sql
    assert "before update on public.research_robustness_reports" in sql
    assert "unique (report_kind, report_version, input_fingerprint)" in sql
    assert "references public.research_experiments(id) on delete cascade" in sql
    assert "pg_column_size(report) <= 262144" in sql
    for table in ("paper_", "risk_", "champion", "challengers", "agent_decisions", "live_"):
        assert f"public.{table}" not in sql
    manifest = (ROOT / "postgres" / "migrations" / "manifest.txt").read_text().split()
    assert "104_research_robustness_reports.sql" in manifest
    assert manifest.index("104_research_robustness_reports.sql") > manifest.index("103_research_validation_batches.sql")
