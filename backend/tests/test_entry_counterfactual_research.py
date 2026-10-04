from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from app.services.entry_counterfactual_research import (
    RULE_CANNOT_BE_RELIABLY_EVALUATED,
    RULE_TESTED_BENEFICIAL,
    RULE_TESTED_NOT_BENEFICIAL,
    _validate_monotonicity,
    frozen_variants,
    run_entry_counterfactual_research,
)
from app.services.strategy_baseline import (
    get_strategy_baseline_genome,
)


def _quant_context(
    *,
    room_5m: str | None,
    strength_5m: str | None = "80",
) -> dict:
    def snapshot(
        *,
        interval: int,
        resistance_price: str | None,
        strength: str | None,
    ) -> dict:
        entry_open = {
            5: "2026-10-01T09:55:00+00:00",
            15: "2026-10-01T09:45:00+00:00",
            60: "2026-10-01T09:00:00+00:00",
            240: "2026-10-01T06:00:00+00:00",
            1440: "2026-09-30T10:00:00+00:00",
        }[interval]
        resistance_levels = []
        if resistance_price is not None:
            resistance_levels = [
                {
                    "price": resistance_price,
                    "strength": strength,
                }
            ]
        return {
            "source_candle_open_time": entry_open,
            "close_price": "100",
            "bias": "bullish",
            "volatility_20_pct": (
                "0.8" if interval < 240 else "5"
            ),
            "market_structure_version": "pivot-cluster-v1",
            "support_levels": [
                {"price": "99", "strength": "70"}
            ],
            "resistance_levels": resistance_levels,
            "nearest_support": "99",
            "nearest_support_strength": "70",
            "nearest_support_distance_pct": "1",
            "nearest_resistance": resistance_price,
            "nearest_resistance_strength": strength,
            "nearest_resistance_distance_pct": room_5m,
        }

    resistance_price = (
        str(
            Decimal("100")
            * (
                Decimal("1")
                + Decimal(room_5m) / Decimal("100")
            )
        )
        if room_5m is not None
        else None
    )
    return {
        "BTC/USD": {
            "5": snapshot(
                interval=5,
                resistance_price=resistance_price,
                strength=strength_5m,
            ),
            "15": snapshot(
                interval=15,
                resistance_price="101",
                strength="60",
            ),
            "60": snapshot(
                interval=60,
                resistance_price="102",
                strength="70",
            ),
            "240": snapshot(
                interval=240,
                resistance_price="103",
                strength="75",
            ),
            "1440": snapshot(
                interval=1440,
                resistance_price="104",
                strength="80",
            ),
        }
    }


def _observation(
    *,
    trade_id: str,
    outcome: str,
    return_pct: str,
    room_5m: str | None,
    strength_5m: str | None = "80",
    genome: dict | None = None,
) -> dict:
    baseline = get_strategy_baseline_genome("momentum-day")
    assert baseline is not None
    return {
        "id": trade_id,
        "closing_trade_id": trade_id,
        "agent_id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "opened_at": datetime(
            2026, 10, 1, 10, 0, tzinfo=timezone.utc
        ),
        "closed_at": datetime(
            2026, 10, 1, 11, 0, tzinfo=timezone.utc
        ),
        "outcome": outcome,
        "net_return_pct": return_pct,
        "entry_decision_at": datetime(
            2026, 10, 1, 10, 0, tzinfo=timezone.utc
        ),
        "entry_market_snapshot": {
            "price_usd": "100",
            "source": "kraken",
        },
        "entry_market_regime": {
            "primary_regime": "trend_up",
            "volatility_state": "normal",
        },
        "entry_quant_context": _quant_context(
            room_5m=room_5m,
            strength_5m=strength_5m,
        ),
        "entry_genome": (
            dict(baseline) if genome is None else genome
        ),
    }


def _run(observations: list[dict]) -> dict:
    return run_entry_counterfactual_research(
        observations=observations,
        lineage="momentum-day",
        source_entry_analysis_run_id="source-run",
        source_result_fingerprint="fingerprint",
    )


def _variant(result: dict, variant_id: str) -> dict:
    return next(
        row
        for row in result["variants"]
        if row["variant_id"] == variant_id
    )


def test_frozen_grid_has_deterministic_variant_ids() -> None:
    variants = frozen_variants()

    assert len(variants) == 30
    assert variants[0]["variant_id"] == (
        "distance_only:X=0.05"
    )
    assert variants[5]["variant_id"] == (
        "distance_only:X=0.85"
    )
    assert variants[6]["variant_id"] == (
        "strength_aware:X=0.05:Y=20"
    )
    assert variants[-1]["variant_id"] == (
        "strength_aware:X=0.85:Y=80"
    )
    assert len(
        {row["variant_id"] for row in variants}
    ) == 30
    assert next(iter(variants[0])) == "variant_id"


def test_counterfactual_uses_all_comparable_outcomes_not_loss_subset() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                outcome="loss",
                return_pct="-1",
                room_5m="0.08",
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                outcome="win",
                return_pct="1",
                room_5m="0.30",
            ),
        ]
    )

    assert result["universe"]["eligible_entry_universe"] == 2
    assert result["winner_count"] == 1
    assert result["loser_count"] == 1
    variant = _variant(
        result,
        "distance_only:X=0.10",
    )
    assert variant["blocked_losers"] == 1
    assert variant["blocked_winners"] == 0
    assert variant["accepted_winners"] == 1
    assert variant["rule_evidence_status"] == (
        RULE_TESTED_BENEFICIAL
    )


