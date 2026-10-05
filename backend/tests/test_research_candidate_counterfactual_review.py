from __future__ import annotations

from app.services.entry_counterfactual_research import (
    RULE_TESTED_BENEFICIAL,
)
from app.services.research_candidate_counterfactual_review import (
    REVIEW_READY_FOR_RULE_DECISION,
    ResearchCandidateCounterfactualReviewError,
    build_counterfactual_result_review,
)
from app.services.research_candidate_entry_counterfactual import (
    ANALYZER_VERSION as SOURCE_ANALYZER_VERSION,
    evaluate_resistance_room_entries,
)


def _entry(
    *,
    symbol: str,
    window_index: int,
    trade_id: str,
    outcome: str,
    return_pct: str,
    room_pct: str | None,
) -> dict:
    return {
        "trade_key": trade_id,
        "symbol": symbol,
        "window_index": window_index,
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
        "reconstruction_status": "reconstructed",
        "lookahead_check_passed": True,
    }


def _good_window(
    *,
    symbol: str,
    window_index: int,
    prefix: str,
    losses: int = 4,
) -> list[dict]:
    rows = [
        _entry(
            symbol=symbol,
            window_index=window_index,
            trade_id=f"{prefix}-loss-{index}",
            outcome="loss",
            return_pct="-1",
            room_pct="0.08",
        )
        for index in range(losses)
    ]
    rows.append(
        _entry(
            symbol=symbol,
            window_index=window_index,
            trade_id=f"{prefix}-win",
            outcome="win",
            return_pct="1",
            room_pct="0.30",
        )
    )
    return rows


def _source(entries: list[dict]) -> dict:
    evaluated = evaluate_resistance_room_entries(
        entries
    )
    aggregate = next(
        row
        for row in evaluated["variants"]
        if (
            row["variant_id"]
            == "distance_only:X=0.10"
        )
    )
    assert (
        aggregate["rule_evidence_status"]
        == RULE_TESTED_BENEFICIAL
    )
    return {
        "analyzer_version": SOURCE_ANALYZER_VERSION,
        "candidate_id": (
            "5fcc47bf-e505-5b6b-be39-49e151f67853"
        ),
        "ranking_run_id": (
            "95be9fe8-4b2b-4c12-a563-ea66f0c39aee"
        ),
        "selected_failure_family": (
            "POOR_RESISTANCE_ROOM"
        ),
        "rule_family": "resistance_room_gate",
        "input_fingerprint": "source-fingerprint",
        "frozen_grid": {
            "distance_thresholds_pct": [
                "0.05000000",
                "0.10000000",
                "0.15000000",
                "0.25000000",
                "0.50000000",
                "0.85000000",
            ]
        },
        "variants": evaluated["variants"],
        "entries": entries,
        "authority": {
            "execution_authority": False,
            "paper_mutation_allowed": False,
            "candidate_creation_allowed": False,
            "production_threshold_selection_allowed": False,
            "automatic_experiment_start_allowed": False,
            "promotion_allowed": False,
            "live_execution_allowed": False,
        },
    }


def test_review_separates_btc_and_eth() -> None:
    entries = [
        *_good_window(
            symbol="BTC/USD",
            window_index=1,
            prefix="btc",
        ),
        *_good_window(
            symbol="ETH/USD",
            window_index=1,
            prefix="eth",
        ),
    ]

    result = build_counterfactual_result_review(
        source_result=_source(entries)
    )

    assert result["review_status"] == (
        REVIEW_READY_FOR_RULE_DECISION
    )
    assert result["cross_symbol_summary"]["status"] == (
        "CROSS_SYMBOL_REPLICATED_BENEFICIAL"
    )
    assert {
        row["symbol"]
        for row in result["per_symbol"]
    } == {"BTC/USD", "ETH/USD"}
    assert all(
        row["rule_evidence_status"]
        == RULE_TESTED_BENEFICIAL
        for row in result["per_symbol"]
    )


