from __future__ import annotations

from datetime import datetime, timezone

from app.services.entry_baseline_exclusion_audit import (
    run_entry_baseline_exclusion_audit,
)
from app.services.strategy_baseline import (
    get_strategy_baseline_genome,
)


def _observation(
    *,
    trade_id: str,
    symbol: str = "BTC/USD",
    opened_at: datetime | None = None,
    outcome: str = "loss",
    return_pct: str = "-1",
    genome: dict | None = None,
    regime: str | None = "trend_up",
) -> dict:
    baseline = get_strategy_baseline_genome("momentum-day")
    assert baseline is not None
    opened = opened_at or datetime(
        2026, 10, 1, 10, 0, tzinfo=timezone.utc
    )
    return {
        "id": trade_id,
        "closing_trade_id": trade_id,
        "lineage": "momentum-day",
        "symbol": symbol,
        "opened_at": opened,
        "closed_at": opened.replace(hour=11),
        "entry_decision_at": opened,
        "outcome": outcome,
        "net_return_pct": return_pct,
        "entry_genome": (
            dict(baseline) if genome is None else genome
        ),
        "entry_market_regime": (
            {"primary_regime": regime}
            if regime is not None
            else {}
        ),
    }


def _run(observations: list[dict]) -> dict:
    return run_entry_baseline_exclusion_audit(
        observations=observations,
        lineage="momentum-day",
        source_entry_counterfactual_run_id="source-run",
        source_result_fingerprint="fingerprint",
    )


def test_audit_separates_included_and_excluded_outcomes() -> None:
    baseline = get_strategy_baseline_genome("momentum-day")
    assert baseline is not None

    missing = dict(baseline)
    missing.pop("entry_threshold")
    mismatch = dict(baseline)
    mismatch["entry_threshold"] = 0.99

    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                outcome="win",
                return_pct="1.2",
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                outcome="loss",
                return_pct="-1",
                genome=missing,
            ),
            _observation(
                trade_id="33333333-3333-4333-8333-333333333333",
                outcome="flat",
                return_pct="0",
                genome=mismatch,
            ),
        ]
    )

    assert result["universe"]["known_outcome_episodes"] == 3
    assert result["universe"]["included_baseline_match"] == 1
    assert (
        result["universe"]["excluded_baseline_unverifiable"]
        == 1
    )
    assert result["universe"]["excluded_baseline_mismatch"] == 1

    composition = result["outcome_composition"]
    assert composition["included_baseline_match"] == {
        "winners": 1,
        "losers": 0,
        "flats": 0,
        "total": 1,
    }
    assert composition["excluded_baseline_unverifiable"] == {
        "winners": 0,
        "losers": 1,
        "flats": 0,
        "total": 1,
    }
    assert composition["excluded_baseline_mismatch"] == {
        "winners": 0,
        "losers": 0,
        "flats": 1,
        "total": 1,
    }


def test_audit_distinguishes_unverifiable_reasons() -> None:
    baseline = get_strategy_baseline_genome("momentum-day")
    assert baseline is not None
    missing = dict(baseline)
    missing.pop("entry_threshold")

    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                genome={},
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                genome=missing,
            ),
        ]
    )

    by_id = {
        row["trade_learning_outcome_id"]: row
        for row in result["episodes"]
    }
    assert by_id[
        "11111111-1111-4111-8111-111111111111"
    ]["baseline_verification_reason"] == "missing_entry_genome"
    assert by_id[
        "22222222-2222-4222-8222-222222222222"
    ]["baseline_verification_reason"] == "missing_baseline_fields"


def test_audit_reports_exclusion_rates_by_period_symbol_and_regime() -> None:
    baseline = get_strategy_baseline_genome("momentum-day")
    assert baseline is not None
    missing = dict(baseline)
    missing.pop("entry_threshold")

    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                symbol="BTC/USD",
                opened_at=datetime(
                    2026, 9, 15, 10, 0, tzinfo=timezone.utc
                ),
                genome=missing,
                regime="transition",
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                symbol="ETH/USD",
                opened_at=datetime(
                    2026, 10, 1, 10, 0, tzinfo=timezone.utc
                ),
                regime="trend_up",
            ),
        ]
    )

    assert result["exclusion_rate_by_symbol"]["BTC/USD"][
        "exclusion_rate"
    ] == "1.00000000"
    assert result["exclusion_rate_by_symbol"]["ETH/USD"][
        "exclusion_rate"
    ] == "0E-8"
    assert result["exclusion_rate_by_calendar_period"]["2026-09"][
        "excluded_baseline_unverifiable"
    ] == 1
    assert result["exclusion_rate_by_regime"]["transition"][
        "excluded_total"
    ] == 1


def test_audit_does_not_invent_baseline_identifiers() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
            )
        ]
    )

    assert result["baseline"]["identifier_expected"] is None
    assert result["baseline"]["identifier_found"] is None
    assert (
        result["episodes"][0][
            "observed_entry_genome_fingerprint"
        ]
        is not None
    )


def test_audit_stops_for_review_without_downstream_authority() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
            )
        ]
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
        "review_entry_baseline_exclusion_audit"
    )
