"""Research Learning of Strategy Lab tests and the research-only autopilot:
build and test without clicks, learn from every result, continue only what
the thesis calls promising, stay bounded, idempotent and research-only."""

import asyncio
import inspect
import threading
from pathlib import Path

from app.config import Settings
from app.services import strategy_lab_autopilot, strategy_lab_learning
from app.services.research_hub_queue import queue_jobs
from app.services.research_queue import Queue
from app.services.strategy_lab_autopilot import (
    ACTOR,
    queue_first_tests,
    retry_failed,
    run_autopilot,
)
from app.services.strategy_lab_learning import analyze_entry, record_learnings, result_fingerprint
from tests.strategy_lab_fakes import (
    ChainLabRepository,
    FakeCandidateRepository,
    stored_proposal,
    thesis_proposal,
)


def run(coro):
    return asyncio.run(coro)


def settings(**changes):
    values = dict(strategy_lab_autopilot_enabled=True)
    values.update(changes)
    return Settings(_env_file=None, **values)


def autopilot(repo, queue, candidates=None, cfg=None, capability_center=None, build=True):
    return run(run_autopilot(settings=cfg or settings(), queue=queue, repository=repo,
                             candidate_repository=candidates or FakeCandidateRepository(),
                             capability_center=capability_center, data_check=None, build=build))


def finish(queue, entry_id, *, trades=80, ret=6.0, dd=8.0, status="completed", regimes=None):
    queue.update_entry(entry_id, {"status": status, "finished_at": "2026-10-21T03:00:00+00:00", "result": {
        "candidate_status": "rejected" if status == "rejected" else "validated",
        "evidence_level": {"evidence_level": "REJECTED" if status == "rejected" else "PROMISING"},
        "costs": {"fee_bps_per_side": 10.0, "slippage_bps_per_side": 5.0},
        "per_symbol": {"BTC/USD": {"trade_count": trades, "compound_return_pct": ret,
                                   "max_window_drawdown_pct": dd, "window_count": 20, "positive_windows": 12,
                                   "mean_return_pct": 0.4, "buy_hold_mean_return_pct": 0.1,
                                   "wins": 40, "losses": 40, "average_r": 0.2,
                                   "exit_reasons": {"stop_loss_exit": 20, "take_profit_exit": 60},
                                   "gross_pnl_usd": 30.0, "fees_and_slippage_usd": 5.0,
                                   "regimes": regimes or {"uptrend/low": {"mean_return_pct": 0.8},
                                                          "downtrend/high": {"mean_return_pct": -0.5}}}},
        "experiments": [{"symbol": "BTC/USD", "experiment_id": "exp-1"}],
    }})


def blocks(queue, entry=None):
    """The block entries of the (first) validation batch, in block order."""
    entries = queue.load()["entries"]
    batch = (entry or entries[0])["batch_id"]
    return sorted((e for e in entries if e.get("batch_id") == batch), key=lambda e: e["block"])


def finish_development(queue, entry=None, **kwargs):
    """Finish blocks 1-4 of a batch (the holdout block stays pending)."""
    dev = [e for e in blocks(queue, entry) if e["block"] <= 4]
    for e in dev:
        finish(queue, e["id"], **kwargs)
    return dev


def legacy_first_step(queue):
    """Replace the autopilot's batch by a legacy step-0 entry (the step
    flow that stays valid for entries queued before Validation v2)."""
    from app.services.research_test_profiles import _lab_parent_profile, profile_entry

    first = queue.load()["entries"][0]
    legacy = profile_entry(first["profile"], symbol=first["symbols"][0], existing_ids=set(),
                           lab_profiles=_lab_parent_profile(first))
    legacy.update(added_by=first["added_by"], added_at=first.get("added_at"))
    queue.update(lambda payload: payload.update(entries=[legacy]))
    return legacy


def learn(repo, queue):
    payload = queue.load()
    return run(record_learnings(repository=repo, payload=payload, jobs=queue_jobs(payload),
                                min_trades=10, solid_trades=50))


def chain(tmp_path, *proposals):
    repo = ChainLabRepository(list(proposals) or [thesis_proposal(symbols=["BTC/USD"])])
    return repo, Queue(tmp_path / "queue.json"), FakeCandidateRepository()


