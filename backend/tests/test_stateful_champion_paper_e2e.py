from __future__ import annotations

import asyncio
import os
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.domain.models import TradeAction
from app.services.agent_strategy import evaluate_agent_signal
from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.feature_history import build_feature_history
from app.services.feature_history_contract import (
    FEATURE_HISTORY_SCHEMA_VERSION,
    history_requirement_fingerprint,
    history_requirement_manifest,
)
from app.services.paper_activation import (
    ACTIVE,
    PostgresPaperActivationRepository,
)
from app.services.paper_feature_history import (
    FINALIZED_CANDLE_SOURCE,
    build_paper_feature_history,
)
from app.services.postgres_repositories import (
    PostgresColonyRepository,
)
from app.services.promotion_gate import (
    PostgresPromotionGateRepository,
)
from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
)
from app.services.risk import evaluate_risk
from app.services.strategy_registry import (
    evaluate_registered_strategy,
)
from app.workers.colony import (
    _apply_champion_activation_gate,
    _execute_approved,
    _risk_context,
)

def _kraken_market_reference(symbol, price):
    """A Kraken REST-fallback reference with its venue execution context."""
    from app.services.execution_context import build_spot_execution_context

    return {
        "price_usd": str(price),
        "source": "kraken",
        "execution_context": build_spot_execution_context(
            venue="kraken",
            symbol=symbol,
            reference={"last_price": price, "source": "kraken"},
        ).to_snapshot(),
    }



DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def _passing_metrics() -> tuple[dict, dict, dict]:
    champion = {
        "observation_count": 192,
        "actionable_signals": 40,
        "mean_action_quality_pct": "0.20",
        "positive_action_rate_pct": "52",
    }
    challenger = {
        "observation_count": 192,
        "actionable_signals": 44,
        "mean_action_quality_pct": "0.35",
        "positive_action_rate_pct": "58",
    }
    comparison = {
        "observation_count": 192,
        "mean_action_quality_delta_pct": "0.15",
        "positive_action_rate_delta_pct": "6",
    }
    return champion, challenger, comparison


