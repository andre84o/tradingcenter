from __future__ import annotations

from copy import deepcopy

import pytest

from app.services.learning_decision_layer import (
    BOTH,
    ENTRY_PROBLEM,
    EXIT_PROBLEM,
    INSUFFICIENT,
    INSUFFICIENT_DATA,
    NO_CLEAR_FAILURE,
    SUPPORTED_NO_PROBLEM,
    SUPPORTED_PROBLEM,
    _fingerprint,
    combine_evidence_states,
    run_learning_decision_layer,
)


ENTRY_CF_ID = "e5340d11-43f0-455e-92dc-691f45c11ba5"
ENTRY_AUDIT_ID = "85e67c7b-13d6-494e-88d2-501394434e49"
LOSS_PATH_ID = "370e5054-0449-4254-b6de-9de6ab82fbf9"
REPLAY_ID = "bf12518d-41a8-4ec8-8180-ad1a43755a6a"


@pytest.mark.parametrize(
    ("entry", "exit_status", "expected"),
    [
        (SUPPORTED_PROBLEM, SUPPORTED_PROBLEM, BOTH),
        (SUPPORTED_PROBLEM, SUPPORTED_NO_PROBLEM, ENTRY_PROBLEM),
        (SUPPORTED_PROBLEM, INSUFFICIENT, ENTRY_PROBLEM),
        (SUPPORTED_NO_PROBLEM, SUPPORTED_PROBLEM, EXIT_PROBLEM),
        (SUPPORTED_NO_PROBLEM, SUPPORTED_NO_PROBLEM, NO_CLEAR_FAILURE),
        (SUPPORTED_NO_PROBLEM, INSUFFICIENT, INSUFFICIENT_DATA),
        (INSUFFICIENT, SUPPORTED_PROBLEM, EXIT_PROBLEM),
        (INSUFFICIENT, SUPPORTED_NO_PROBLEM, INSUFFICIENT_DATA),
        (INSUFFICIENT, INSUFFICIENT, INSUFFICIENT_DATA),
    ],
)
def test_decision_matrix_is_frozen(
    entry: str,
    exit_status: str,
    expected: str,
) -> None:
    assert combine_evidence_states(
        entry_status=entry,
        exit_status=exit_status,
    ) == expected


def _entry_counterfactual() -> dict:
    variants = []
    for index in range(30):
        variants.append(
            {
                "variant_id": f"variant-{index}",
                "rule_evidence_status": (
                    "RULE_CANNOT_BE_RELIABLY_EVALUATED"
                ),
            }
        )
    return {
        "analyzer_version": "entry-counterfactual-research-v1",
        "lineage": "momentum-day",
        "winner_count": 0,
        "loser_count": 11,
        "flat_count": 0,
        "variants": variants,
    }


def _entry_audit(entry_cf: dict) -> dict:
    return {
        "analyzer_version": "entry-baseline-exclusion-audit-v1",
        "lineage": "momentum-day",
        "observation_start": "2026-09-26T07:11:11+00:00",
        "observation_end": "2026-10-03T07:17:43+00:00",
        "source_entry_counterfactual_run_id": ENTRY_CF_ID,
        "source_result_fingerprint": _fingerprint(entry_cf),
        "universe": {
            "exclusion_rate": "0.54166667",
        },
        "outcome_composition": {
            "all_known_outcomes": {
                "winners": 0,
                "losers": 24,
                "flats": 0,
                "total": 24,
            },
            "excluded_all": {
                "winners": 0,
                "losers": 13,
                "flats": 0,
                "total": 13,
            },
        },
    }


def _loss_path() -> dict:
    return {
        "analyzer_version": "loss-path-failure-analyzer-v1",
        "lineage": "momentum-day",
        "primary_failure_counts": {
            "PROFIT_GIVEBACK_LOSS": 8,
            "NO_OPPORTUNITY_LOSS": 14,
        },
    }


