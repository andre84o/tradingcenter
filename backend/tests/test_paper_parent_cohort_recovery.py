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


def test_prospective_parent_epoch_blocks_old_verified_suffix_and_retries(monkeypatch):
    """A convenient historic suffix is not an independently frozen epoch."""
    from datetime import datetime, timedelta, timezone
    from app.services.paper_learning_analysis import (
        _plan_prospective_parent_recovery,
    )
    from app.services.knowledge_bank import canonical_fingerprint

    epoch = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
    genome = _loss_sample(count=1)[0]["entry_genome"]
    rows = []
    for index in range(7 + 15):
        row = _loss_sample(count=1)[0]
        row["id"] = f"prospective-{index}"
        row["agent_id"] = "test-agent"
        row["opened_at"] = epoch + timedelta(minutes=index - 7)
        row["closed_at"] = row["opened_at"] + timedelta(minutes=1)
        row["entry_decision_ids"] = [f"decision-{index}"]
        row["entry_genome_fingerprint"] = canonical_fingerprint(genome)
        row["entry_genome"] = {} if index < 7 else deepcopy(genome)
        rows.append(row)

    class Repo:
        def __init__(self, closed):
            self.closed = closed

        async def get_or_create_paper_parent_epoch(self, **kwargs):
            return epoch

        async def get_paper_parent_epoch_coverage(self, **kwargs):
            return {
                "closed_episodes": self.closed,
                "missing_outcomes": 0,
                "mismatched_outcomes": 0,
                "buy_missing_provenance": 0,
                "unlinked_fills": 0,
            }

        async def get_paper_entry_decision_provenance(self, *, outcome_ids):
            return {
                str(row["id"]): [{
                    "expected_decision_id": row["entry_decision_ids"][0],
                    "decision_id": row["entry_decision_ids"][0],
                    "decision_agent_id": row["agent_id"],
                    "decision_symbol": row["symbol"],
                    "decision_action": "buy",
                    "decision_at": row["opened_at"],
                    "decision_strategy_snapshot": {"agent_genome": deepcopy(genome)},
                    "decision_genome_fingerprint": canonical_fingerprint(genome),
                    "decision_strategy_version_id": None,
                }]
                for row in rows if row["id"] in outcome_ids
            }

    good, audit = asyncio.run(_plan_prospective_parent_recovery(
        repository=Repo(15), lineage="momentum-day",
        symbol="BTC/USD", observations=rows,
    ))
    assert good["status"] == "recoverable"
    assert len(good["selected_observations"]) == 15
    assert audit["older_outcomes_retained"] == 7

    insufficient, _ = asyncio.run(_plan_prospective_parent_recovery(
        repository=Repo(14), lineage="momentum-day",
        symbol="BTC/USD", observations=rows[:-1],
    ))
    assert insufficient["status"] == "blocked"
    assert insufficient["reason"] == "no_faithful_cohort_with_required_samples"

    untracked, _ = asyncio.run(_plan_prospective_parent_recovery(
        repository=Repo(16), lineage="momentum-day",
        symbol="BTC/USD", observations=rows,
    ))
    assert untracked["reason"] == "prospective_episode_count_mismatch"

    class Incomplete(Repo):
        async def get_paper_parent_epoch_coverage(self, **kwargs):
            return {
                **(await super().get_paper_parent_epoch_coverage(**kwargs)),
                "buy_missing_provenance": 1,
            }

    blocked, _ = asyncio.run(_plan_prospective_parent_recovery(
        repository=Incomplete(15), lineage="momentum-day",
        symbol="BTC/USD", observations=rows,
    ))
    assert blocked["reason"] == "prospective_execution_provenance_incomplete"


def test_prospective_parent_epoch_policy_schema_is_immutable():
    from pathlib import Path
    source = (
        Path(__file__).resolve().parents[1]
        / "postgres/migrations/082_paper_learning_parent_epochs.sql"
    ).read_text()
    assert "generated always as identity primary key" in source
    assert "before update or delete" in source
    assert "started_at timestamptz not null default clock_timestamp()" in source
    assert "reason text not null" in source


