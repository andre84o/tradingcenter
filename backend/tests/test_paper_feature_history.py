from __future__ import annotations

import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone

from app.services.paper_feature_history import (
    FINALIZED_CANDLE_SOURCE,
    build_paper_feature_history,
    finalized_candle_fingerprint,
)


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
                    "feature": "above_mean",
                    "operator": "eq",
                    "value": True,
                }
            ],
            "exit_rules": [],
            "feature_adapters": {
                "above_mean": {
                    "feature_key": "above_mean",
                    "mode": "pattern_geometry",
                    "value_type": "boolean",
                    "primitive_features": ["candle_close"],
                    "history_spec": {
                        "lookback_bars": 3,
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
                                        "lookback": 3,
                                        "offset": 0,
                                    }
                                },
                            ],
                        },
                    },
                }
            },
        },
    }


def _candles() -> list[dict]:
    start = datetime(2026, 10, 6, tzinfo=timezone.utc)
    rows = []
    for index in range(5):
        price = 100 + index
        rows.append(
            {
                "open_time": (
                    start + timedelta(minutes=15 * index)
                ).isoformat(),
                "open": str(price),
                "high": str(price + 2),
                "low": str(price - 2),
                "close": str(price + 1),
                "volume_base": "10",
                "trade_count": 3,
                "source_kind": "market_candles",
            }
        )
    return rows


def _agent() -> dict:
    version_id = "11111111-1111-1111-1111-111111111111"
    return {
        "status": "active",
        "execution_mode": "paper",
        "execution_role": "champion",
        "strategy_version_id": version_id,
        "paper_activation_strategy_version_id": version_id,
        "paper_activation_id": 9,
        "paper_activation_status": "ACTIVE",
        "paper_activation_is_current_champion": True,
        "genome": _history_genome(),
    }


def _run() -> dict:
    rows = _candles()
    return {
        "quant_context": {
            "BTC/USD": {
                "15": {
                    "source_candle_open_time": rows[-1]["open_time"],
                    "close_price": rows[-1]["close"],
                }
            }
        }
    }


class FakeRepository:
    def __init__(self) -> None:
        self.rows = _candles()
        self.finalized: dict[str, dict] = {}
        self.reads = 0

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
        return deepcopy(self.rows[-limit:])

    async def finalize_feature_history_candles(
        self,
        *,
        candles,
    ):
        for candle in candles:
            self.finalized[
                candle["candle_fingerprint"]
            ] = deepcopy(candle)

    async def get_finalized_feature_history_candles(
        self,
        *,
        candle_fingerprints,
    ):
        return [
            deepcopy(self.finalized[value])
            for value in candle_fingerprints
            if value in self.finalized
        ]


def test_paper_provider_builds_from_finalized_ledger() -> None:
    async def exercise():
        repo = FakeRepository()
        result = await build_paper_feature_history(
            repository=repo,
            agent=_agent(),
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )

        assert result["ok"] is True
        assert result["required"] is True
        assert len(result["feature_history"][15]) == 3
        assert len(repo.finalized) == 3
        audit = result["audit"]
        assert audit["status"] == "ready"
        assert audit["feature_history_source"] == FINALIZED_CANDLE_SOURCE
        assert len(audit["feature_history_fingerprint"]) == 64
        assert len(
            audit["timeframes"]["15"][
                "finalized_candle_fingerprints"
            ]
        ) == 3

    asyncio.run(exercise())


def test_paper_provider_fails_closed_on_wrong_strategy_version() -> None:
    async def exercise():
        repo = FakeRepository()
        agent = _agent()
        agent["paper_activation_strategy_version_id"] = (
            "22222222-2222-2222-2222-222222222222"
        )
        result = await build_paper_feature_history(
            repository=repo,
            agent=agent,
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )

        assert result["ok"] is False
        assert result["reason"] == "strategy_version_mismatch"
        assert repo.reads == 0

    asyncio.run(exercise())


def test_paper_provider_requires_current_active_champion() -> None:
    async def exercise():
        repo = FakeRepository()
        agent = _agent()
        agent["paper_activation_is_current_champion"] = False
        result = await build_paper_feature_history(
            repository=repo,
            agent=agent,
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )

        assert result["ok"] is False
        assert result["reason"] == "paper_feature_history_unavailable"
        assert repo.reads == 0

    asyncio.run(exercise())


def test_paper_provider_skips_non_history_strategy() -> None:
    async def exercise():
        repo = FakeRepository()
        agent = _agent()
        agent["genome"] = {"strategy_type": "weighted_signal_v1"}
        result = await build_paper_feature_history(
            repository=repo,
            agent=agent,
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )

        assert result["ok"] is True
        assert result["required"] is False
        assert result["audit"] is None
        assert repo.reads == 0

    asyncio.run(exercise())


def test_provider_detects_finalized_ledger_mutation() -> None:
    class MutatingRepository(FakeRepository):
        async def get_finalized_feature_history_candles(
            self,
            *,
            candle_fingerprints,
        ):
            rows = await super().get_finalized_feature_history_candles(
                candle_fingerprints=candle_fingerprints
            )
            rows[-1]["close"] = "999"
            return rows

    async def exercise():
        result = await build_paper_feature_history(
            repository=MutatingRepository(),
            agent=_agent(),
            symbol="BTC/USD",
            exchange="kraken",
            intelligence_run=_run(),
        )
        assert result["ok"] is False
        assert result["reason"] == "feature_history_fingerprint_mismatch"

    asyncio.run(exercise())


def test_finalized_candle_fingerprint_detects_source_mutation() -> None:
    candle = _candles()[0]
    first = finalized_candle_fingerprint(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=15,
        candle=candle,
    )
    mutated = deepcopy(candle)
    mutated["close"] = "999"
    second = finalized_candle_fingerprint(
        exchange="kraken",
        symbol="BTC/USD",
        interval_minutes=15,
        candle=mutated,
    )

    assert len(first) == 64
    assert first != second
