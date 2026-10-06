from copy import deepcopy
from datetime import datetime, timedelta, timezone

from app.services.feature_history import (
    build_feature_history,
    feature_history_fingerprint,
)
from app.services.feature_history_contract import (
    history_requirement_fingerprint,
    history_requirement_manifest,
    history_requirement_manifest_fingerprint,
)


def _genome(*, lookback: int = 3) -> dict:
    adapter = {
        "feature_key": "above_recent_mean",
        "mode": "pattern_geometry",
        "value_type": "boolean",
        "primitive_features": ["candle_close"],
        "history_spec": {
            "lookback_bars": lookback,
            "parameter_provenance": {
                "source": "source_evidence",
                "segment_indexes": [0],
            },
            "expression": {
                "op": "gt",
                "args": [
                    {"field": "candle_close"},
                    {
                        "rolling": {
                            "op": "mean",
                            "field": "candle_close",
                            "lookback": lookback,
                            "offset": 0,
                        }
                    },
                ],
            },
        },
    }
    return {
        "strategy_type": "research_rule_spec_v1",
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "above_recent_mean",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {
                "above_recent_mean": adapter,
            },
        },
    }


def _candles(
    count: int,
    *,
    start: datetime | None = None,
) -> list[dict]:
    start = start or datetime(
        2026, 1, 1, tzinfo=timezone.utc
    )
    rows = []
    for index in range(count):
        price = 100 + index
        rows.append(
            {
                "open_time": (
                    start
                    + timedelta(minutes=15 * index)
                ).isoformat(),
                "open": str(price),
                "high": str(price + 2),
                "low": str(price - 2),
                "close": str(price + 1),
                "volume_base": "10",
            }
        )
    return rows


def _build(
    candles: list[dict],
    *,
    cutoff_index: int = 4,
    genome: dict | None = None,
):
    genome = genome or _genome()
    manifest = history_requirement_manifest(
        genome
    )
    requirement_fingerprint = (
        history_requirement_fingerprint(
            genome
        )
    )
    cutoff = candles[
        cutoff_index
    ]["open_time"]
    return build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        candle_sets={15: candles},
        cutoff_open_times={15: cutoff},
    )


def test_builder_selects_exact_tail_at_snapshot_cutoff() -> None:
    candles = _candles(8)
    result = _build(
        candles,
        cutoff_index=4,
    )

    assert result["ok"] is True
    rows = result["feature_history"][15]
    assert len(rows) == 3
    assert [
        row["open_time"]
        for row in rows
    ] == [
        candles[2]["open_time"],
        candles[3]["open_time"],
        candles[4]["open_time"],
    ]
    assert (
        result["timeframes"]["15"][
            "cutoff_open_time"
        ]
        == candles[4]["open_time"]
    )
    assert len(
        result["feature_history_fingerprint"]
    ) == 64


def test_builder_never_selects_future_candles() -> None:
    candles = _candles(8)
    result = _build(
        candles,
        cutoff_index=4,
    )

    assert result["ok"] is True
    selected = result["feature_history"][15]
    assert candles[5] not in selected
    assert candles[6] not in selected
    assert candles[7] not in selected


def test_builder_fails_closed_on_gap() -> None:
    candles = _candles(8)
    candles.pop(3)
    result = _build(
        candles,
        cutoff_index=3,
    )

    assert result["ok"] is False
    assert result["reason"] == "feature_history_gap"
    assert result["feature_history"] == {}


def test_builder_fails_closed_on_insufficient_history() -> None:
    candles = _candles(2)
    genome = _genome(lookback=3)
    manifest = history_requirement_manifest(
        genome
    )
    result = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            history_requirement_fingerprint(
                genome
            )
        ),
        candle_sets={15: candles},
        cutoff_open_times={
            15: candles[-1]["open_time"]
        },
    )

    assert result["ok"] is False
    assert (
        result["reason"]
        == "insufficient_feature_history"
    )