def _stateful_genome(lineage: str) -> dict:
    return {
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "day",
        "entry_cash_pct": 0.10,
        "risk_per_trade_pct": 0.01,
        "max_position_pct": 0.25,
        "stop_loss_pct": 0.02,
        "take_profit_rr": 2.0,
        "max_drawdown_pct": 0.20,
        "cooldown_minutes": 0,
        # PAPER holds a rule-spec Champion for its validated maximum hold.
        "research_max_hold_minutes": 7 * 24 * 60,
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
                            "segment_indexes": [2],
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


def _stateful_candles() -> list[dict]:
    start = datetime(
        2025,
        1,
        1,
        tzinfo=timezone.utc,
    )
    values = [
        ("99", "101", "98", "100"),
        ("100", "102", "99", "101"),
        ("101", "103", "100", "102"),
        ("102", "104", "101", "103"),
        ("103", "104", "98", "99"),
        ("99", "102", "98.5", "101.5"),
        ("101.5", "103", "100", "102"),
        # This is deliberately after the Quant cutoff.
        ("102", "110", "101", "109"),
    ]
    return [
        {
            "open_time": (
                start
                + timedelta(minutes=15 * index)
            ),
            "open": o,
            "high": h,
            "low": l,
            "close": c,
            "vwap": c,
            "volume_base": "10",
            "trade_count": 3,
        }
        for index, (o, h, l, c)
        in enumerate(values)
    ]


async def _insert_market_candles(
    *,
    symbol: str,
    candles: list[dict],
) -> None:
    assert DATABASE_URL is not None
    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            for candle in candles:
                await cur.execute(
                    """
                    insert into public.market_candles (
                        exchange,
                        symbol,
                        interval_minutes,
                        open_time,
                        open,
                        high,
                        low,
                        close,
                        vwap,
                        volume_base,
                        trade_count
                    )
                    values (
                        'kraken', %s, 15, %s,
                        %s, %s, %s, %s, %s, %s, %s
                    )
                    on conflict (
                        exchange,
                        symbol,
                        interval_minutes,
                        open_time
                    )
                    do update set
                        open = excluded.open,
                        high = excluded.high,
                        low = excluded.low,
                        close = excluded.close,
                        vwap = excluded.vwap,
                        volume_base = excluded.volume_base,
                        trade_count = excluded.trade_count,
                        updated_at = now()
                    """,
                    (
                        symbol,
                        candle["open_time"],
                        candle["open"],
                        candle["high"],
                        candle["low"],
                        candle["close"],
                        candle["vwap"],
                        candle["volume_base"],
                        candle["trade_count"],
                    ),
                )
        await conn.commit()
    finally:
        await conn.close()


async def _delete_market_candle(
    *,
    symbol: str,
    open_time: datetime,
) -> None:
    assert DATABASE_URL is not None
    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                delete from public.market_candles
                where exchange = 'kraken'
                  and symbol = %s
                  and interval_minutes = 15
                  and open_time = %s
                """,
                (symbol, open_time),
            )
        await conn.commit()
    finally:
        await conn.close()


def test_stateful_champion_feature_history_to_paper_e2e() -> None:
    asyncio.run(_exercise_stateful_champion_e2e())


async def _exercise_stateful_champion_e2e() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    symbol = f"CI{suffix.upper()}/USD"
    lineage = f"ci-stateful-{suffix}"
    genome = _stateful_genome(lineage)
    candles = _stateful_candles()
    cutoff = candles[6]["open_time"]

    # Historical Research side: the exact source-grounded stateful rule is
    # validated through the Shared Feature History Builder before registry use.
    manifest = history_requirement_manifest(
        genome
    )
    requirement_fingerprint = (
        history_requirement_fingerprint(
            genome
        )
    )
    historical = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        candle_sets={
            15: [
                {
                    key: value
                    for key, value in candle.items()
                    if key != "vwap"
                }
                for candle in candles[1:7]
            ]
        },
        cutoff_open_times={15: cutoff},
    )
    assert historical["ok"] is True
    assert (
        historical["feature_history_schema_version"]
        == FEATURE_HISTORY_SCHEMA_VERSION
    )
    historical_signal = evaluate_registered_strategy(
        genome=genome,
        snapshots={
            15: {
                "close_price": candles[6]["close"],
                "candle_close": candles[6]["close"],
            }
        },
        current_price=Decimal(
            candles[6]["close"]
        ),
        feature_history=(
            historical["feature_history"]
        ),
    )
    assert historical_signal is not None
    assert historical_signal.action == TradeAction.BUY

    await _insert_market_candles(
        symbol=symbol,
        candles=candles,
    )

    registry = PostgresChallengerRepository(
        database_url=DATABASE_URL
    )
    promotion_gate = PostgresPromotionGateRepository(
        database_url=DATABASE_URL
    )
    activation_repository = PostgresPaperActivationRepository(
        database_url=DATABASE_URL
    )
    colony = PostgresColonyRepository(
        database_url=DATABASE_URL
    )

    incumbent_lineage = f"ci-stateful-incumbent-{suffix}"
    incumbent_genome = {
        "lineage": incumbent_lineage,
        "trading_style": "day",
        "entry_threshold": 0.5,
        "exit_threshold": 0.5,
    }
    seed_agents = await colony.ensure_seed_agents(
        seed_genomes=[incumbent_genome],
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    seed_agent = next(
        row
        for row in seed_agents
        if row["lineage"] == incumbent_lineage
    )
    seed_before = await colony.get_agent(seed_agent["id"])

    incumbent = await registry.create_strategy_version(
        lineage=incumbent_lineage,
        version=f"v1-{suffix}",
        strategy_type="weighted_signal_v1",
        config_snapshot=incumbent_genome,
        provenance={
            "test": True,
            "source_agent_id": str(seed_agent["id"]),
        },
    )
    promoted_version = await registry.create_strategy_version(
        lineage=lineage,
        version=f"v1-{suffix}",
        strategy_type="research_rule_spec_v1",
        config_snapshot=genome,
        provenance={
            "test": True,
            "source_derived": True,
            "history_requirement_fingerprint": (
                requirement_fingerprint
            ),
            "feature_engine_version": (
                FEATURE_ENGINE_VERSION
            ),
            "feature_history_schema_version": (
                FEATURE_HISTORY_SCHEMA_VERSION
            ),
        },
    )
    challenger = await registry.create_challenger(
        strategy_version_id=promoted_version["id"],
        parent_champion_version_id=incumbent["id"],
        source_kind="manual",
        provenance={
            "test": True,
            "source_derived": True,
            "promotion_evidence_override": True,
        },
    )
    await registry.record_champion_transition(
        strategy_version_id=incumbent["id"],
        action="seeded",
        reason_code="ci_stateful_seed",
        reason_details={
            "source_agent_id": str(seed_agent["id"]),
        },
        provenance={
            "test": True,
            "source_agent_id": str(seed_agent["id"]),
        },
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="validation_passed",
        source="research",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="marked_eligible",
        source="research",
    )

    shadow_run = await registry.create_paper_shadow_run(
        challenger_id=challenger["id"],
        champion_strategy_version_id=incumbent["id"],
        challenger_strategy_version_id=promoted_version["id"],
        provenance={"execution_authority": False},
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="started",
    )
    champion_metrics, challenger_metrics, comparison_metrics = (
        _passing_metrics()
    )
    await registry.save_paper_shadow_result(
        paper_shadow_run_id=shadow_run["id"],
        evaluator_version="ci-stateful-paper-e2e-v1",
        champion_metrics=champion_metrics,
        challenger_metrics=challenger_metrics,
        comparison_metrics=comparison_metrics,
        provenance={
            "execution_authority": False,
            "promotion_authority": False,
        },
    )
    await registry.append_paper_shadow_event(
        paper_shadow_run_id=shadow_run["id"],
        event_type="completed",
    )
    await registry.append_challenger_event(
        challenger_id=challenger["id"],
        event_type="shadow_completed",
        source="paper_shadow",
    )

    promotion = await promotion_gate.evaluate_next(
        challenger_id=challenger["id"]
    )
    assert promotion is not None
    assert promotion["decision"] == "PROMOTED"
    assert promotion["execution_authority"] is False

    activation = (
        await activation_repository.ensure_pending_for_current_champion()
    )
    assert activation is not None
    assert activation[
        "execution_authority_status"
    ] == "PENDING"

    active_event = await activation_repository.transition(
        activation_id=int(activation["id"]),
        to_status=ACTIVE,
        reason_code="STATEFUL_E2E_OPERATOR_APPROVED",
        actor="operator:pytest",
        evidence={
            "operator_approved": True,
            "no_lookahead_approved": True,
            "test_database_only": True,
        },
        execution_enabled=True,
        birth_capital_usd=Decimal("1000"),
        day_max_hold_minutes=1080,
        swing_max_hold_minutes=4320,
    )
    assert active_event["execution_authority"] is True

    current = await activation_repository.get_current_activation(
        activation_id=int(activation["id"])
    )
    assert current is not None
    assert str(current["agent_id"]) == str(seed_agent["id"])
    agent = next(
        row
        for row in await colony.get_active_agents()
        if str(row["id"]) == str(current["agent_id"])
    )
    assert agent["execution_role"] == "champion"
    assert agent["execution_mode"] == "paper"
    assert agent["paper_activation_status"] == ACTIVE
    assert agent["max_holding_minutes"] == 7 * 24 * 60
    assert agent[
        "paper_activation_is_current_champion"
    ] is True
    assert (
        str(agent["strategy_version_id"])
        == str(promoted_version["id"])
    )
    assert agent["agent_number"] == seed_before["agent_number"]
    assert agent["lineage"] == seed_before["lineage"]
    assert agent["born_at"] == seed_before["born_at"]
    assert (
        Decimal(str(agent["birth_capital_usd"]))
        == Decimal(str(seed_before["birth_capital_usd"]))
    )
    assert (
        str(
            agent[
                "paper_activation_strategy_version_id"
            ]
        )
        == str(promoted_version["id"])
    )

    intelligence_run = {
        "quant_context": {
            symbol: {
                "15": {
                    "source_candle_open_time": cutoff,
                    "close_price": candles[6]["close"],
                    "candle_close": candles[6]["close"],
                }
            }
        },
        "outputs": [],
        "final_decisions": {},
    }
    runtime = await build_paper_feature_history(
        repository=colony,
        agent=agent,
        symbol=symbol,
        exchange="kraken",
        intelligence_run=intelligence_run,
    )
    assert runtime["ok"] is True
    assert runtime["required"] is True
    assert runtime["audit"][
        "feature_history_source"
    ] == FINALIZED_CANDLE_SOURCE
    assert runtime["audit"][
        "history_requirement_fingerprint"
    ] == requirement_fingerprint
    assert runtime["audit"][
        "feature_engine_version"
    ] == FEATURE_ENGINE_VERSION
    assert runtime["audit"][
        "feature_history_schema_version"
    ] == FEATURE_HISTORY_SCHEMA_VERSION

    runtime_rows = runtime[
        "feature_history"
    ][15]
    assert len(runtime_rows) == 6
    assert runtime_rows[-1][
        "open_time"
    ] == cutoff
    assert candles[7][
        "open_time"
    ] not in {
        row["open_time"]
        for row in runtime_rows
    }
    assert (
        runtime["audit"][
            "feature_history_fingerprint"
        ]
        == historical[
            "feature_history_fingerprint"
        ]
    )

    signal = evaluate_agent_signal(
        genome=agent["genome"],
        symbol=symbol,
        intelligence_run=intelligence_run,
        paper_execution_authorized=True,
        feature_history=runtime[
            "feature_history"
        ],
    )
    signal = _apply_champion_activation_gate(
        agent=agent,
        signal=signal,
    )
    assert signal.action == TradeAction.BUY
    assert signal.snapshot[
        "paper_activation"
    ]["authorized"] is True

    context, _ = await _risk_context(
        repository=colony,
        agent=agent,
        symbol=symbol,
        price=Decimal(
            candles[6]["close"]
        ),
    )
    approval = evaluate_risk(
        action=signal.action,
        confidence=signal.confidence,
        context=context,
        fee_bps=Decimal("0"),
    )
    assert approval.approved is True
    assert approval.approved_action == TradeAction.BUY
    assert (
        approval.approved_notional_usd
        == Decimal("100.0")
    )

    decision_id = await colony.save_decision(
        agent_id=agent["id"],
        symbol=symbol,
        action=signal.action,
        confidence=signal.confidence,
        rationale=signal.rationale,
        strategy_score=signal.score,
        strategy_snapshot={
            **signal.snapshot,
            "paper_feature_history": (
                runtime["audit"]
            ),
        },
        intelligence_run_id=None,
        market_snapshot={
            "price_usd": candles[6]["close"],
            "source": "pytest",
        },
    )
    await colony.save_feature_history_audit(
        decision_id=decision_id,
        audit=runtime["audit"],
    )
    await colony.save_risk_evaluation(
        decision_id=decision_id,
        agent_id=agent["id"],
        symbol=symbol,
        approval=approval,
        snapshot={"test": "stateful-paper-e2e"},
    )
    assert await _execute_approved(
        repository=colony,
        agent=agent,
        symbol=symbol,
        price=Decimal(
            candles[6]["close"]
        ),
        decision_id=decision_id,
        approval=approval,
        market_reference=_kraken_market_reference(
            symbol, Decimal(candles[6]["close"])
        ),
    ) is True

    persisted_audit = (
        await colony.get_feature_history_audit(
            decision_id=decision_id
        )
    )
    assert persisted_audit is not None
    assert (
        persisted_audit[
            "feature_history_fingerprint"
        ]
        == historical[
            "feature_history_fingerprint"
        ]
    )
    assert (
        str(
            persisted_audit[
                "strategy_version_id"
            ]
        )
        == str(promoted_version["id"])
    )

    replay = build_feature_history(
        requirement_manifest=manifest,
        requirement_fingerprint=(
            requirement_fingerprint
        ),
        candle_sets={
            15: deepcopy(runtime_rows)
        },
        cutoff_open_times={15: cutoff},
    )
    assert replay["ok"] is True
    assert (
        replay["feature_history_fingerprint"]
        == persisted_audit[
            "feature_history_fingerprint"
        ]
    )

    # A missing bar blocks the next history evaluation. The immutable
    # provenance for the already-persisted decision remains intact.
    await _delete_market_candle(
        symbol=symbol,
        open_time=candles[4][
            "open_time"
        ],
    )
    blocked = await build_paper_feature_history(
        repository=colony,
        agent=agent,
        symbol=symbol,
        exchange="kraken",
        intelligence_run=intelligence_run,
    )
    assert blocked["ok"] is False
    assert blocked["reason"] in {
        "feature_history_gap",
        "insufficient_feature_history",
    }

    stale_agent = deepcopy(agent)
    stale_agent[
        "paper_activation_is_current_champion"
    ] = False
    stale = await build_paper_feature_history(
        repository=colony,
        agent=stale_agent,
        symbol=symbol,
        exchange="kraken",
        intelligence_run=intelligence_run,
    )
    assert stale["ok"] is False
    assert (
        stale["reason"]
        == "paper_feature_history_unavailable"
    )

    live_agent = deepcopy(agent)
    live_agent["execution_mode"] = "live"
    live = await build_paper_feature_history(
        repository=colony,
        agent=live_agent,
        symbol=symbol,
        exchange="kraken",
        intelligence_run=intelligence_run,
    )
    assert live["ok"] is False
    assert (
        live["reason"]
        == "paper_feature_history_unavailable"
    )