def test_learning_worker_queues_prospective_verified_cohort(monkeypatch):
    """New complete entry-time evidence feeds existing evolution hook."""
    from datetime import datetime, timedelta, timezone
    from app.services.knowledge_bank import canonical_fingerprint

    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    epoch = datetime(2026, 10, 10, 12, tzinfo=timezone.utc)
    genome = _loss_sample(count=1)[0]["entry_genome"]
    rows = []
    for index in range(22):
        row = _loss_sample(count=1)[0]
        row["id"] = f"prospective-worker-{index}"
        row["agent_id"] = "test-agent"
        row["opened_at"] = epoch + timedelta(minutes=index - 7)
        row["closed_at"] = row["opened_at"] + timedelta(minutes=1)
        row["entry_decision_ids"] = [f"decision-worker-{index}"]
        row["entry_genome_fingerprint"] = canonical_fingerprint(genome)
        row["entry_genome"] = {} if index < 7 else deepcopy(genome)
        rows.append(row)

    saves = []
    evolutions = []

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

        async def get_or_create_paper_parent_epoch(self, **kwargs):
            return epoch

        async def get_paper_parent_epoch_coverage(self, **kwargs):
            return {
                "closed_episodes": 15,
                "missing_outcomes": 0,
                "mismatched_outcomes": 0,
                "buy_missing_provenance": 0,
                "unlinked_fills": 0,
            }

        async def get_paper_entry_decision_provenance(self, *, outcome_ids):
            return {
                row["id"]: [{
                    "expected_decision_id": row["entry_decision_ids"][0],
                    "decision_id": row["entry_decision_ids"][0],
                    "decision_agent_id": row["agent_id"],
                    "decision_symbol": row["symbol"],
                    "decision_action": "buy",
                    "decision_at": row["opened_at"],
                    "decision_strategy_snapshot": (
                        {"agent_genome": deepcopy(genome)}
                        if row["entry_genome"] else {}
                    ),
                    "decision_genome_fingerprint": canonical_fingerprint(genome),
                    "decision_strategy_version_id": None,
                }]
                for row in rows if row["id"] in outcome_ids
            }

    monkeypatch.setattr(
        paper_analysis, "analyze_learning_observations",
        lambda observations, **kwargs: {
            "data_source": "paper",
            "lineage": kwargs["lineage"],
            "symbol": kwargs["symbol"],
            "sample_size": len(observations),
        },
    )

    async def evolve(**kwargs):
        evolutions.append(kwargs)
        return (
            {"status": "skipped", "loss_only_reasons": [
                "paper_genome_parent_mismatch",
            ]}
            if len(kwargs["observations"]) == 22
            else {"status": "queued"}
        )

    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(),
        strategy_evolution=evolve,
        backfill_reused_enabled=True,
    ))
    assert result["evolution_queued"] == 1
    assert result["evolution_errors"] == 0
    assert [len(item["observations"]) for item in evolutions] == [22, 15]
    assert len(saves) == 2
    assert saves[1]["config_snapshot"]["prospective_parent_epoch"][
        "older_outcomes_retained"
    ] == 7
    assert saves[1]["config_snapshot"]["prospective_parent_epoch"][
        "closed_episodes"
    ] == 15
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()


def test_learning_registers_prospective_epoch_before_observations(monkeypatch):
    """Do not freeze an epoch in response to a selected winner/loss pattern."""
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    events = []

    class Repository:
        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_or_create_paper_parent_epoch(self, **kwargs):
            events.append("epoch")

        async def get_paper_observations(self, **kwargs):
            events.append("outcomes")
            return []

    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(),
        strategy_evolution=lambda **kwargs: None,
        backfill_reused_enabled=True,
    ))
    assert events == ["epoch", "outcomes"]
    assert result["skipped"] == 1
    assert result["evolution_queued"] == 0
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()



