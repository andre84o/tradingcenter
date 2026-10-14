"""Regression: PAPER zero-winner loss streaks can create research only.

No real historical replay, broker execution, or live authority is used.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from uuid import uuid4

from app.services.autonomous_strategy_evolution import (
    EVIDENCE_FLOORS,
    build_loss_only_parameter_candidate,
    process_analysis_for_strategy_evolution,
)
from app.services.strategy_baseline import get_strategy_baseline


def _loss_sample(*, lineage="momentum-day", symbol="BTC/USD", count=23):
    baseline = get_strategy_baseline(lineage)
    return [
        {
            "id": f"loss-{index}",
            "lineage": lineage,
            "symbol": symbol,
            "outcome": "loss",
            "net_return_pct": "-0.50",
            "economic_return_pct": "-0.70",
            "mfe_pct": "0.10",
            "path_data_available": True,
            "total_friction_pct": "0.32",
            "entry_strategy_score": str(0.5 + index / 100),
            "entry_genome": deepcopy(baseline.genome),
            "entry_strategy_snapshot": {},
        }
        for index in range(count)
    ]


def _analysis(*, count=23, symbol="BTC/USD"):
    return {
        "data_source": "paper",
        "lineage": "momentum-day",
        "symbol": symbol,
        "sample_size": count,
        "winner_count": 0,
        "loser_count": count,
        "evidence_quality": "insufficient",
        "strategy_version": "momentum-day",
        "analyzer_version": "learning-analyzer-v1.3",
    }


def test_zero_winner_cost_aware_loss_streak_produces_research_candidate():
    assert EVIDENCE_FLOORS["min_winner_samples"] == 10  # unchanged
    rows = _loss_sample()
    candidate = build_loss_only_parameter_candidate(
        analysis=_analysis(),
        analysis_run_id=uuid4(),
        observations=rows,
        dataset_fingerprint="test-losses-23",
    )
    assert candidate["status"] == "candidate"
    hypothesis = candidate["candidate"]["hypothesis"]["autonomous_evolution"]
    assert hypothesis["parameter"] == "entry_threshold"
    assert hypothesis["direction"] == "increase"  # research fewer bad entries
    assert hypothesis["evidence"]["winner_count"] == 0
    assert hypothesis["evidence"]["no_opportunity_count"] == 23
    assert hypothesis["selection"]["no_trade_comparator_required"] is True
    assert candidate["candidate"]["evidence"]["data_source"] == "paper"


def test_loss_research_never_pools_symbols_for_statistical_evidence():
    rows = _loss_sample(count=23)
    rows[0]["symbol"] = "ETH/USD"
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows
    )
    assert result["status"] == "skipped"
    assert "single_symbol_lineage_required" in result["reasons"]


def test_eth_17_losses_are_eligible_independently_when_path_is_complete():
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(count=17, symbol="ETH/USD"),
        analysis_run_id=uuid4(),
        observations=_loss_sample(count=17, symbol="ETH/USD"),
    )
    assert result["status"] == "candidate"


def test_unattributed_loss_streak_cannot_queue_research():
    rows = _loss_sample()
    for row in rows[2:]:
        row["total_friction_pct"] = None
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows
    )
    assert result["status"] == "skipped"
    assert "insufficient_cost_aware_path_coverage" in result["reasons"]


def test_loss_dominant_with_real_winners_queues_research_only():
    rows = _loss_sample(count=20)
    for row in rows[:2]:
        row["outcome"] = "win"
        row["net_return_pct"] = "0.50"
        row["economic_return_pct"] = "0.30"
    result = build_loss_only_parameter_candidate(
        analysis={**_analysis(count=20), "winner_count": 2, "loser_count": 18},
        analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "candidate"
    research = result["candidate"]["hypothesis"]["autonomous_evolution"]
    assert research["evidence"]["research_trigger"] == "loss_dominant_cost_aware_entry_quality_v1"
    assert research["evidence"]["closed_trades"] == 20
    assert research["evidence"]["closed_losses"] == 18
    assert research["evidence"]["winner_count"] == 2
    assert research["evidence"]["cost_aware_path_count"] == 18
    assert research["selection"]["full_closed_cohort_retained"] is True
    assert research["authority"]["execution_authority"] is False


def test_unknown_outcomes_and_mismatched_analysis_block_loss_research():
    rows = _loss_sample()
    rows[0]["outcome"] = "unknown"
    blocked = build_loss_only_parameter_candidate(
        analysis={**_analysis(), "loser_count": 22},
        analysis_run_id=uuid4(), observations=rows,
    )
    assert blocked["status"] == "skipped"
    assert "loss_research_outcome_provenance_mismatch" in blocked["reasons"]

    rows = _loss_sample()
    rows[0]["outcome"] = "win"
    blocked = build_loss_only_parameter_candidate(
        analysis=_analysis(),  # stale analyzer summary cannot be trusted
        analysis_run_id=uuid4(), observations=rows,
    )
    assert blocked["status"] == "skipped"
    assert "loss_research_outcome_provenance_mismatch" in blocked["reasons"]


def test_loss_share_below_floor_is_not_a_shortcut():
    rows = _loss_sample()
    for row in rows[:5]:
        row["outcome"] = "win"
        row["economic_return_pct"] = "0.30"
    result = build_loss_only_parameter_candidate(
        analysis={**_analysis(), "winner_count": 5, "loser_count": 18},
        analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "skipped"
    assert "loss_dominance_below_floor" in result["reasons"]


def test_all_losses_without_cost_adjusted_no_opportunity_do_not_qualify():
    rows = _loss_sample()
    for row in rows:
        row["mfe_pct"] = "1.00"
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "skipped"
    assert "losses_not_demonstrably_without_opportunity" in result["reasons"]


def test_too_few_losing_trades_fail_closed():
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(count=9),
        analysis_run_id=uuid4(),
        observations=_loss_sample(count=9),
    )
    assert result["status"] == "skipped"
    assert "insufficient_loss_only_samples" in result["reasons"]



def test_incomplete_price_path_is_not_treated_as_loss_evidence():
    rows = _loss_sample()
    for row in rows:
        row["path_data_available"] = False
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "skipped"
    assert "insufficient_cost_aware_path_coverage" in result["reasons"]


def test_forty_all_losing_trades_need_no_artificial_winners():
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(count=40), analysis_run_id=uuid4(),
        observations=_loss_sample(count=40),
    )
    assert result["status"] == "candidate"
    block = result["candidate"]["hypothesis"]["autonomous_evolution"]
    assert block["evidence_floors"]["trigger"]["no_winner_loser_inference"] is True
    assert block["evidence"]["closed_losses"] == 40

def test_loss_only_research_is_opt_in_by_default():
    from app.config import Settings

    assert Settings(_env_file=None).learning_auto_loss_research_enabled is False


def test_profit_giveback_losses_choose_exit_research_not_entry():
    rows = _loss_sample(count=23)
    for row in rows:
        row["mfe_pct"] = "3.2"  # clears possible lower TP, not parent TP 3.6%
        row["exit_reason"] = "stop_loss_exit"
        row["entry_strategy_score"] = None
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "candidate"
    block = result["candidate"]["hypothesis"]["autonomous_evolution"]
    assert block["parameter"] == "take_profit_rr"
    assert block["direction"] == "decrease"
    assert block["evidence"]["research_trigger"] == (
        "loss_only_cost_aware_profit_giveback_v1"
    )
    assert block["evidence"]["reachable_profit_giveback_count"] == 23
    assert block["selection"]["no_trade_comparator_required"] is True


def test_tiny_mfe_not_reachable_by_exit_sweep_fails_closed():
    rows = _loss_sample(count=23)
    for row in rows:
        row["mfe_pct"] = "0.5"  # clears fees but not any permitted lower TP
        row["exit_reason"] = "stop_loss_exit"
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "skipped"
    assert "insufficient_reachable_profit_givebacks" in result["reasons"]


def test_existing_take_profit_exits_cannot_fake_giveback_mechanism():
    rows = _loss_sample(count=23)
    for row in rows:
        row["mfe_pct"] = "3.2"
        row["exit_reason"] = "take_profit_exit"
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "skipped"
    assert "insufficient_reachable_profit_givebacks" in result["reasons"]


def test_entry_failure_hypothesis_has_priority_when_loss_families_mix():
    rows = _loss_sample(count=23)
    for row in rows[:3]:
        row["mfe_pct"] = "3.2"
        row["exit_reason"] = "stop_loss_exit"
    result = build_loss_only_parameter_candidate(
        analysis=_analysis(), analysis_run_id=uuid4(), observations=rows,
    )
    assert result["status"] == "candidate"
    block = result["candidate"]["hypothesis"]["autonomous_evolution"]
    assert block["parameter"] == "entry_threshold"
    assert block["evidence"]["no_opportunity_count"] == 20


def test_single_identity_reuses_persisted_research_after_first_queue():
    rows = _loss_sample()
    run_id = uuid4()

    class EvolutionRepo:
        def __init__(self):
            self.queued = None

        async def get_parameter_hypothesis_run(self, *, hypothesis_identity_fingerprint):
            if self.queued and self.queued["identity"] == hypothesis_identity_fingerprint:
                return {"id": self.queued["id"], "status": "completed"}
            return None

        async def enqueue_parameter_run(self, **kwargs):
            self.queued = {
                "id": uuid4(),
                "identity": kwargs["hypothesis_identity_fingerprint"],
            }
            return {
                "id": self.queued["id"],
                "reused": False,
            }

    class Candidates:
        def __init__(self):
            self.created = 0

        async def create_post_trade_candidate(self, **kwargs):
            self.created += 1
            return {
                "id": kwargs["candidate_id"],
                "hypothesis": kwargs["hypothesis"],
            }, True

    async def run():
        candidate_repo = Candidates()
        evolution_repo = EvolutionRepo()
        inputs = dict(
            analysis=_analysis(), analysis_run_id=run_id, observations=rows,
            dataset_fingerprint="same-evidence",
            candidate_repository=candidate_repo, evolution_repository=evolution_repo,
            loss_only_enabled=True,
        )
        first = await process_analysis_for_strategy_evolution(**inputs)
        second = await process_analysis_for_strategy_evolution(**inputs)
        return first, second, candidate_repo.created

    first, second, created = asyncio.run(run())
    assert first["status"] == "queued"
    assert second["status"] == "duplicate_hypothesis"
    assert created == 1  # no new historical job on identical evidence


def test_research_admission_quota_defers_candidate_without_enqueuing():
    sample = _loss_sample()
    run_id = uuid4()

    class Evolution:
        async def get_parameter_hypothesis_run(self, **kwargs):
            return None

        async def enqueue_parameter_run(self, **kwargs):
            assert kwargs["loss_only_admission"] is True
            return {
                "quota_blocked": True,
                "reason": "loss_research_24h_budget_exhausted",
            }

    class Candidates:
        async def create_post_trade_candidate(self, **kwargs):
            return {
                "id": kwargs["candidate_id"],
                "hypothesis": kwargs["hypothesis"],
            }, True

    response = asyncio.run(process_analysis_for_strategy_evolution(
        analysis=_analysis(),
        analysis_run_id=run_id,
        observations=sample,
        dataset_fingerprint="quota-sample",
        candidate_repository=Candidates(),
        evolution_repository=Evolution(),
        loss_only_enabled=True,
    ))
    assert response["status"] == "quota_blocked"
    assert response["reason"] == "loss_research_24h_budget_exhausted"
    assert response["execution_authority"] is False
    assert response["live_authority"] is False