def test_a_validated_proposal_is_built_and_tested_without_any_click(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    outcome = autopilot(repo, queue, candidates)
    assert outcome["status"] == "completed"
    row = next(iter(repo.rows.values()))
    assert row["status"] == "ready_for_test" and row["approval_mode"] == "autopilot"
    assert [e["event_type"] for e in repo.events_log][:1] == ["auto_approved"]
    entries = queue.load()["entries"]
    # Research Validation v2: one batch per symbol (BTC/USD and ETH/USD,
    # lab_profile), every block, the holdout last.
    assert [e["block"] for e in entries] == [1, 2, 3, 4, 5] * 2 and entries[0]["step"] == 0
    assert [e["symbols"][0] for e in entries] == ["BTC/USD"] * 5 + ["ETH/USD"] * 5
    assert {e["added_by"] for e in entries} == {ACTOR} and len({e["batch_id"] for e in entries}) == 2
    assert {e["status"] for e in entries} == {"pending"}  # the Test-Robot runs it; nothing ran here
    assert row["build"]["paper_authority"] is False and row["build"]["live_authority"] is False


def test_disabled_autopilot_changes_nothing(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    assert autopilot(repo, queue, candidates, cfg=settings(strategy_lab_autopilot_enabled=False))["status"] == "disabled"
    assert next(iter(repo.rows.values()))["status"] == "proposed" and not queue.load()["entries"]


def test_only_thesis_proposals_are_auto_approved(tmp_path):
    legacy = stored_proposal(symbols=["BTC/USD"])  # stored before the thesis existed
    repo, queue, candidates = chain(tmp_path, legacy)
    autopilot(repo, queue, candidates)
    assert repo.rows[legacy["id"]]["status"] == "proposed" and not queue.load()["entries"]


def test_builds_per_run_and_pending_tests_are_capped(tmp_path):
    proposals = [thesis_proposal(name=f"Idé {n}", symbols=["BTC/USD", "ETH/USD"],
                                 risk={"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2,
                                       "max_hold_hours": 24 + n}) for n in range(4)]
    repo, queue, candidates = chain(tmp_path, *proposals)
    autopilot(repo, queue, candidates, cfg=settings(strategy_lab_autopilot_max_builds_per_run=2,
                                                    strategy_lab_autopilot_max_pending_tests=3))
    assert sum(1 for r in repo.rows.values() if r["status"] == "ready_for_test") == 2
    # A batch counts as one test.
    assert len({e["batch_id"] for e in queue.load()["entries"]}) == 3


def test_a_missing_capability_stops_at_the_capability_center(tmp_path):
    from tests.test_strategy_lab_proposals import FakeCapabilityCenter

    proposal = thesis_proposal(
        symbols=["BTC/USD"],
        entry_rules=[{"feature": "keltner_squeeze", "operator": "eq", "value": True},
                     {"feature": "close_price", "operator": "gt", "compare_to": "ema_200"}],
        new_capabilities=[{"name": "keltner_squeeze", "description": "Keltner squeeze", "why": "boken"}],
    )
    repo, queue, candidates = chain(tmp_path, proposal)
    autopilot(repo, queue, candidates, capability_center=FakeCapabilityCenter())
    row = repo.rows[proposal["id"]]
    assert row["status"] == "awaiting_code_approval"  # code work stays the operator's decision
    assert "keltner_squeeze" in row["capability_analysis"]["prompt"]
    assert not queue.load()["entries"]
    # The autopilot never approves code work itself.
    autopilot(repo, queue, candidates, capability_center=FakeCapabilityCenter())
    assert repo.rows[proposal["id"]]["status"] == "awaiting_code_approval"


def test_one_bad_proposal_does_not_block_the_others(tmp_path):
    good = thesis_proposal(name="Bra idé", symbols=["BTC/USD"])
    bad = thesis_proposal(name="Trasig idé", symbols=["BTC/USD"],
                          risk={"stop": {"type": "atr", "atr_multiple": 2}, "take_profit_rr": 2, "max_hold_hours": 99})
    bad["spec"] = {**bad["spec"], "version": "unknown-spec"}
    bad["priority"] = 10
    repo, queue, candidates = chain(tmp_path, good, bad)
    outcome = autopilot(repo, queue, candidates)
    assert repo.rows[good["id"]]["status"] == "ready_for_test"
    assert repo.rows[bad["id"]]["status"] == "proposed"
    assert any(b["reason"] == "unsupported_spec_version" for b in outcome["builds"] if b.get("reason"))


def test_concurrent_events_queue_each_test_once(tmp_path):
    repo, queue, candidates = chain(tmp_path, thesis_proposal(symbols=["BTC/USD", "ETH/USD"]))
    autopilot(repo, queue, candidates)
    queue.update(lambda payload: payload["entries"].clear())  # as if the queue was empty before
    repo.events_log = [e for e in repo.events_log if e["event_type"] != "auto_test_queued"]
    rows = run(repo.list())
    errors = []

    def worker():
        try:
            run(queue_first_tests(queue=queue, repository=repo, rows=rows, max_pending=10))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    keys = [(e["profile"], e["symbols"][0], e["step"]) for e in queue.load()["entries"]]
    # BTC/USD and ETH/USD: five blocks each. The first test of both symbols
    # is one look at the holdout (as "Starta test"), so neither skips it.
    assert len(keys) == len(set(keys)) == 10
    assert len({e["batch_id"] for e in queue.load()["entries"]}) == 2
    assert sum(1 for e in queue.load()["entries"] if e.get("holdout_skipped")) == 0


def test_a_removed_test_is_not_queued_again(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    queue.update(lambda payload: payload["entries"].clear())  # the operator removed it
    autopilot(repo, queue, candidates)
    assert queue.load()["entries"] == []


def test_learning_judges_the_result_against_the_thesis(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    entry = queue.load()["entries"][0]
    finish(queue, entry["id"])
    assert learn(repo, queue) == []  # one block is never learned from on its own
    finish_development(queue)
    stored = learn(repo, queue)
    assert len(stored) == 1
    learning = stored[0]
    # The development blocks together, never the holdout.
    assert learning["queue_entry_id"] == f"{entry['batch_id']}:development"
    assert (learning["test_period_start"], learning["test_period_end"]) == ("2020-01-01", "2024-12-31")
    assert learning["verdict"] == "promising" and learning["holdout"] is False
    assert learning["metrics"]["trades"] == 320 and learning["metrics"]["beats_buy_and_hold"] is True
    assert learning["analysis"]["regimes_worked"] == ["uptrend/low"]
    assert learning["analysis"]["regimes_failed"] == ["downtrend/high"]
    assert learning["analysis"]["independent"] is False
    # An unchanged result is never analysed twice.
    assert learn(repo, queue) == []


def test_thin_and_failed_results_are_told_apart(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    finish_development(queue, trades=2, ret=-3.0)
    thin = learn(repo, queue)[0]
    assert thin["verdict"] == "insufficient_evidence"
    assert any(p.startswith("entry_rarely_triggers") for p in thin["analysis"]["problems"])
    finish_development(queue, trades=90, ret=-4.0)
    failed = learn(repo, queue)[0]
    assert failed["verdict"] == "falsified"  # a new result is a new learning


def test_a_promising_step_continues_and_a_falsified_one_stops(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    first = legacy_first_step(queue)
    finish(queue, first["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    entries = queue.load()["entries"]
    second = next(e for e in entries if e.get("parent_id") == first["id"])
    assert second["step"] == 1 and second["added_by"].startswith(ACTOR)
    assert second["strategy_family"] == first["strategy_family"]  # the unchanged frozen spec
    finish(queue, second["id"], ret=-3.0)
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    assert not any(e.get("parent_id") == second["id"] for e in queue.load()["entries"])


def test_a_promising_validation_step_reaches_the_holdout_once(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    first = legacy_first_step(queue)
    finish(queue, first["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    second = next(e for e in queue.load()["entries"] if e.get("parent_id") == first["id"])
    finish(queue, second["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    third = next(e for e in queue.load()["entries"] if e.get("parent_id") == second["id"])
    assert third["step"] == 2 and third["test_period"]["start"] == "2024-01-01"
    finish(queue, third["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    assert len(queue.load()["entries"]) == 3  # nothing after the holdout
    holdout_learning = next(r for r in repo.learning_rows if r["queue_entry_id"] == third["id"])
    assert holdout_learning["holdout"] is True


def test_the_holdout_runs_at_most_once_per_idea(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    first = legacy_first_step(queue)
    finish(queue, first["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    second = next(e for e in queue.load()["entries"] if e.get("parent_id") == first["id"])
    # Another test of the same idea already looked at the holdout.
    queue.update(lambda p: p["entries"].append({**second, "id": "other-holdout", "step": 2, "status": "completed",
                                                 "test_period": {"start": "2024-01-01", "end": "2026-06-30"},
                                                 "parent_id": None}))
    finish(queue, second["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    assert not any(e.get("parent_id") == second["id"] for e in queue.load()["entries"])


def test_a_failed_test_is_retried_a_bounded_number_of_times(tmp_path):
    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    entry = queue.load()["entries"][0]
    queue.update_entry(entry["id"], {"status": "failed", "error": {"reason": "orphaned_running_entry"}})
    assert retry_failed(queue, max_retries=1) == [entry["id"]]
    assert queue.load()["entries"][0]["status"] == "pending"
    queue.update_entry(entry["id"], {"status": "failed", "error": {"reason": "interrupted"}})
    assert retry_failed(queue, max_retries=1) == []
    assert queue.load()["entries"][0]["status"] == "failed"  # no endless retries, no false success


def test_one_strategy_change_does_not_touch_another(tmp_path):
    a = thesis_proposal(name="Strategi A", symbols=["BTC/USD"])
    b = thesis_proposal(name="Strategi B", symbols=["BTC/USD"],
                        risk={"stop": {"type": "atr", "atr_multiple": 3}, "take_profit_rr": 2, "max_hold_hours": 72})
    repo, queue, candidates = chain(tmp_path, a, b)
    autopilot(repo, queue, candidates)
    before_b = dict(repo.rows[b["id"]])
    genomes_b = {k: v["genome"] for k, v in candidates.rows.items() if v["lineage"] == before_b["build"]["lineage"]}
    entry_a = next(e for e in queue.load()["entries"] if e["strategy_lab_proposal_id"] == str(a["id"]))
    finish(queue, entry_a["id"])
    learn(repo, queue)
    autopilot(repo, queue, candidates, build=False)
    assert repo.rows[b["id"]]["build"] == before_b["build"] and repo.rows[b["id"]]["status"] == before_b["status"]
    assert {k: v["genome"] for k, v in candidates.rows.items() if v["lineage"] == before_b["build"]["lineage"]} == genomes_b
    assert all(lr["proposal_id"] == str(a["id"]) for lr in repo.learning_rows)


def test_result_fingerprint_follows_the_result():
    entry = {"status": "completed", "result": {"per_symbol": {}}, "test_period": {"start": "a", "end": "b"}}
    same = result_fingerprint(entry, None)
    assert result_fingerprint(dict(entry), None) == same
    assert result_fingerprint({**entry, "status": "rejected"}, None) != same


def test_overfitting_signals():
    parent = {"id": "p0", "profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "status": "completed",
              "result": {"per_symbol": {"BTC/USD": {"trade_count": 60, "compound_return_pct": 9.0}}}}
    child = {"id": "p1", "parent_id": "p0", "profile": parent["profile"], "status": "completed", "step": 1,
             "symbols": ["BTC/USD"], "test_period": {"start": "2022-01-01", "end": "2023-12-31"},
             "result": {"per_symbol": {"BTC/USD": {"trade_count": 60, "compound_return_pct": -2.0}}}}
    learning = analyze_entry(child, job=None, entries=[parent, child], jobs=[], proposal=None)
    assert "degraded_on_next_period" in learning["analysis"]["overfitting"]
    assert learning["verdict"] == "no_thesis"


def test_research_only_no_paper_risk_or_live_code_paths():
    """The new chain modules neither import nor write PAPER, Risk Guard,
    Champion, execution or LIVE code and tables."""
    forbidden = ("paper_", "risk_guard", "champion", "execution_", "live_", "agent_strategy_assignments",
                 "promotion_gate", "activation")
    for module in (strategy_lab_autopilot, strategy_lab_learning):
        source = inspect.getsource(module).lower()
        code = "\n".join(line for line in source.splitlines()
                         if not line.strip().startswith(("#", '"', "-")) and "authority" not in line)
        for word in forbidden:
            assert f"public.{word}" not in code and f"import {word}" not in code, (module.__name__, word)
    for name in ("strategy_lab_knowledge.py", "strategy_lab_thesis.py"):
        text = (Path(strategy_lab_autopilot.__file__).parent / name).read_text().lower()
        assert "public.paper" not in text and "risk_guard" not in text and "public.champion" not in text


def _orchestrator():
    import importlib.util

    path = Path(__file__).resolve().parents[1] / "scripts" / "run_research_orchestrator.py"
    spec = importlib.util.spec_from_file_location("orchestrator_autopilot", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_robot_reports_a_missing_or_broken_database_never_as_success(tmp_path):
    orchestrator = _orchestrator()
    queue = Queue(tmp_path / "queue.json")
    no_db = Settings(_env_file=None, strategy_lab_autopilot_enabled=True)
    assert orchestrator.strategy_lab_learn(no_db, queue)["status"] == "unavailable"
    assert orchestrator.strategy_lab_autopilot(no_db, queue, build=True)["status"] == "unavailable"
    broken = Settings(_env_file=None, strategy_lab_autopilot_enabled=True, database_backend="postgres",
                      database_url="postgresql://nobody@127.0.0.1:1/none")
    assert orchestrator.strategy_lab_learn(broken, queue)["status"] == "failed"
    outcome = orchestrator.strategy_lab_autopilot(broken, queue, build=True)
    assert outcome["status"] in ("failed", "partial") and outcome["status"] != "completed"
    off = Settings(_env_file=None)
    assert orchestrator.strategy_lab_autopilot(off, queue, build=True) == {"status": "disabled"}


def test_the_nightly_run_learns_and_continues_after_each_lab_test(monkeypatch, tmp_path):
    orchestrator = _orchestrator()
    calls = []
    monkeypatch.setattr(orchestrator, "strategy_lab_learn", lambda settings, queue: calls.append("learn") or {})
    monkeypatch.setattr(orchestrator, "strategy_lab_autopilot",
                        lambda settings, queue, build: calls.append(f"autopilot:{build}") or {})
    queue = Queue(tmp_path / "queue.json")
    orchestrator.strategy_lab_after_test(queue, {"profile": "breakout-trend-v2", "status": "completed"})
    assert calls == []  # a fixed profile is not a Strategy Lab test
    orchestrator.strategy_lab_after_test(queue, {"profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "status": "failed"})
    assert calls == []
    orchestrator.strategy_lab_after_test(queue, {"profile": "strategy-lab-aaaaaaaaaaaa-v1-5m", "status": "rejected"})
    assert calls == ["learn", "autopilot:False"]  # never builds between tests


def test_the_view_shows_why_a_strategy_was_created_and_what_the_test_taught(tmp_path):
    from app.services.strategy_lab_proposals import lab_test_results, learning_view, proposal_view

    repo, queue, candidates = chain(tmp_path)
    autopilot(repo, queue, candidates)
    row = next(iter(repo.rows.values()))
    view = proposal_view(row, can_decide=False)
    assert view["thesis"]["market_problem"] and view["approval_mode"] == "autopilot"
    assert view["knowledge_refs"][0]["ref"] == "R1" and view["knowledge_refs"][0]["title"] == "EMA trend v2"
    assert view["can_approve"] is False  # nothing left to click
    entry = queue.load()["entries"][0]
    finish_development(queue)
    learned = learn(repo, queue)[0]
    tests = lab_test_results(queue_jobs(queue.load()),
                             learnings={learned["queue_entry_id"]: learning_view(learned)})
    test = next(t for t in tests[str(row["id"])]["tests"] if t["job_id"] == entry["id"])
    assert test["learning"]["verdict"] == "promising" and test["learning"]["regimes_worked"] == ["uptrend/low"]