@pytest.mark.parametrize("parent_blocker_category", [
    "numeric_reasons",
    "normalization_reasons",
])
def test_regular_strategy_research_parent_block_uses_same_recovery(
    monkeypatch, parent_blocker_category,
):
    """Mixed winner/loss research must not depend on a loss-only reason."""
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    rows = _mixed()
    calls = []

    class Repository:
        async def get_paper_analysis_targets(self):
            return [{"lineage": "momentum-day", "symbol": "BTC/USD"}]

        async def get_paper_observations(self, **kwargs):
            return rows

        async def get_paper_analysis_run_by_dataset(self, **kwargs):
            return None

        async def save_analysis_run_with_status(self, **kwargs):
            return str(uuid4()), True

    def fake_analyzer(obs, *, data_source, lineage, symbol):
        return {
            "data_source": data_source,
            "lineage": lineage,
            "symbol": symbol,
            "sample_size": len(obs),
        }

    async def evolve(**kwargs):
        calls.append(kwargs)
        if len(kwargs["observations"]) == len(rows):
            return {
                "status": "skipped",
                parent_blocker_category: ["paper_genome_parent_mismatch"],
                "loss_only_reasons": ["loss_only_requires_zero_winners"],
            }
        return {"status": "queued"}

    monkeypatch.setattr(
        paper_analysis, "analyze_learning_observations", fake_analyzer,
    )
    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(),
        strategy_evolution=evolve,
        backfill_reused_enabled=True,
    ))
    assert len(calls) == 2
    assert len(calls[1]["observations"]) == 20
    assert result["evolution_queued"] == 1
    assert result["evolution_errors"] == 0
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()


def test_missing_buy_provenance_rotates_without_selecting_old_returns():
    from datetime import datetime, timedelta, timezone
    from app.services.paper_learning_analysis import (
        _plan_prospective_parent_recovery,
    )
    epoch = datetime(2026, 10, 10, tzinfo=timezone.utc)
    later = epoch + timedelta(hours=12)
    calls = []

    class Repo:
        async def get_or_create_paper_parent_epoch(self, **kwargs):
            return epoch

        async def get_paper_parent_epoch_coverage(self, **kwargs):
            return {
                "closed_episodes": 0,
                "missing_outcomes": 0,
                "mismatched_outcomes": 0,
                "unlinked_fills": 0,
                "buy_missing_provenance": 1,
            }

        async def get_paper_entry_decision_provenance(self, **kwargs):
            raise AssertionError("Invalid cohort must not be rehydrated")

        async def advance_paper_parent_epoch_after_missing_buy(self, **kwargs):
            calls.append(kwargs)
            return later, True

    blocked, audit = asyncio.run(_plan_prospective_parent_recovery(
        repository=Repo(), lineage="momentum-day",
        symbol="BTC/USD", observations=[],
    ))
    assert blocked["status"] == "blocked"
    assert blocked["reason"] == "prospective_epoch_renewed_after_provenance_gap"
    assert audit["epoch_rotated_at"] == later.isoformat()
    assert calls == [{
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "expected_started_at": epoch,
    }]

    class Incomplete(Repo):
        async def get_paper_parent_epoch_coverage(self, **kwargs):
            return {
                **(await super().get_paper_parent_epoch_coverage(**kwargs)),
                "unlinked_fills": 1,
            }

    blocked, _ = asyncio.run(_plan_prospective_parent_recovery(
        repository=Incomplete(), lineage="momentum-day",
        symbol="BTC/USD", observations=[],
    ))
    assert blocked["reason"] == "prospective_execution_provenance_incomplete"
    assert len(calls) == 1


def test_learning_enrolls_recent_paper_symbols_with_no_closed_outcomes():
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
    events = []

    class Repository:
        async def get_paper_parent_epoch_targets(self):
            events.append("recent_decisions")
            return [{"lineage": "news-reactive-day", "symbol": "ETH/USD"}]

        async def get_or_create_paper_parent_epoch(self, **kwargs):
            events.append(("enrolled", kwargs["lineage"], kwargs["symbol"]))

        async def get_paper_analysis_targets(self):
            events.append("outcome_targets")
            return []

    result = asyncio.run(run_auto_paper_learning_analyses(
        repository=Repository(),
        strategy_evolution=lambda **kwargs: None,
        backfill_reused_enabled=True,
    ))
    assert events == [
        "recent_decisions",
        ("enrolled", "news-reactive-day", "ETH/USD"),
        "outcome_targets",
    ]
    assert result["errors"] == 0
    assert result["evolution_queued"] == 0
    paper_analysis._REUSED_EVOLUTION_ATTEMPTS.clear()
