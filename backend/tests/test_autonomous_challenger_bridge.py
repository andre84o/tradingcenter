from __future__ import annotations

import asyncio
from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from app.services.autonomous_challenger_bridge import (
    BLOCKED,
    LOCKED_VALIDATION_ORDER,
    READY,
    WAITING,
    build_bridge_input,
    evaluate_challenger_readiness,
    process_autonomous_challenger_bridge_once,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.research_validation import challenger_eligibility
from app.services.strategy_baseline import get_strategy_baseline
from tests.autonomous_evolution_fixtures import walk_forward_summary


def _settings():
    return SimpleNamespace(
        research_challenger_min_windows=4,
        research_challenger_min_trades=10,
        research_challenger_max_drawdown_pct=Decimal("20"),
    )


def parameter_run(
    *,
    classification: str = "SUCCESS",
    child_returns: list[str] | None = None,
    regime_delta: str = "0.2",
    purge_minutes: int = 1440,
    child_value: float = 0.273,
) -> dict:
    parent = deepcopy(get_strategy_baseline("momentum-day").genome)
    child = deepcopy(parent)
    child["entry_threshold"] = child_value
    child_fp = canonical_fingerprint(child)
    key = child_fp[:16]
    child_version = f"auto-momentum-day-{child_fp[:16]}"
    returns = child_returns or ["0.7", "0.6", "0.8", "0.5", "0.7", "0.4"]
    summaries = {
        symbol: walk_forward_summary(returns=returns)
        for symbol in ("BTC/USD", "ETH/USD")
    }
    eligibility = challenger_eligibility(
        per_symbol={
            symbol: {"walk_forward": summary}
            for symbol, summary in summaries.items()
        },
        settings=_settings(),
    )
    protocol = {
        "train_days": 365,
        "test_days": 90,
        "purge_minutes": purge_minutes,
        "embargo_days": 7,
    }
    plan = {
        "lineage": "momentum-day",
        "strategy_type": "weighted_signal_v1",
        "plan_fingerprint": "p" * 64,
        "backtest_mode": "faithful",
        "symbols": ["BTC/USD", "ETH/USD"],
        "parent": {
            "genome": parent,
            "genome_fingerprint": canonical_fingerprint(parent),
            "source": "seed",
        },
        "variants": [
            {
                "variant_key": key,
                "genome": child,
                "genome_fingerprint": child_fp,
                "strategy_version": child_version,
                "mutation": {
                    "parameter": "entry_threshold",
                    "parent_value": "0.26",
                    "child_value": "0.273",
                    "changed_paths": ["entry_threshold"],
                },
            }
        ],
        "validation_protocols": {
            stage: {
                symbol: {**protocol, "symbol": symbol}
                for symbol in ("BTC/USD", "ETH/USD")
            }
            for stage in ("discovery", "holdout")
        },
        "execution_protocol": {"fee_bps": "40"},
    }
    stage_results = {
        symbol: {
            key: {
                "experiment_id": str(uuid4()),
                "summary": summaries[symbol],
            },
            "parent": {"experiment_id": str(uuid4())},
        }
        for symbol in ("BTC/USD", "ETH/USD")
    }
    comparison = {
        "classification": classification,
        "selected_variant_key": key,
        "child_strategy_version": child_version,
        "comparison_fingerprint": "c" * 64,
        "holdout_per_symbol": {
            "BTC/USD": {"positive": True},
            "ETH/USD": {"positive": True},
        },
        "holdout_child_challenger_gate": eligibility,
        "regime_paired_deltas": {
            "bull:normal": {
                "paired_windows": 4,
                "mean_child_minus_parent_return_pct": "0.3",
            },
            "bear:high": {
                "paired_windows": 4,
                "mean_child_minus_parent_return_pct": regime_delta,
            },
        },
        "selection_trial_count": 4,
    }
    return {
        "id": uuid4(),
        "evolution_track": "parameter_genome",
        "source_candidate_id": uuid4(),
        "hypothesis_identity_fingerprint": "h" * 64,
        "trigger_fingerprint": "t" * 64,
        "synthesis_fingerprint": "s" * 64,
        "artifacts": {
            "p1_plan": plan,
            "p2_discovery": {"results": deepcopy(stage_results)},
            "p3_selection": {
                "selected_variant_key": key,
                "selection_trial_count": 4,
            },
            "p4_holdout": {"results": deepcopy(stage_results)},
            "p5_comparison": comparison,
            "p6_evidence_policy": {"status": "EVIDENCE_SUPPORTED"},
        },
    }


def _supported(bridge_input: dict) -> dict:
    return {
        "id": 7,
        "status": "EVIDENCE_SUPPORTED",
        "lineage": bridge_input["lineage"],
        "strategy_version": bridge_input["child"]["strategy_version"],
    }


def test_full_valid_evidence_is_ready() -> None:
    bridge_input = build_bridge_input(parameter_run())
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=_supported(bridge_input),
    )
    assert readiness["status"] == READY
    assert [gate["gate"] for gate in readiness["gates"]] == list(
        LOCKED_VALIDATION_ORDER
    )
    assert all(gate["passed"] for gate in readiness["gates"])
    assert readiness["live_authority"] is False
    assert readiness["execution_authority"] is False


