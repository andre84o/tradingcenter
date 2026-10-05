from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
)
from app.services.research_candidate_entry_counterfactual import (
    ResearchCandidateEntryCounterfactualError,
    _checkpoint_trades,
    _distance_only_variants,
    _validate_ranking,
    evaluate_resistance_room_entries,
)


def _ranking() -> dict:
    return {
        "id": (
            "11111111-1111-4111-8111-111111111111"
        ),
        "selected_failure_family": (
            "POOR_RESISTANCE_ROOM"
        ),
        "result_fingerprint": (
            "ranking-fingerprint"
        ),
        "rankings": [
            {
                "rank": 1,
                "failure_family": (
                    "POOR_RESISTANCE_ROOM"
                ),
                "hypothesis": (
                    "Insufficient resistance room "
                    "at entry."
                ),
                "proposed_test": {
                    "rule_family": (
                        "resistance_room_gate"
                    ),
                    "test_design": (
                        "single_rule_counterfactual"
                    ),
                    "threshold_selection": (
                        "frozen_grid_required"
                    ),
                    "parameter_selected": False,
                    "causal_evidence_strength": (
                        "not_tested"
                    ),
                },
            }
        ],
    }


def _entry(
    *,
    key: str,
    outcome: str,
    return_pct: str,
    room_pct: str | None,
) -> dict:
    return {
        "trade_key": key,
        "symbol": "BTC/USD",
        "window_index": 1,
        "opened_at": (
            "2026-01-01T00:00:00+00:00"
        ),
        "calendar_period": "2026-01",
        "primary_regime": "trend_up",
        "actual_outcome": outcome,
        "actual_net_return_pct": return_pct,
        "context_available": True,
        "resistance_present": (
            room_pct is not None
        ),
        "resistance_room_pct": room_pct,
        "resistance_strength": None,
        "reconstruction_status": (
            "reconstructed"
        ),
        "lookahead_check_passed": True,
    }


def test_counterfactual_accepts_only_rank_one_resistance_room() -> None:
    selected = _validate_ranking(_ranking())
    assert (
        selected["failure_family"]
        == "POOR_RESISTANCE_ROOM"
    )

    wrong = _ranking()
    wrong["selected_failure_family"] = (
        "WEAK_SUPPORT_CONTEXT"
    )
    with pytest.raises(
        ResearchCandidateEntryCounterfactualError,
        match="POOR_RESISTANCE_ROOM",
    ):
        _validate_ranking(wrong)


def test_frozen_grid_is_distance_only_single_rule() -> None:
    variants = _distance_only_variants()

    assert len(variants) == 6
    assert [
        row["distance_threshold_pct"]
        for row in variants
    ] == [
        "0.05000000",
        "0.10000000",
        "0.15000000",
        "0.25000000",
        "0.50000000",
        "0.85000000",
    ]
    assert all(
        row["family"] == "distance_only"
        for row in variants
    )
    assert all(
        row["strength_threshold"] is None
        for row in variants
    )


def test_winner_and_loser_are_both_scored() -> None:
    result = evaluate_resistance_room_entries(
        [
            _entry(
                key="loss",
                outcome="loss",
                return_pct="-1",
                room_pct="0.08",
            ),
            _entry(
                key="win",
                outcome="win",
                return_pct="1",
                room_pct="0.30",
            ),
        ]
    )
    variant = next(
        row
        for row in result["variants"]
        if (
            row["variant_id"]
            == "distance_only:X=0.10"
        )
    )

    assert variant["blocked_losers"] == 1
    assert variant["blocked_winners"] == 0
    assert variant["accepted_winners"] == 1
    assert (
        variant["rule_evidence_status"]
        == RULE_TESTED_BENEFICIAL
    )


def test_no_winner_sample_fails_closed() -> None:
    result = evaluate_resistance_room_entries(
        [
            _entry(
                key="loss-1",
                outcome="loss",
                return_pct="-1",
                room_pct="0.01",
            ),
            _entry(
                key="loss-2",
                outcome="loss",
                return_pct="-2",
                room_pct="0.20",
            ),
        ]
    )
    variant = next(
        row
        for row in result["variants"]
        if (
            row["variant_id"]
            == "distance_only:X=0.10"
        )
    )

    assert variant["winner_sample_size"] == 0
    assert (
        variant["false_positive_block_rate"]
        is None
    )
    assert (
        variant["rule_evidence_status"]
        == RULE_CANNOT_BE_RELIABLY_EVALUATED
    )


def test_checkpoint_trade_universe_includes_winners_and_losers() -> None:
    rows = [
        {
            "checkpoint_kind": "walk_forward",
            "symbol": "BTC/USD",
            "window_index": 1,
            "payload": {
                "result": {
                    "strategy": {
                        "symbol": "BTC/USD",
                        "trade_audit": [
                            {
                                "entry_time": (
                                    "2026-01-01T00:00:00+00:00"
                                ),
                                "exit_time": (
                                    "2026-01-01T01:00:00+00:00"
                                ),
                                "entry_fill_price_usd": (
                                    "100"
                                ),
                                "quantity": "1",
                                "net_pnl_usd": "2",
                            },
                            {
                                "entry_time": (
                                    "2026-01-02T00:00:00+00:00"
                                ),
                                "exit_time": (
                                    "2026-01-02T01:00:00+00:00"
                                ),
                                "entry_fill_price_usd": (
                                    "100"
                                ),
                                "quantity": "1",
                                "net_pnl_usd": "-1",
                            },
                        ],
                    }
                }
            },
        }
    ]

    trades, counts = _checkpoint_trades(rows)

    assert len(trades) == 2
    assert {
        row["actual_outcome"]
        for row in trades
    } == {"win", "loss"}
    assert counts == {
        "skipped_missing_entry": 0,
        "skipped_missing_return": 0,
    }
    assert (
        Decimal(
            trades[0]["actual_net_return_pct"]
        )
        == Decimal("2")
    )
    assert (
        Decimal(
            trades[1]["actual_net_return_pct"]
        )
        == Decimal("-1")
    )


def test_runner_is_read_only_and_has_no_downstream_authority() -> None:
    from pathlib import Path

    backend_root = (
        Path(__file__).resolve().parents[1]
    )
    source = (
        backend_root
        / "scripts/"
        "run_research_candidate_entry_counterfactual.py"
    ).read_text(encoding="utf-8")

    assert "save_" not in source
    assert "create_candidate" not in source
    assert "paper_mutation" not in source
    assert "promotion" not in source
