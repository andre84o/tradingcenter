from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

import pytest

from app.services.feature_history import build_feature_history
from app.services.feature_history_contract import (
    history_requirement_fingerprint,
    history_requirement_manifest,
)
from app.services.paper_feature_history import (
    FINALIZED_CANDLE_SOURCE,
    FINALIZED_CANDLE_SOURCE_VERSION,
    build_paper_feature_history,
    build_point_in_time_feature_history,
)
from app.services.paper_shadow import evaluate_shadow_signal


def _history_genome() -> dict:
    return {
        "lineage": "paper-history-test",
        "strategy_type": "research_rule_spec_v1",
        "trading_style": "day",
        "rule_spec": {
            "direction": "long",
            "required_features": [],
            "entry_rules": [
                {
                    "timeframe_minutes": 15,
                    "feature": "sweep_reclaim",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {
                "sweep_reclaim": {
                    "feature_key": "sweep_reclaim",
                    "mode": "stateful_sequence",
                    "value_type": "boolean",
                    "primitive_features": [
                        "candle_low",
                        "candle_close",
                    ],
                    "history_spec": {
                        "lookback_bars": 6,
                        "parameter_provenance": {
                            "source": "source_evidence",
                            "segment_indexes": [0],
                        },
                        "sequence": [
                            {
                                "condition": {
                                    "op": "lt",
                                    "args": [
                                        {
                                            "field": "candle_low"
                                        },
                                        {
                                            "rolling": {
                                                "op": "min",
                                                "field": "candle_low",
                                                "lookback": 3,
                                                "offset": 1,
                                            }
                                        },
                                    ],
                                },
                                "captures": {
                                    "boundary": {
                                        "rolling": {
                                            "op": "min",
                                            "field": "candle_low",
                                            "lookback": 3,
                                            "offset": 1,
                                        }
                                    }
                                },
                            },
                            {
                                "condition": {
                                    "op": "gt",
                                    "args": [
                                        {
                                            "field": "candle_close"
                                        },
                                        {
                                            "capture": "boundary"
                                        },
                                    ],
                                }
                            },
                        ],
                    },
                }
            },
        },
    }


def _candles() -> list[dict]:
    start = datetime(
        2025,
        1,
        1,
        tzinfo=timezone.utc,
    )
    # Index 0 is an older spare row, indexes 1..6 are the exact required
    # six-candle stateful sequence, and index 7 is the next/future candle.
    values = [
        ("99", "101", "98", "100"),
        ("100", "102", "99", "101"),
        ("101", "103", "100", "102"),
        ("102", "104", "101", "103"),
        ("103", "104", "98", "99"),
        ("99", "102", "98.5", "101.5"),
        ("101.5", "103", "100", "102"),
        ("102", "110", "101", "109"),
    ]
    rows = []
    for index, (o, h, l, c) in enumerate(values):
        rows.append(
            {
                "open_time": (
                    start
                    + timedelta(
                        minutes=15 * index
                    )
                ).isoformat(),
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "vwap": c,
                "volume_base": "10",
                "trade_count": 3,
                "source_kind": "market_candles",
                "source_label": "",
            }
        )
    return rows


def _agent() -> dict:
    version_id = (
        "11111111-1111-1111-1111-111111111111"
    )
    return {
        "status": "active",
        "execution_mode": "paper",
        "execution_role": "champion",
        "strategy_version_id": version_id,
        "paper_activation_strategy_version_id": (
            version_id
        ),
        "paper_activation_id": 9,
        "paper_activation_status": "ACTIVE",
        "paper_activation_is_current_champion": True,
        "genome": _history_genome(),
    }


def _run() -> dict:
    rows = _candles()
    cutoff = rows[6]
    return {
        "quant_context": {
            "BTC/USD": {
                "15": {
                    "source_candle_open_time": (
                        cutoff["open_time"]
                    ),
                    "close_price": cutoff["close"],
                    "candle_close": cutoff["close"],
                }
            }
        },
        "outputs": [],
        "final_decisions": {},
    }


def _dt(value) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    return datetime.fromisoformat(
        str(value).replace("Z", "+00:00")
    ).astimezone(timezone.utc)


def _content_fingerprint(row: dict) -> str:
    value = {
        key: str(row.get(key))
        for key in (
            "source_kind",
            "open_time",
            "open",
            "high",
            "low",
            "close",
            "vwap",
            "volume_base",
            "trade_count",
        )
    }
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
        ).encode("utf-8")
    ).hexdigest()