def test_failed_and_inconclusive_never_become_challengers() -> None:
    for classification in ("FAILED_SUCCESS_CRITERIA", "INCONCLUSIVE"):
        bridge_input = build_bridge_input(
            parameter_run(classification=classification)
        )
        readiness = evaluate_challenger_readiness(
            bridge_input=bridge_input,
            evidence_policy=_supported(bridge_input),
        )
        assert readiness["status"] == BLOCKED
        assert readiness["first_failed_gate"] == "historical_success"


def test_success_without_evidence_policy_waits() -> None:
    bridge_input = build_bridge_input(parameter_run())
    missing = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=None,
    )
    assert missing["status"] == WAITING
    assert missing["reason"] == "awaiting_evidence_policy"

    not_enough = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy={
            **_supported(bridge_input),
            "status": "NOT_ENOUGH_EVIDENCE",
        },
    )
    assert not_enough["status"] == WAITING

    blocked = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy={
            **_supported(bridge_input),
            "status": "DATA_QUALITY_BLOCKED",
        },
    )
    assert blocked["status"] == BLOCKED


def test_parent_lineage_evidence_cannot_support_child() -> None:
    bridge_input = build_bridge_input(parameter_run())
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy={
            **_supported(bridge_input),
            "strategy_version": "momentum-day",
        },
    )
    assert readiness["status"] != READY
    gate = readiness["gates"][-1]
    assert gate["exact_identity"] is False


def test_regime_degradation_blocks_success() -> None:
    bridge_input = build_bridge_input(parameter_run(regime_delta="-0.1"))
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=_supported(bridge_input),
    )
    assert readiness["status"] == BLOCKED
    assert readiness["first_failed_gate"] == "regime_safety"


def test_missing_purge_blocks_success() -> None:
    bridge_input = build_bridge_input(parameter_run(purge_minutes=0))
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=_supported(bridge_input),
    )
    assert readiness["status"] == BLOCKED
    assert readiness["first_failed_gate"] == "purged_walk_forward"


def test_non_positive_median_window_blocks_consistency() -> None:
    bridge_input = build_bridge_input(
        parameter_run(
            child_returns=["2.5", "-0.1", "-0.2", "-0.1", "2.0", "-0.3"]
        )
    )
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=_supported(bridge_input),
    )
    assert readiness["status"] == BLOCKED
    assert readiness["first_failed_gate"] == "consistency"


