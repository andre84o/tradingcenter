"""Autonomous diagnosis/recovery for mixed historical PAPER strategy parents.

These tests never trade, mutate a genome, call an AI model, or run a backtest.
"""
from __future__ import annotations

import asyncio
from copy import deepcopy
from uuid import uuid4

import pytest

from app.services.paper_parent_cohort_recovery import (
    plan_paper_parent_cohort_recovery,
)
from app.services.paper_learning_analysis import (
    run_auto_paper_learning_analyses,
)
import app.services.paper_learning_analysis as paper_analysis
from tests.test_autonomous_loss_research import _loss_sample


def _mixed(seed_count=20, older_count=8):
    seed = _loss_sample(count=seed_count)
    older = _loss_sample(count=older_count)
    for i, row in enumerate(older):
        row["id"] = f"other-parent-{i}"
        row["entry_genome"] = deepcopy(row["entry_genome"])
        row["entry_genome"]["stop_loss_pct"] = "0.0193"
    return seed + older


def test_mixed_paper_genomes_recover_one_faithful_cohort_without_cherry_picking():
    rows = _mixed()
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows,
    )
    assert plan["status"] == "recoverable"
    assert plan["input_observations"] == 28
    assert len(plan["selected_observations"]) == 20
    assert {r["id"] for r in plan["selected_observations"]} == {
        r["id"] for r in rows[:20]
    }
    assert len(plan["cohorts"]) == 2
    assert all(row["entry_genome"] for row in plan["selected_observations"])
    assert plan["genome_mutation"] is False


def test_changing_winner_loss_labels_cannot_change_selected_provenance_cohort():
    rows = _mixed()
    first = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows,
    )
    rows[0]["outcome"] = "win"
    rows[3]["economic_return_pct"] = "99999"
    second = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows,
    )
    assert first["selected_fingerprint"] == second["selected_fingerprint"]
    assert [r["id"] for r in first["selected_observations"]] == [
        r["id"] for r in second["selected_observations"]
    ]


def test_incomplete_provenance_fails_closed():
    rows = _mixed()
    rows[0]["entry_genome"] = None
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows,
    )
    assert plan["status"] == "blocked"
    assert plan["reason"] == "missing_trade_parent_provenance"
    assert plan["selected_observations"] == []


def test_insufficient_compatible_cohort_stays_in_waiting_state():
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=_mixed(12, 9),
    )
    assert plan["status"] == "blocked"
    assert plan["reason"] == "no_faithful_cohort_with_required_samples"


def test_multiple_valid_parents_require_explicit_independent_validation():
    rows = _loss_sample(count=17)
    legacy = _loss_sample(count=17)
    for i, item in enumerate(legacy):
        item["id"] = f"legacy-{i}"
        item["entry_genome"].pop("entry_cash_pct", None)
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows + legacy,
    )
    assert plan["status"] == "blocked"
    assert plan["reason"] == "multiple_faithful_cohorts_require_separate_validation"
    assert plan["selected_observations"] == []


def test_invalid_mutated_parent_is_never_used_as_research_baseline():
    rows = _mixed(seed_count=2, older_count=23)
    plan = plan_paper_parent_cohort_recovery(
        lineage="momentum-day", observations=rows,
    )
    assert plan["status"] == "blocked"
    assert plan["reason"] == "no_faithful_cohort_with_required_samples"


def test_learning_worker_automatically_persists_and_queues_recovered_cohort(monkeypatch):
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    rows = _mixed()
    calls = []
    saves = []

    class Repository:
        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_paper_observations(self, **kwargs):
            return rows

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return None

        async def save_analysis_run_with_status(self, **kwargs):
            saves.append(kwargs)
            return str(uuid4()), True

    def fake_analysis(rows, *, data_source, lineage, symbol):
        return {
            "data_source": data_source, "lineage": lineage,
            "symbol": symbol, "sample_size": len(rows),
            "winner_count": sum(r["outcome"] == "win" for r in rows),
            "loser_count": sum(r["outcome"] == "loss" for r in rows),
        }

    async def evolve(**kwargs):
        calls.append(kwargs)
        if len(kwargs["observations"]) == len(rows):
            return {
                "status": "skipped",
                "loss_only_reasons": ["paper_genome_parent_mismatch"],
            }
        return {"status": "queued"}

    monkeypatch.setattr(paper_analysis, "analyze_learning_observations",
                        fake_analysis)
    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(), strategy_evolution=evolve,
        backfill_reused_enabled=True,
    ))
    assert len(calls) == 2
    assert len(calls[1]["observations"]) == 20
    assert calls[1]["analysis"]["sample_size"] == 20
    assert calls[1]["dataset_fingerprint"] != calls[0]["dataset_fingerprint"]
    assert len(saves) == 2
    assert saves[1]["config_snapshot"]["trigger"] == "parent_cohort_self_recovery"
    assert result["evolution_queued"] == 1
    assert result["evolution_errors"] == 0
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()


def test_insufficient_cohort_does_not_write_research_or_enqueue(monkeypatch):
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    rows = _mixed(seed_count=10, older_count=9)
    saves = []
    hooks = []

    class Repository:
        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_paper_observations(self, **kwargs):
            return rows

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return None

        async def save_analysis_run_with_status(self, **kwargs):
            saves.append(kwargs)
            return str(uuid4()), True

    async def hook(**kwargs):
        hooks.append(kwargs)
        return {
            "status": "skipped",
            "loss_only_reasons": ["paper_genome_parent_mismatch"],
        }

    monkeypatch.setattr(
        paper_analysis, "analyze_learning_observations",
        lambda obs, **k: {"data_source": "paper"},
    )
    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(), strategy_evolution=hook,
        backfill_reused_enabled=True,
    ))
    assert len(hooks) == 1
    assert len(saves) == 1
    assert result["evolution_queued"] == 0
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()


def test_ordinary_insufficient_samples_are_not_force_repaired(monkeypatch):
    rows = _mixed(seed_count=10, older_count=9)
    saves = []

    class Repository:
        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_paper_observations(self, **kwargs):
            return rows

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return None

        async def save_analysis_run_with_status(self, **kwargs):
            saves.append(kwargs)
            return str(uuid4()), True

    async def hook(**kwargs):
        return {
            "status": "skipped",
            "loss_only_reasons": ["insufficient_loss_only_samples"],
        }

    monkeypatch.setattr(paper_analysis, "analyze_learning_observations",
                        lambda obs, **k: {"data_source": "paper"})
    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(), strategy_evolution=hook,
    ))
    assert len(saves) == 1
    assert result["evolution_skipped"] == 1
    assert result["evolution_queued"] == 0