class FakeRepository:
    def __init__(self) -> None:
        self.rows = _candles()
        self.reads = 0
        self.finalized = 0

    async def get_feature_history_source_candles(
        self,
        *,
        exchange,
        symbol,
        interval_minutes,
        cutoff_open_time,
        limit,
    ):
        self.reads += 1
        cutoff = _dt(cutoff_open_time)
        eligible = [
            deepcopy(row)
            for row in self.rows
            if _dt(row["open_time"]) <= cutoff
        ]
        return eligible[-limit:]

    async def finalize_feature_history_candles(
        self,
        *,
        candles,
    ):
        result = []
        for index, item in enumerate(candles):
            self.finalized += 1
            result.append(
                {
                    "id": index + 1,
                    "provenance_schema_version": (
                        FINALIZED_CANDLE_SOURCE_VERSION
                    ),
                    "source_table": item["source_kind"],
                    "source_label": item.get(
                        "source_label",
                        "",
                    ),
                    "exchange": str(
                        item["exchange"]
                    ).lower(),
                    "symbol": str(
                        item["symbol"]
                    ).upper(),
                    "interval_minutes": int(
                        item["interval_minutes"]
                    ),
                    "open_time": item["open_time"],
                    "open": item["open"],
                    "high": item["high"],
                    "low": item["low"],
                    "close": item["close"],
                    "vwap": item.get("vwap"),
                    "volume_base": item.get(
                        "volume_base",
                        0,
                    ),
                    "trade_count": int(
                        item.get("trade_count")
                        or 0
                    ),
                    "content_fingerprint": (
                        _content_fingerprint(
                            item
                        )
                    ),
                }
            )
        return result


def _build(repo: FakeRepository | None = None):
    async def exercise():
        return await build_paper_feature_history(
            repository=repo or FakeRepository(),
            agent=_agent(),
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )

    return asyncio.run(exercise())


def test_provider_builds_exact_finalized_history_and_audit() -> None:
    result = _build()

    assert result["ok"] is True
    assert result["required"] is True
    rows = result["feature_history"][15]
    assert len(rows) == 6
    assert rows[0]["open_time"] == _candles()[1]["open_time"]
    assert rows[-1]["open_time"] == _candles()[6]["open_time"]

    audit = result["audit"]
    assert audit["status"] == "ready"
    assert audit["feature_history_source"] == FINALIZED_CANDLE_SOURCE
    assert len(audit["feature_history_fingerprint"]) == 64
    assert len(
        audit["timeframes"]["15"][
            "finalized_candle_version_ids"
        ]
    ) == 6
    assert len(
        audit["timeframes"]["15"][
            "finalized_candle_fingerprints"
        ]
    ) == 6


def test_current_or_future_candle_is_never_included() -> None:
    result = _build()
    assert result["ok"] is True

    rows = result["feature_history"][15]
    future = _candles()[7]
    assert all(
        _dt(row["open_time"])
        <= _dt(_candles()[6]["open_time"])
        for row in rows
    )
    assert future["open_time"] not in {
        row["open_time"]
        for row in rows
    }


def test_gap_inside_required_window_fails_closed() -> None:
    repo = FakeRepository()
    del repo.rows[4]

    result = _build(repo)

    assert result["ok"] is False
    assert result["reason"] == "feature_history_gap"


def test_too_few_required_candles_fail_closed() -> None:
    repo = FakeRepository()
    repo.rows = repo.rows[3:7]

    result = _build(repo)

    assert result["ok"] is False
    assert result["reason"] == "insufficient_feature_history"


@pytest.mark.parametrize(
    "mutation",
    ("duplicate", "out_of_order"),
)
def test_duplicate_or_out_of_order_history_fails_closed(
    mutation: str,
) -> None:
    repo = FakeRepository()
    if mutation == "duplicate":
        repo.rows[5] = deepcopy(
            repo.rows[4]
        )
    else:
        repo.rows[4], repo.rows[5] = (
            repo.rows[5],
            repo.rows[4],
        )

    result = _build(repo)

    assert result["ok"] is False
    assert result["reason"] in {
        "feature_history_not_strictly_ordered",
        "feature_history_gap",
    }


def test_requirement_fingerprint_mismatch_fails_closed(
    monkeypatch,
) -> None:
    import app.services.paper_feature_history as module

    monkeypatch.setattr(
        module,
        "history_requirement_fingerprint",
        lambda genome: "0" * 64,
    )
    result = _build()

    assert result["ok"] is False
    assert (
        result["reason"]
        == "history_requirement_fingerprint_mismatch"
    )


def test_schema_version_mismatch_fails_closed(
    monkeypatch,
) -> None:
    import app.services.paper_feature_history as module

    original = module.history_requirement_manifest

    def wrong_schema(genome):
        manifest = original(genome)
        manifest["feature_history_schema_version"] = (
            "feature-history-schema-v999"
        )
        return manifest

    monkeypatch.setattr(
        module,
        "history_requirement_manifest",
        wrong_schema,
    )
    from app.services.feature_history_contract import (
        history_requirement_manifest_fingerprint,
    )
    monkeypatch.setattr(
        module,
        "history_requirement_fingerprint",
        lambda genome: history_requirement_manifest_fingerprint(
            wrong_schema(genome)
        ),
    )

    result = _build()

    assert result["ok"] is False
    assert result["reason"] == "feature_history_schema_mismatch"