def test_builder_fails_closed_on_unsorted_selected_window() -> None:
    candles = _candles(6)
    candles[2], candles[3] = (
        candles[3],
        candles[2],
    )
    genome = _genome()
    manifest = history_requirement_manifest(
        genome
    )
    result = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            history_requirement_fingerprint(
                genome
            )
        ),
        candle_sets={15: candles},
        cutoff_open_times={
            15: _candles(6)[4]["open_time"]
        },
        candle_open_times={
            15: [
                datetime.fromisoformat(
                    row["open_time"]
                )
                for row in candles
            ]
        },
    )

    assert result["ok"] is False
    assert result["reason"] in {
        "feature_history_not_strictly_ordered",
        "feature_history_gap",
    }


def test_history_fingerprint_detects_candle_mutation() -> None:
    candles = _candles(8)
    original = _build(
        candles,
        cutoff_index=4,
    )
    mutated = deepcopy(candles)
    mutated[4]["close"] = "999"
    changed = _build(
        mutated,
        cutoff_index=4,
    )

    assert original["ok"] is True
    assert changed["ok"] is True
    assert (
        original["feature_history_fingerprint"]
        != changed["feature_history_fingerprint"]
    )


def test_history_fingerprint_normalizes_numeric_representation() -> None:
    candles = _candles(5)
    genome = _genome()
    requirement_fingerprint = (
        history_requirement_fingerprint(
            genome
        )
    )
    cutoff = candles[-1]["open_time"]
    history = {
        15: candles[-3:],
    }
    alternate = deepcopy(history)
    alternate[15][-1]["close"] = float(
        alternate[15][-1]["close"]
    )

    assert feature_history_fingerprint(
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        cutoff_open_times={15: cutoff},
        feature_history=history,
    ) == feature_history_fingerprint(
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        cutoff_open_times={15: cutoff},
        feature_history=alternate,
    )


def test_builder_rejects_requirement_fingerprint_mismatch() -> None:
    candles = _candles(5)
    genome = _genome()
    result = build_feature_history(
        requirement_manifest=(
            history_requirement_manifest(
                genome
            )
        ),
        requirement_fingerprint="0" * 64,
        candle_sets={15: candles},
        cutoff_open_times={
            15: candles[-1]["open_time"]
        },
    )

    assert result["ok"] is False
    assert (
        result["reason"]
        == "history_requirement_fingerprint_mismatch"
    )


def test_history_fingerprint_is_source_agnostic() -> None:
    candles = _candles(5)
    genome = _genome()
    requirement_fingerprint = (
        history_requirement_fingerprint(genome)
    )
    cutoff = candles[-1]["open_time"]
    plain = {15: deepcopy(candles[-3:])}
    finalized = deepcopy(plain)
    for index, candle in enumerate(finalized[15]):
        candle["_provenance"] = {
            "finalized_candle_version_id": index + 1,
            "candle_fingerprint": "a" * 64,
            "source_kind": "market_candles",
            "source_version": (
                "finalized-candle-provenance-v1"
            ),
        }

    assert feature_history_fingerprint(
        requirement_fingerprint=requirement_fingerprint,
        cutoff_open_times={15: cutoff},
        feature_history=plain,
    ) == feature_history_fingerprint(
        requirement_fingerprint=requirement_fingerprint,
        cutoff_open_times={15: cutoff},
        feature_history=finalized,
    )


def test_builder_rejects_schema_version_mismatch() -> None:
    genome = _genome()
    manifest = history_requirement_manifest(genome)
    manifest["feature_history_schema_version"] = (
        "feature-history-schema-v999"
    )
    result = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            history_requirement_manifest_fingerprint(
                manifest
            )
        ),
        candle_sets={15: _candles(5)},
        cutoff_open_times={
            15: _candles(5)[-1]["open_time"]
        },
    )

    assert result["ok"] is False
    assert result["reason"] == "feature_history_schema_mismatch"