def test_no_winner_sample_is_null_and_cannot_be_called_beneficial() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                outcome="loss",
                return_pct="-1",
                room_5m="0.01",
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                outcome="loss",
                return_pct="-2",
                room_5m="0.20",
            ),
        ]
    )

    variant = _variant(
        result,
        "distance_only:X=0.10",
    )
    assert variant["winner_sample_size"] == 0
    assert variant["false_positive_block_rate"] is None
    assert variant["false_positive_block_rate_reason"] == (
        "insufficient_winner_sample"
    )
    assert variant["rule_evidence_status"] == (
        RULE_CANNOT_BE_RELIABLY_EVALUATED
    )


def test_strength_aware_can_be_not_beneficial() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                outcome="loss",
                return_pct="-1",
                room_5m="0.20",
                strength_5m="30",
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                outcome="win",
                return_pct="1",
                room_5m="0.08",
                strength_5m="80",
            ),
        ]
    )

    variant = _variant(
        result,
        "strength_aware:X=0.10:Y=40",
    )
    assert variant["blocked_winners"] == 1
    assert variant["blocked_losers"] == 0
    assert variant["rule_evidence_status"] == (
        RULE_TESTED_NOT_BENEFICIAL
    )


def test_baseline_comparability_is_fail_closed() -> None:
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
                outcome="loss",
                return_pct="-1",
                room_5m="0.05",
                genome=missing,
            ),
            _observation(
                trade_id="22222222-2222-4222-8222-222222222222",
                outcome="loss",
                return_pct="-1",
                room_5m="0.05",
                genome=mismatch,
            ),
        ]
    )

    universe = result["universe"]
    assert universe["eligible_entry_universe"] == 0
    assert universe["excluded_baseline_unverifiable"] == 1
    assert universe["excluded_baseline_mismatch"] == 1


def test_missing_structure_is_counted_as_excluded_context() -> None:
    observation = _observation(
        trade_id="11111111-1111-4111-8111-111111111111",
        outcome="loss",
        return_pct="-1",
        room_5m=None,
    )
    for snapshot in observation["entry_quant_context"][
        "BTC/USD"
    ].values():
        snapshot.pop("market_structure_version", None)
        snapshot["support_levels"] = []
        snapshot["resistance_levels"] = []
        snapshot["nearest_support"] = None
        snapshot["nearest_support_strength"] = None
        snapshot["nearest_support_distance_pct"] = None
        snapshot["nearest_resistance"] = None
        snapshot["nearest_resistance_strength"] = None
        snapshot["nearest_resistance_distance_pct"] = None

    result = _run([observation])

    assert result["universe"]["eligible_entry_universe"] == 1
    assert (
        result["universe"]["trades_with_resistance_context"]
        == 0
    )
    assert result["universe"]["excluded_missing_context"] == 1
    assert result["universe"]["context_coverage_rate"] == (
        "0E-8"
    )


def test_absolute_levels_are_rebased_to_exact_entry_decision_price() -> None:
    observation = _observation(
        trade_id="11111111-1111-4111-8111-111111111111",
        outcome="loss",
        return_pct="-1",
        room_5m="0.08",
    )
    observation["entry_market_snapshot"]["price_usd"] = "100.05"

    result = _run([observation])
    entry = result["entries"][0]

    assert entry["context_provenance"] == (
        "absolute_zone_rebased_to_decision_price"
    )
    assert entry["resistance_timeframe"] == "5m"
    assert Decimal(entry["resistance_room_pct"]) < Decimal("0.08")


def test_monotonicity_violation_fails_hard() -> None:
    variants = []
    for definition in frozen_variants():
        variants.append(
            {
                **definition,
                "blocked_entries": 0,
            }
        )
    _variant_map = {
        row["variant_id"]: row
        for row in variants
    }
    _variant_map["distance_only:X=0.05"][
        "blocked_entries"
    ] = 2
    _variant_map["distance_only:X=0.10"][
        "blocked_entries"
    ] = 1

    with pytest.raises(
        ValueError,
        match="Distance-only monotonicity violation",
    ):
        _validate_monotonicity(variants)


def test_authority_stops_before_candidate_or_historical_run() -> None:
    result = _run(
        [
            _observation(
                trade_id="11111111-1111-4111-8111-111111111111",
                outcome="loss",
                return_pct="-1",
                room_5m="0.08",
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
    assert result["next_stage"] == "learning_decision_layer"



def test_rebased_levels_do_not_revive_stale_resistance_distance() -> None:
    observation = _observation(
        trade_id="11111111-1111-4111-8111-111111111111",
        outcome="loss",
        return_pct="-1",
        room_5m="0.08",
    )
    observation["entry_market_snapshot"]["price_usd"] = "105"

    result = _run([observation])
    entry = result["entries"][0]

    assert entry["context_available"] is True
    assert entry["resistance_present"] is False
    assert entry["resistance_timeframe"] is None
    assert entry["resistance_room_pct"] is None
    variant = _variant(
        result,
        "distance_only:X=0.85",
    )
    assert variant["blocked_entries"] == 0