def test_rule_track_research_gate_is_not_runtime_representable() -> None:
    parent = deepcopy(get_strategy_baseline("momentum-day").genome)
    run = {
        "id": uuid4(),
        "evolution_track": "rule_knowledge",
        "artifacts": {
            "d4_test_plan": {
                "plan_fingerprint": "p" * 64,
                "provenance": {"knowledge_item_ids": ["k1"]},
            },
            "e1_parent_binding": {
                "parent": {
                    "lineage": "momentum-day",
                    "strategy_type": "weighted_signal_v1",
                    "immutable_parent_genome": parent,
                    "parent_genome_fingerprint": canonical_fingerprint(
                        parent
                    ),
                    "strategy_version_id": str(uuid4()),
                }
            },
            "e2_child_candidate": {
                "child": {
                    "immutable_child_genome": parent,
                    "child_behavior_fingerprint": "b" * 64,
                    "research_entry_gate_spec": {"spec_fingerprint": "g"},
                },
                "mutation": {"rule_subject_key": "rsi"},
            },
            "e3_execution_contract": {
                "provenance": {"execution_mode": "research"},
                "run_pairs": [],
            },
            "e4_comparison": {"classification": "SUCCESS"},
        },
    }
    bridge_input = build_bridge_input(run)
    assert bridge_input["source"]["source_knowledge_item_ids"] == ["k1"]
    readiness = evaluate_challenger_readiness(
        bridge_input=bridge_input,
        evidence_policy=None,
    )
    assert readiness["status"] == BLOCKED
    assert readiness["first_failed_gate"] == "replay_runtime_faithful"
    reasons = readiness["gates"][1]["reasons"]
    assert "runtime_unsupported_research_entry_gate" in reasons


def test_bridge_is_inert_when_flag_disabled() -> None:
    class _Repository:
        async def list_bridge_candidates(self, **kwargs):
            raise AssertionError("disabled bridge must not scan runs")

    result = asyncio.run(
        process_autonomous_challenger_bridge_once(
            settings=SimpleNamespace(
                research_auto_challenger_enabled=False,
                database_url="postgresql://example/test",
            ),
            evolution_repository=_Repository(),
            proposal_service=object(),
        )
    )
    assert result == {
        "created": 0,
        "existing": 0,
        "waiting": 0,
        "blocked": 0,
    }


def test_bridge_logs_decision_once_per_state_change(capsys) -> None:
    run = parameter_run()

    class _Repository:
        def __init__(self) -> None:
            self.recorded: list[dict] = []

        async def list_bridge_candidates(self, **kwargs):
            return [run]

        async def record_bridge_decision(self, *, run_id, decision):
            self.recorded.append(decision)
            run["artifacts"]["autonomous_bridge"] = decision

    class _Proposal:
        async def create_from_autonomous_evolution(self, *, bridge_input):
            return {
                "created": False,
                "status": WAITING,
                "reason": "awaiting_evidence_policy",
            }

    repository = _Repository()
    settings = SimpleNamespace(
        research_auto_challenger_enabled=True,
        database_url="postgresql://example/test",
    )
    for _ in range(3):
        counts = asyncio.run(
            process_autonomous_challenger_bridge_once(
                settings=settings,
                evolution_repository=repository,
                proposal_service=_Proposal(),
            )
        )
        assert counts["waiting"] == 1
    # decided_at is refreshed (hourly re-check cadence for WAITING) but the
    # unchanged decision is logged only once.
    assert len(repository.recorded) == 3
    assert all(item == repository.recorded[0] for item in repository.recorded)
    assert repository.recorded[0]["live_authority"] is False
    logged = [
        line
        for line in capsys.readouterr().out.splitlines()
        if "autonomous_challenger_bridge " in line
    ]
    assert len(logged) == 1
    assert "status=WAITING" in logged[0]


def test_bridge_transient_error_is_not_a_terminal_decision() -> None:
    run = parameter_run()
    recorded: list[dict] = []

    class _Repository:
        async def list_bridge_candidates(self, **kwargs):
            return [run]

        async def record_bridge_decision(self, **kwargs):
            recorded.append(kwargs)

    class _Proposal:
        async def create_from_autonomous_evolution(self, *, bridge_input):
            raise RuntimeError("connection reset")

    counts = asyncio.run(
        process_autonomous_challenger_bridge_once(
            settings=SimpleNamespace(
                research_auto_challenger_enabled=True,
                database_url="postgresql://example/test",
            ),
            evolution_repository=_Repository(),
            proposal_service=_Proposal(),
        )
    )
    assert recorded == []
    assert counts == {"created": 0, "existing": 0, "waiting": 0, "blocked": 0}