def test_unreproducible_finalized_source_fails_closed() -> None:
    class BrokenRepository(FakeRepository):
        async def finalize_feature_history_candles(
            self,
            *,
            candles,
        ):
            raise RuntimeError(
                "finalized provenance unavailable"
            )

    result = _build(BrokenRepository())

    assert result["ok"] is False
    assert (
        result["reason"]
        == "feature_history_source_not_reproducible"
    )


def test_finalized_content_mismatch_is_detected() -> None:
    class MutatingRepository(FakeRepository):
        async def finalize_feature_history_candles(
            self,
            *,
            candles,
        ):
            rows = await super().finalize_feature_history_candles(
                candles=candles
            )
            rows[-1]["close"] = "999"
            return rows

    result = _build(MutatingRepository())

    assert result["ok"] is False
    assert (
        result["reason"]
        == "feature_history_fingerprint_mismatch"
    )


@pytest.mark.parametrize(
    ("field", "value", "reason"),
    (
        (
            "paper_activation_is_current_champion",
            False,
            "paper_feature_history_unavailable",
        ),
        (
            "paper_activation_status",
            "SUSPENDED",
            "paper_feature_history_unavailable",
        ),
        (
            "execution_mode",
            "live",
            "paper_feature_history_unavailable",
        ),
        (
            "paper_activation_strategy_version_id",
            "22222222-2222-2222-2222-222222222222",
            "strategy_version_mismatch",
        ),
    ),
)
def test_only_exact_current_active_paper_champion_gets_history(
    field,
    value,
    reason,
) -> None:
    async def exercise():
        repo = FakeRepository()
        agent = _agent()
        agent[field] = value
        result = await build_paper_feature_history(
            repository=repo,
            agent=agent,
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )
        assert repo.reads == 0
        return result

    result = asyncio.run(exercise())
    assert result["ok"] is False
    assert result["reason"] == reason


def test_non_history_strategy_does_not_build_history() -> None:
    async def exercise():
        repo = FakeRepository()
        agent = _agent()
        agent["genome"] = {
            "strategy_type": "weighted_signal_v1"
        }
        result = await build_paper_feature_history(
            repository=repo,
            agent=agent,
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )
        assert repo.reads == 0
        return result

    result = asyncio.run(exercise())
    assert result["ok"] is True
    assert result["required"] is False
    assert result["audit"] is None


def test_research_and_paper_share_normalized_history_fingerprint() -> None:
    paper = _build()
    assert paper["ok"] is True

    genome = _history_genome()
    manifest = history_requirement_manifest(
        genome
    )
    requirement_fingerprint = (
        history_requirement_fingerprint(
            genome
        )
    )
    cutoff = _candles()[6][
        "open_time"
    ]
    research = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        candle_sets={
            15: deepcopy(_candles()[1:7])
        },
        cutoff_open_times={15: cutoff},
    )

    assert research["ok"] is True
    assert (
        research["feature_history_fingerprint"]
        == paper["audit"][
            "feature_history_fingerprint"
        ]
    )
    assert [
        {
            key: str(row[key])
            for key in (
                "open_time",
                "open",
                "high",
                "low",
                "close",
            )
        }
        for row in research[
            "feature_history"
        ][15]
    ] == [
        {
            key: str(row[key])
            for key in (
                "open_time",
                "open",
                "high",
                "low",
                "close",
            )
        }
        for row in paper[
            "feature_history"
        ][15]
    ]


def test_shadow_reuses_same_point_in_time_feature_history() -> None:
    async def exercise():
        repo = FakeRepository()
        return await build_point_in_time_feature_history(
            repository=repo,
            genome=_history_genome(),
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
            audit_context={
                "runtime_context": "paper_shadow",
                "shadow_role": "challenger",
                "paper_shadow_run_id": "shadow-test",
            },
        )

    history = asyncio.run(exercise())
    assert history["ok"] is True
    assert history["required"] is True
    assert history["audit"]["runtime_context"] == "paper_shadow"

    signal = evaluate_shadow_signal(
        genome=_history_genome(),
        symbol="BTC/USD",
        intelligence_run=_run(),
        feature_history_result=history,
    )

    assert (
        signal["snapshot"]["paper_shadow_feature_history"][
            "feature_history_fingerprint"
        ]
        == history["audit"]["feature_history_fingerprint"]
    )
    assert (
        signal["snapshot"]["entry_rules"][0]["feature_source"]
        == "feature_adapter"
    )


def test_shadow_history_failure_blocks_instead_of_changing_semantics() -> None:
    blocked = {
        "ok": False,
        "required": True,
        "reason": "insufficient_feature_history",
        "feature_history": {},
        "audit": {
            "status": "blocked",
            "reason": "insufficient_feature_history",
            "runtime_context": "paper_shadow",
        },
    }

    signal = evaluate_shadow_signal(
        genome=_history_genome(),
        symbol="BTC/USD",
        intelligence_run=_run(),
        feature_history_result=blocked,
    )

    assert signal["action"] == "HOLD"
    assert signal["snapshot"]["failed_gate"] == "feature_history"
    assert (
        signal["snapshot"]["paper_shadow_feature_history"]["status"]
        == "blocked"
    )