def test_review_reports_each_symbol_window() -> None:
    entries = [
        *_good_window(
            symbol="BTC/USD",
            window_index=1,
            prefix="btc-1",
        ),
        *_good_window(
            symbol="BTC/USD",
            window_index=2,
            prefix="btc-2",
        ),
        *_good_window(
            symbol="ETH/USD",
            window_index=1,
            prefix="eth-1",
        ),
    ]

    result = build_counterfactual_result_review(
        source_result=_source(entries)
    )

    assert [
        (
            row["symbol"],
            row["window_index"],
        )
        for row in result["per_window"]
    ] == [
        ("BTC/USD", 1),
        ("BTC/USD", 2),
        ("ETH/USD", 1),
    ]
    assert result["window_summary"]["status"] == (
        "ALL_EVALUABLE_WINDOWS_BENEFICIAL"
    )
    assert (
        result["window_summary"][
            "beneficial_windows"
        ]
        == 3
    )


def test_window_concentration_is_reported_not_used_as_hidden_gate() -> None:
    entries = [
        *_good_window(
            symbol="BTC/USD",
            window_index=1,
            prefix="btc-1",
            losses=10,
        ),
        *_good_window(
            symbol="ETH/USD",
            window_index=1,
            prefix="eth-1",
            losses=2,
        ),
    ]

    result = build_counterfactual_result_review(
        source_result=_source(entries)
    )
    summary = result["window_summary"]

    assert summary["top_1_positive_window_share"] is not None
    assert summary["top_3_positive_window_share"] == (
        "1.00000000"
    )
    assert result["review_status"] == (
        REVIEW_READY_FOR_RULE_DECISION
    )


def test_review_fails_if_010_was_not_beneficial() -> None:
    entries = [
        _entry(
            symbol="BTC/USD",
            window_index=1,
            trade_id="btc-loss",
            outcome="loss",
            return_pct="-1",
            room_pct="0.30",
        ),
        _entry(
            symbol="BTC/USD",
            window_index=1,
            trade_id="btc-win",
            outcome="win",
            return_pct="1",
            room_pct="0.08",
        ),
        _entry(
            symbol="ETH/USD",
            window_index=1,
            trade_id="eth-loss",
            outcome="loss",
            return_pct="-1",
            room_pct="0.30",
        ),
        _entry(
            symbol="ETH/USD",
            window_index=1,
            trade_id="eth-win",
            outcome="win",
            return_pct="1",
            room_pct="0.08",
        ),
    ]
    evaluated = evaluate_resistance_room_entries(
        entries
    )
    source = {
        "analyzer_version": SOURCE_ANALYZER_VERSION,
        "selected_failure_family": (
            "POOR_RESISTANCE_ROOM"
        ),
        "rule_family": "resistance_room_gate",
        "variants": evaluated["variants"],
        "entries": entries,
        "authority": {},
    }

    try:
        build_counterfactual_result_review(
            source_result=source
        )
    except ResearchCandidateCounterfactualReviewError as exc:
        assert "0.10%" in str(exc)
    else:
        raise AssertionError(
            "Expected review to fail closed"
        )


def test_review_keeps_all_downstream_authority_disabled() -> None:
    entries = [
        *_good_window(
            symbol="BTC/USD",
            window_index=1,
            prefix="btc",
        ),
        *_good_window(
            symbol="ETH/USD",
            window_index=1,
            prefix="eth",
        ),
    ]
    result = build_counterfactual_result_review(
        source_result=_source(entries)
    )

    assert result["authority"] == {
        "execution_authority": False,
        "paper_mutation_allowed": False,
        "candidate_creation_allowed": False,
        "production_threshold_selection_allowed": False,
        "automatic_experiment_start_allowed": False,
        "promotion_allowed": False,
        "live_execution_allowed": False,
    }
    assert result["next_stage"] == (
        "counterfactual_rule_decision"
    )


def test_runner_has_no_persistence_or_downstream_writes() -> None:
    from pathlib import Path

    backend_root = (
        Path(__file__).resolve().parents[1]
    )
    source = (
        backend_root
        / "scripts/"
        "run_research_candidate_counterfactual_review.py"
    ).read_text(encoding="utf-8")

    assert "save_" not in source
    assert "create_candidate" not in source
    assert "paper_mutation" not in source
    assert "promotion" not in source
