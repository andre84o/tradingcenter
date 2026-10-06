from decimal import Decimal
import json

from app.services.knowledge_bank import (
    ASSOCIATION_ONLY,
    INSUFFICIENT,
    TESTED_NOT_SUPPORTED,
    build_learning_analysis_items,
    canonical_fingerprint,
    infer_timeframes,
    to_json_compatible,
)


def _run(**overrides):
    row = {
        "id": "11111111-1111-1111-1111-111111111111",
        "analyzer_version": "learning-analyzer-v1",
        "analysis_policy_version": "descriptive-v1",
        "feature_registry_version": "decision-features-v1",
        "strategy_version": "momentum-day-v1",
        "data_source": "historical_discovery",
        "lineage": "momentum-day",
        "symbol": "BTC/USD",
        "observation_start": "2026-01-01T00:00:00+00:00",
        "observation_end": "2026-02-01T00:00:00+00:00",
        "sample_size": 20,
        "features_tested": 2,
        "comparisons_performed": 2,
        "multiple_comparisons_method": "none_v1",
        "evidence_quality": "medium",
        "result_json": {"windows_observed": 4},
    }
    row.update(overrides)
    return row


def _finding(**overrides):
    row = {
        "id": 7,
        "feature_name": "15m.nearest_resistance_distance_pct",
        "status": "signal",
        "winner_samples": 8,
        "loser_samples": 12,
        "winner_mean": "0.35",
        "loser_mean": "0.12",
        "effect_size": "-0.80",
        "direction": "higher_in_wins",
        "direction_consistency": "0.75",
        "partitions_observed": 4,
        "result_json": {},
    }
    row.update(overrides)
    return row


def test_learning_analysis_projection_is_structural() -> None:
    source_fingerprint, run_key, items = (
        build_learning_analysis_items(
            run=_run(),
            findings=[_finding()],
        )
    )

    assert len(source_fingerprint) == 64
    assert len(run_key) == 64
    assert len(items) == 1

    item = items[0]
    assert (
        item["subject_key"]
        == "feature:15m.nearest_resistance_distance_pct"
    )
    assert item["subject"] == {
        "kind": "feature",
        "feature_key": "15m.nearest_resistance_distance_pct",
        "dimension": "unspecified",
    }
    assert item["timeframe_scope"] == ["15m"]
    assert item["symbol_scope"] == ["BTC/USD"]
    assert item["regime_scope"] == []
    assert item["evidence_state"] == ASSOCIATION_ONLY
    assert item["effect_direction"] == "positive"
    assert item["sample_size"] == 20
    assert len(item["claim_fingerprint"]) == 64


def test_no_signal_is_remembered_as_negative_space() -> None:
    _, _, items = build_learning_analysis_items(
        run=_run(evidence_quality="weak"),
        findings=[
            _finding(
                feature_name="entry_strategy_score",
                status="no_signal",
                direction=None,
            )
        ],
    )

    item = items[0]
    assert item["evidence_state"] == TESTED_NOT_SUPPORTED
    assert item["effect_direction"] == "unknown"
    assert item["evidence_quality"] == "weak"
    assert item["timeframe_scope"] == []


def test_unscored_finding_is_insufficient_not_discarded() -> None:
    _, _, items = build_learning_analysis_items(
        run=_run(),
        findings=[
            _finding(
                feature_name="entry_confidence",
                status="unscored",
                winner_samples=8,
                loser_samples=12,
            )
        ],
    )

    assert items[0]["evidence_state"] == INSUFFICIENT
    assert items[0]["sample_size"] == 20


def test_no_data_uses_zero_feature_samples() -> None:
    _, _, items = build_learning_analysis_items(
        run=_run(sample_size=45),
        findings=[
            _finding(
                feature_name="entry_confidence",
                status="no_data",
                winner_samples=0,
                loser_samples=0,
                direction=None,
            )
        ],
    )

    assert items[0]["evidence_state"] == INSUFFICIENT
    assert items[0]["sample_size"] == 0


def test_source_fingerprint_is_order_independent() -> None:
    first = _finding(id=1, feature_name="entry_confidence")
    second = _finding(id=2, feature_name="15m.score")

    fp_a, run_key_a, items_a = build_learning_analysis_items(
        run=_run(),
        findings=[first, second],
    )
    fp_b, run_key_b, items_b = build_learning_analysis_items(
        run=_run(),
        findings=[second, first],
    )

    assert fp_a == fp_b
    assert run_key_a == run_key_b
    assert [row["claim_fingerprint"] for row in items_a] == [
        row["claim_fingerprint"] for row in items_b
    ]


def test_claim_fingerprint_changes_when_scope_changes() -> None:
    _, _, btc = build_learning_analysis_items(
        run=_run(symbol="BTC/USD"),
        findings=[_finding()],
    )
    _, _, eth = build_learning_analysis_items(
        run=_run(symbol="ETH/USD"),
        findings=[_finding()],
    )

    assert (
        btc[0]["claim_fingerprint"]
        != eth[0]["claim_fingerprint"]
    )


def test_canonical_fingerprint_is_key_order_independent() -> None:
    assert canonical_fingerprint(
        {"a": 1, "b": {"x": 2}}
    ) == canonical_fingerprint(
        {"b": {"x": 2}, "a": 1}
    )



def test_json_compatible_normalizes_postgres_decimal_values() -> None:
    value = {
        "winner_mean": Decimal("0.3500"),
        "effect_size": Decimal("-0.80"),
        "sample_count": Decimal("20"),
    }

    normalized = to_json_compatible(value)

    assert normalized == {
        "winner_mean": 0.35,
        "effect_size": -0.8,
        "sample_count": 20,
    }
    assert json.loads(json.dumps(normalized)) == normalized


def test_decimal_and_json_number_share_fingerprint_identity() -> None:
    assert canonical_fingerprint(
        {"effect_size": Decimal("-0.80")}
    ) == canonical_fingerprint(
        {"effect_size": -0.8}
    )



def test_timeframe_tokens_are_found_anywhere_and_canonicalized() -> None:
    assert infer_timeframes("15m.nearest_resistance_distance_pct") == [
        "15m"
    ]
    assert infer_timeframes("support_60m_distance_pct") == ["60m"]
    assert infer_timeframes("trend_pullback_htf_240m") == ["240m"]
    assert infer_timeframes("trend_pullback_htf_1440m") == ["1440m"]
    assert infer_timeframes("4h.structure_score") == ["240m"]
    assert infer_timeframes("1d.bias") == ["1440m"]
    assert infer_timeframes("entry_confidence") == []
