from app.services.research_entry_hypothesis_ranking import (
    RANKING_VERSION,
    build_entry_failure_hypothesis_ranking,
)


def _context(
    *,
    symbol: str,
    window_index: int,
    poor: bool,
    support: bool,
    adverse: bool,
    primary: str,
) -> dict:
    return {
        "symbol": symbol,
        "window_index": window_index,
        "context": {
            "family_flags": {
                "POOR_RESISTANCE_ROOM": poor,
                "WEAK_SUPPORT_CONTEXT": support,
                "ADVERSE_REGIME": adverse,
            },
            "classification": {
                "primary_entry_failure": primary,
            },
        },
    }


def _backfill() -> dict:
    contexts = [
        _context(
            symbol="BTC/USD",
            window_index=1,
            poor=True,
            support=True,
            adverse=False,
            primary="POOR_RESISTANCE_ROOM",
        ),
        _context(
            symbol="BTC/USD",
            window_index=2,
            poor=True,
            support=False,
            adverse=False,
            primary="POOR_RESISTANCE_ROOM",
        ),
        _context(
            symbol="ETH/USD",
            window_index=1,
            poor=True,
            support=True,
            adverse=True,
            primary="POOR_RESISTANCE_ROOM",
        ),
        _context(
            symbol="ETH/USD",
            window_index=2,
            poor=True,
            support=False,
            adverse=False,
            primary="WEAK_SUPPORT_CONTEXT",
        ),
    ]
    return {
        "id": "b45f14ca-69a1-431e-9f04-d236d5d33641",
        "candidate_id": "5fcc47bf-e505-5b6b-be39-49e151f67853",
        "input_fingerprint": "source-input-fingerprint",
        "failure_family_coverage": [
            {
                "failure_family": "POOR_RESISTANCE_ROOM",
                "eligible_trades": 4,
                "covered_trades": 4,
                "tagged_trades": 4,
                "coverage_rate": "1.00000000",
                "coverage_gate_passed": True,
                "hypothesis_eligible": True,
            },
            {
                "failure_family": "WEAK_SUPPORT_CONTEXT",
                "eligible_trades": 4,
                "covered_trades": 4,
                "tagged_trades": 2,
                "coverage_rate": "1.00000000",
                "coverage_gate_passed": True,
                "hypothesis_eligible": True,
            },
            {
                "failure_family": "ADVERSE_REGIME",
                "eligible_trades": 4,
                "covered_trades": 4,
                "tagged_trades": 1,
                "coverage_rate": "1.00000000",
                "coverage_gate_passed": True,
                "hypothesis_eligible": True,
            },
            {
                "failure_family": "LATE_ENTRY",
                "eligible_trades": 4,
                "covered_trades": 0,
                "tagged_trades": 0,
                "coverage_rate": "0.00000000",
                "coverage_gate_passed": False,
                "hypothesis_eligible": False,
            },
        ],
        "trade_contexts": contexts,
    }


def test_ranking_selects_prevalent_cross_symbol_family() -> None:
    result = build_entry_failure_hypothesis_ranking(
        backfill=_backfill()
    )

    assert result["run"]["ranking_version"] == RANKING_VERSION
    assert result["summary"][
        "selected_failure_family"
    ] == "POOR_RESISTANCE_ROOM"
    assert result["rankings"][0]["rank"] == 1
    assert result["rankings"][0][
        "failure_family"
    ] == "POOR_RESISTANCE_ROOM"
    assert result["rankings"][0][
        "cross_symbol_replicated"
    ] is True
    assert result["rankings"][0][
        "window_replication_rate"
    ] == "1.00000000"


def test_coverage_gate_excludes_unsupported_family() -> None:
    result = build_entry_failure_hypothesis_ranking(
        backfill=_backfill()
    )
    late = result["family_index"]["LATE_ENTRY"]

    assert late["rank"] is None
    assert late["hypothesis_eligible"] is False
    assert result["summary"][
        "hypothesis_eligible_count"
    ] == 3


def test_ranking_has_no_execution_or_mutation_authority() -> None:
    result = build_entry_failure_hypothesis_ranking(
        backfill=_backfill()
    )

    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "automatic_counterfactual_start_allowed": False,
        "production_threshold_selection_allowed": False,
        "promotion_allowed": False,
        "live_execution_allowed": False,
    }
    assert result["summary"]["next_stage"] == (
        "single_rule_counterfactual_design"
    )


def test_stability_reports_symbol_difference_and_window_dispersion() -> None:
    backfill = _backfill()
    backfill["failure_family_coverage"][0]["tagged_trades"] = 3
    backfill["trade_contexts"][-1]["context"]["family_flags"][
        "POOR_RESISTANCE_ROOM"
    ] = False

    result = build_entry_failure_hypothesis_ranking(
        backfill=backfill
    )
    poor = result["family_index"]["POOR_RESISTANCE_ROOM"]
    stability = poor["replication"]["stability"]

    assert poor["cross_symbol_replicated"] is True
    assert stability["diagnostic_only"] is True
    assert stability["thresholds_applied"] is False
    assert stability["btc_eth_rate_difference"] == {
        "comparison_status": "available",
        "symbols": ["BTC/USD", "ETH/USD"],
        "btc_covered_trades": 2,
        "eth_covered_trades": 2,
        "tag_rate_abs_difference": "0.50000000",
        "primary_rate_abs_difference": "0.50000000",
    }
    assert stability["window_tag_rate"] == {
        "comparison_status": "available",
        "slice_count": 4,
        "minimum_covered_trades": 1,
        "maximum_covered_trades": 1,
        "median": "1.00000000",
        "min": "0.00000000",
        "max": "1.00000000",
        "spread": "1.00000000",
    }


def test_stability_fails_closed_when_slices_are_missing() -> None:
    backfill = _backfill()
    backfill["trade_contexts"] = [
        backfill["trade_contexts"][0]
    ]
    backfill["failure_family_coverage"][0].update(
        {
            "eligible_trades": 1,
            "covered_trades": 1,
            "tagged_trades": 1,
            "coverage_rate": "1.00000000",
        }
    )

    result = build_entry_failure_hypothesis_ranking(
        backfill=backfill
    )
    poor = result["family_index"]["POOR_RESISTANCE_ROOM"]
    stability = poor["replication"]["stability"]

    assert stability["btc_eth_rate_difference"][
        "comparison_status"
    ] == "insufficient_symbol_slices"
    assert stability["btc_eth_rate_difference"][
        "tag_rate_abs_difference"
    ] is None
    assert stability["symbol_tag_rate"][
        "comparison_status"
    ] == "insufficient_slices"
    assert stability["symbol_tag_rate"]["spread"] is None
    assert stability["window_tag_rate"][
        "comparison_status"
    ] == "insufficient_slices"
    assert stability["window_tag_rate"]["spread"] is None


def test_stability_diagnostics_do_not_change_ranking_authority() -> None:
    result = build_entry_failure_hypothesis_ranking(
        backfill=_backfill()
    )

    assert result["summary"]["rank_basis"] == [
        "coverage_gate_required",
        "hypothesis_eligible_required",
        "tag_rate_desc",
        "primary_rate_desc",
        "cross_symbol_replicated_desc",
        "symbol_replication_rate_desc",
        "window_replication_rate_desc",
        "coverage_rate_desc",
        "tagged_trades_desc",
    ]
    assert result["authority"][
        "candidate_creation_allowed"
    ] is False
    assert result["authority"]["paper_mutation_allowed"] is False
    assert result["authority"]["promotion_allowed"] is False
    assert result["authority"]["live_execution_allowed"] is False