def _replay(loss_path: dict) -> dict:
    return {
        "analyzer_version": "fixed-entry-counterfactual-replay-v1",
        "lineage": "momentum-day",
        "source_analysis_run_id": LOSS_PATH_ID,
        "source_result_fingerprint": _fingerprint(loss_path),
        "trade_count": 8,
        "variant_count": 35,
        "ranking_scope": (
            "loss_only_hypothesis_recovery_not_strategy_selection"
        ),
        "next_stage": "full_historical_walk_forward_required",
        "variant_recovery_ranking": [
            {
                "variant_id": "take_profit:t1.50",
                "trades_improved": 6,
                "trades_worsened": 0,
            }
        ],
    }


def _run() -> dict:
    entry_cf = _entry_counterfactual()
    entry_audit = _entry_audit(entry_cf)
    loss_path = _loss_path()
    replay = _replay(loss_path)
    return run_learning_decision_layer(
        entry_counterfactual_run_id=ENTRY_CF_ID,
        entry_counterfactual_result=entry_cf,
        entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
        entry_baseline_audit_result=entry_audit,
        loss_path_run_id=LOSS_PATH_ID,
        loss_path_result=loss_path,
        fixed_entry_replay_run_id=REPLAY_ID,
        fixed_entry_replay_result=replay,
    )


def test_current_like_evidence_resolves_to_insufficient_data() -> None:
    result = _run()

    assert result["entry_evidence"]["status"] == INSUFFICIENT
    assert "zero_winner_sample" in result[
        "entry_evidence"
    ]["reasons"]
    assert "zero_winner_sample_in_full_paper_universe" in result[
        "entry_evidence"
    ]["reasons"]
    assert result["exit_evidence"]["status"] == INSUFFICIENT
    assert "loss_only_replay_selection_biased" in result[
        "exit_evidence"
    ]["reasons"]
    assert result["exit_evidence"][
        "problem_signal_present"
    ] is True
    assert result["learning_decision_status"] == INSUFFICIENT_DATA
    assert result["unresolved_dimensions"] == ["entry", "exit"]
    assert result["next_stage"] == "stop_and_review_learning_loop"


def test_entry_can_be_supported_problem_without_selecting_threshold() -> None:
    entry_cf = _entry_counterfactual()
    entry_cf["winner_count"] = 5
    entry_cf["loser_count"] = 6
    for row in entry_cf["variants"]:
        row["rule_evidence_status"] = "RULE_TESTED_NOT_BENEFICIAL"
    entry_cf["variants"][3]["rule_evidence_status"] = (
        "RULE_TESTED_BENEFICIAL"
    )

    audit = _entry_audit(entry_cf)
    audit["outcome_composition"]["all_known_outcomes"].update(
        {
            "winners": 5,
            "losers": 19,
            "total": 24,
        }
    )

    loss_path = _loss_path()
    replay = _replay(loss_path)
    result = run_learning_decision_layer(
        entry_counterfactual_run_id=ENTRY_CF_ID,
        entry_counterfactual_result=entry_cf,
        entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
        entry_baseline_audit_result=audit,
        loss_path_run_id=LOSS_PATH_ID,
        loss_path_result=loss_path,
        fixed_entry_replay_run_id=REPLAY_ID,
        fixed_entry_replay_result=replay,
    )

    assert result["entry_evidence"]["status"] == SUPPORTED_PROBLEM
    assert result["entry_evidence"]["beneficial_variant_ids"] == [
        "variant-3"
    ]
    assert result["learning_decision_status"] == ENTRY_PROBLEM
    assert result["authority"][
        "production_threshold_selection_allowed"
    ] is False


