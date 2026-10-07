from app.services.selection_bias import (
    DEFLATED_SHARPE_METHOD,
    SELECTION_BIAS_EVIDENCE_VERSION,
    build_selection_bias_evidence,
    build_walk_forward_selection_bias_evidence,
)


def test_selection_bias_is_observational_and_deflates_multiple_trials() -> None:
    single = build_selection_bias_evidence(
        window_returns_pct=[1.2, 0.8, 1.4, -0.2, 0.6, 1.0, 0.4, 1.1],
        trial_count=1,
    )
    searched = build_selection_bias_evidence(
        window_returns_pct=[1.2, 0.8, 1.4, -0.2, 0.6, 1.0, 0.4, 1.1],
        trial_count=20,
    )

    assert searched["version"] == SELECTION_BIAS_EVIDENCE_VERSION
    assert searched["status"] == "READY"
    assert searched["trial_count"] == 20
    assert DEFLATED_SHARPE_METHOD == "deflated_sharpe_trial_count_proxy_v1"
    assert searched["multiple_comparisons_method"] == DEFLATED_SHARPE_METHOD
    assert float(searched["expected_max_sharpe_ratio"]) > 0
    assert float(searched["deflated_sharpe_ratio"]) < float(
        single["deflated_sharpe_ratio"]
    )
    assert searched["pbo"]["status"] == (
        "NOT_COMPUTED_MATCHED_VARIANTS_REQUIRED"
    )
    assert searched["cpcv"]["status"] == (
        "DEFERRED_COMBINATORIAL_PATHS_NOT_PERSISTED"
    )
    assert searched["authority"] == {
        "observational_only": True,
        "challenger_gate_effect": False,
        "promotion_gate_effect": False,
        "risk_guard_effect": False,
        "sizing_effect": False,
        "paper_mutation": False,
        "live_execution": False,
    }


def test_selection_bias_requires_enough_oos_windows() -> None:
    result = build_selection_bias_evidence(
        window_returns_pct=[1.0, -0.5, 0.2],
        trial_count=12,
    )

    assert result["status"] == "INSUFFICIENT_WINDOWS"
    assert result["deflated_sharpe_ratio"] is None


def test_walk_forward_adapter_reads_strategy_returns_only() -> None:
    result = build_walk_forward_selection_bias_evidence(
        [
            {"strategy": {"return_pct": "1.0"}},
            {"strategy": {"return_pct": "-0.5"}},
            {"strategy": {"return_pct": "0.7"}},
            {"strategy": {"return_pct": "0.9"}},
            {"strategy": {"return_pct": None}},
        ],
        trial_count=4,
    )

    assert result["status"] == "READY"
    assert result["observation_count"] == 4
    assert result["trial_count"] == 4
