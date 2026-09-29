import asyncio
import os
from decimal import Decimal
from uuid import uuid4

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.learning_repository import (
    PostgresLearningRepository,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_ai_shadow_summary_uses_same_sample_naive_baselines() -> None:
    asyncio.run(_exercise_ai_shadow_summary())


async def _exercise_ai_shadow_summary() -> None:
    assert DATABASE_URL is not None
    repository = PostgresLearningRepository(
        database_url=DATABASE_URL
    )
    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    run_ids = []
    directional_model = f"shadow-directional-{uuid4()}"
    risk_model = f"shadow-risk-{uuid4()}"

    async def create_output(
        *,
        role: str,
        provider: str,
        model: str,
    ) -> tuple[str, int]:
        run_id = uuid4()
        run_ids.append(run_id)
        async with conn.cursor() as cur:
            await cur.execute(
                """
                insert into public.intelligence_runs (
                    id, exchange, symbols, status,
                    completed_at, quant_context
                )
                values (
                    %s, 'kraken', array['BTC/USD'],
                    'completed', now(),
                    '{"BTC/USD":{"1":{"close_price":"100"}}}'::jsonb
                )
                """,
                (run_id,),
            )
            await cur.execute(
                """
                insert into public.intelligence_outputs (
                    run_id, role, provider, model,
                    output, raw_text, estimated_cost_usd
                )
                values (
                    %s, %s, %s, %s,
                    '{}'::jsonb, '{}', 0.01
                )
                returning id
                """,
                (
                    run_id,
                    role,
                    provider,
                    model,
                ),
            )
            output_id = int(
                (await cur.fetchone())["id"]
            )
        await conn.commit()
        return str(run_id), output_id

    async def save_sample(
        *,
        role: str,
        provider: str,
        model: str,
        prediction_kind: str,
        predicted_direction: str | None,
        risk_signal: str | None,
        future_direction: str,
        forward_return_pct: str,
        correct: bool | None,
        reused_cache: bool = False,
    ) -> None:
        run_id, output_id = await create_output(
            role=role,
            provider=provider,
            model=model,
        )
        await repository.save_ai_shadow_outcome(
            {
                "intelligence_run_id": run_id,
                "intelligence_output_id": output_id,
                "role": role,
                "provider": provider,
                "model": model,
                "symbol": "BTC/USD",
                "horizon_minutes": 60,
                "prediction_at": "2026-09-29T00:00:00+00:00",
                "prediction_kind": prediction_kind,
                "predicted_direction": predicted_direction,
                "risk_signal": risk_signal,
                "prediction_confidence": None,
                "reference_price_usd": "100",
                "horizon_at": "2026-09-29T01:00:00+00:00",
                "horizon_close_time": "2026-09-29T01:00:00+00:00",
                "horizon_close_price_usd": (
                    "101"
                    if Decimal(forward_return_pct) >= 0
                    else "99"
                ),
                "forward_return_pct": forward_return_pct,
                "mfe_pct": "1",
                "mae_pct": "1",
                "future_direction": future_direction,
                "correct": correct,
                "scoring_rule": "ci",
                "estimated_cost_usd": "0.01",
                "reused_cache": reused_cache,
                "prediction_snapshot": {},
            }
        )

    try:
        await save_sample(
            role="quant",
            provider="deepseek",
            model=directional_model,
            prediction_kind="directional",
            predicted_direction="up",
            risk_signal=None,
            future_direction="up",
            forward_return_pct="1",
            correct=True,
        )
        await save_sample(
            role="quant",
            provider="deepseek",
            model=directional_model,
            prediction_kind="directional",
            predicted_direction="up",
            risk_signal=None,
            future_direction="up",
            forward_return_pct="2",
            correct=True,
            reused_cache=True,
        )
        await save_sample(
            role="quant",
            provider="deepseek",
            model=directional_model,
            prediction_kind="directional",
            predicted_direction="down",
            risk_signal=None,
            future_direction="down",
            forward_return_pct="-1",
            correct=True,
        )

        await save_sample(
            role="critic",
            provider="anthropic",
            model=risk_model,
            prediction_kind="risk",
            predicted_direction=None,
            risk_signal="avoid_long",
            future_direction="down",
            forward_return_pct="-1",
            correct=True,
        )
        await save_sample(
            role="critic",
            provider="anthropic",
            model=risk_model,
            prediction_kind="risk",
            predicted_direction=None,
            risk_signal="avoid_long",
            future_direction="down",
            forward_return_pct="-2",
            correct=True,
        )
        await save_sample(
            role="critic",
            provider="anthropic",
            model=risk_model,
            prediction_kind="risk",
            predicted_direction=None,
            risk_signal="avoid_long",
            future_direction="up",
            forward_return_pct="1",
            correct=False,
        )
        await save_sample(
            role="critic",
            provider="anthropic",
            model=risk_model,
            prediction_kind="risk",
            predicted_direction=None,
            risk_signal="caution",
            future_direction="up",
            forward_return_pct="1",
            correct=None,
        )

        summary = await repository.get_ai_shadow_summary()
        directional = next(
            row
            for row in summary
            if row["model"] == directional_model
        )
        risk = next(
            row
            for row in summary
            if row["model"] == risk_model
        )

        assert directional["samples"] == 3
        assert directional["scored_samples"] == 3
        assert directional["best_naive_strategy"] == "always_up"
        assert directional["always_up_accuracy"] == Decimal(
            "0.66666666666666666667"
        )
        assert directional["accuracy"] == Decimal("1.00000000000000000000")
        assert directional["edge_vs_best_naive_pp"] == Decimal(
            "33.33333333333333333300"
        )
        assert directional["fresh_samples"] == 2
        assert directional["reused_samples"] == 1
        assert directional["fresh_accuracy"] == Decimal(
            "1.00000000000000000000"
        )
        assert directional["reused_accuracy"] == Decimal(
            "1.00000000000000000000"
        )

        assert risk["samples"] == 4
        assert risk["scored_samples"] == 3
        assert risk["scoring_coverage"] == Decimal(
            "0.75000000000000000000"
        )
        assert risk["best_naive_strategy"] == "always_avoid_long"
        assert risk["always_avoid_long_accuracy"] == Decimal(
            "0.66666666666666666667"
        )
        assert risk["accuracy"] == Decimal(
            "0.66666666666666666667"
        )
        assert risk["edge_vs_best_naive_pp"] == Decimal(
            "0E-20"
        )
    finally:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                delete from public.intelligence_runs
                where id = any(%s::uuid[])
                """,
                (run_ids,),
            )
        await conn.commit()
        await conn.close()