def test_entry_all_not_beneficial_is_supported_no_problem() -> None:
    entry_cf = _entry_counterfactual()
    entry_cf["winner_count"] = 5
    entry_cf["loser_count"] = 6
    for row in entry_cf["variants"]:
        row["rule_evidence_status"] = "RULE_TESTED_NOT_BENEFICIAL"

    audit = _entry_audit(entry_cf)
    audit["outcome_composition"]["all_known_outcomes"].update(
        {
            "winners": 5,
            "losers": 19,
            "total": 24,
        }
    )

    loss_path = _loss_path()
    replay = _replay(loss_path)
    result = run_learning_decision_layer(
        entry_counterfactual_run_id=ENTRY_CF_ID,
        entry_counterfactual_result=entry_cf,
        entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
        entry_baseline_audit_result=audit,
        loss_path_run_id=LOSS_PATH_ID,
        loss_path_result=loss_path,
        fixed_entry_replay_run_id=REPLAY_ID,
        fixed_entry_replay_result=replay,
    )

    assert (
        result["entry_evidence"]["status"]
        == SUPPORTED_NO_PROBLEM
    )
    assert result["learning_decision_status"] == INSUFFICIENT_DATA


def test_excluded_winners_force_entry_insufficient() -> None:
    entry_cf = _entry_counterfactual()
    entry_cf["winner_count"] = 2
    entry_cf["loser_count"] = 9
    for row in entry_cf["variants"]:
        row["rule_evidence_status"] = "RULE_TESTED_NOT_BENEFICIAL"

    audit = _entry_audit(entry_cf)
    audit["outcome_composition"]["all_known_outcomes"].update(
        {
            "winners": 5,
            "losers": 19,
            "total": 24,
        }
    )
    audit["outcome_composition"]["excluded_all"].update(
        {
            "winners": 3,
            "losers": 10,
            "total": 13,
        }
    )

    loss_path = _loss_path()
    replay = _replay(loss_path)
    result = run_learning_decision_layer(
        entry_counterfactual_run_id=ENTRY_CF_ID,
        entry_counterfactual_result=entry_cf,
        entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
        entry_baseline_audit_result=audit,
        loss_path_run_id=LOSS_PATH_ID,
        loss_path_result=loss_path,
        fixed_entry_replay_run_id=REPLAY_ID,
        fixed_entry_replay_result=replay,
    )

    assert result["entry_evidence"]["status"] == INSUFFICIENT
    assert "excluded_winner_episodes_present" in result[
        "entry_evidence"
    ]["reasons"]


def test_provenance_mismatch_fails_closed() -> None:
    entry_cf = _entry_counterfactual()
    audit = _entry_audit(entry_cf)
    audit["source_entry_counterfactual_run_id"] = "wrong"
    loss_path = _loss_path()
    replay = _replay(loss_path)

    with pytest.raises(
        ValueError,
        match="does not reference",
    ):
        run_learning_decision_layer(
            entry_counterfactual_run_id=ENTRY_CF_ID,
            entry_counterfactual_result=entry_cf,
            entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
            entry_baseline_audit_result=audit,
            loss_path_run_id=LOSS_PATH_ID,
            loss_path_result=loss_path,
            fixed_entry_replay_run_id=REPLAY_ID,
            fixed_entry_replay_result=replay,
        )


def test_source_fingerprint_mismatch_fails_closed() -> None:
    entry_cf = _entry_counterfactual()
    audit = _entry_audit(entry_cf)
    loss_path = _loss_path()
    replay = _replay(loss_path)
    replay["source_result_fingerprint"] = "wrong"

    with pytest.raises(
        ValueError,
        match="source fingerprint",
    ):
        run_learning_decision_layer(
            entry_counterfactual_run_id=ENTRY_CF_ID,
            entry_counterfactual_result=entry_cf,
            entry_baseline_audit_run_id=ENTRY_AUDIT_ID,
            entry_baseline_audit_result=audit,
            loss_path_run_id=LOSS_PATH_ID,
            loss_path_result=loss_path,
            fixed_entry_replay_run_id=REPLAY_ID,
            fixed_entry_replay_result=replay,
        )


def test_layer_has_no_downstream_authority() -> None:
    result = _run()

    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "risk_guard_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "production_threshold_selection_allowed": False,
        "automatic_experiment_start_allowed": False,
        "historical_walk_forward_start_allowed": False,
        "promotion_allowed": False,
        "live_execution_allowed": False,
    }
