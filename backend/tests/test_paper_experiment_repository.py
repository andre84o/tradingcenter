import asyncio
import os
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import pytest
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.paper_experiment_repository import (
    PaperExperimentRepositoryError,
    PostgresPaperExperimentRepository,
)
from app.services.paper_experiments import (
    build_runtime_sizing_overlay,
    choose_variant,
)


DATABASE_URL = os.getenv("TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not DATABASE_URL,
    reason="TEST_DATABASE_URL is not configured",
)


def test_paper_experiment_repository_enforces_variant_identity() -> None:
    asyncio.run(_exercise_paper_experiment_repository())


async def _insert_agent(
    conn: AsyncConnection,
    *,
    suffix: str,
    agent_id: UUID | None = None,
):
    async with conn.cursor() as cur:
        await cur.execute(
            """
            insert into public.agents (
              id,
              lineage,
              model_provider,
              model_name,
              birth_capital_usd,
              gross_equity_usd,
              net_equity_usd,
              peak_net_equity_usd,
              genome
            )
            values (%s, %s, 'python', 'ci', 1000, 1000, 1000, 1000, %s)
            returning id
            """,
            (
                agent_id or uuid4(),
                f"ci-paper-experiment-{suffix}",
                Jsonb({"strategy_type": "weighted_signal_v1"}),
            ),
        )
        row = await cur.fetchone()
        assert row is not None
        return row["id"]


async def _insert_decision(
    conn: AsyncConnection,
    *,
    agent_id,
):
    async with conn.cursor() as cur:
        await cur.execute(
            """
            insert into public.agent_decisions (
              agent_id,
              symbol,
              action,
              confidence,
              rationale_summary,
              market_snapshot,
              strategy_score,
              strategy_snapshot
            )
            values (
              %s,
              'BTC/USD',
              'hold',
              0.5,
              'ci experiment exposure',
              '{}'::jsonb,
              0,
              '{}'::jsonb
            )
            returning id
            """,
            (agent_id,),
        )
        row = await cur.fetchone()
        assert row is not None
        return row["id"]


async def _exercise_paper_experiment_repository() -> None:
    assert DATABASE_URL is not None
    suffix = uuid4().hex[:10]
    repository = PostgresPaperExperimentRepository(
        database_url=DATABASE_URL
    )

    experiment, created = await repository.create_experiment(
        experiment_key=f"ci-entry-cash-{suffix}",
        name=f"CI entry cash {suffix}",
        hypothesis="Frozen sizing variants stay isolated.",
        assignment_salt=f"ci-salt-{suffix}",
        variants=[
            {
                "key": "control",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.08"},
            },
            {
                "key": "treatment",
                "weight": 1,
                "parameters": {"entry_cash_pct": "0.10"},
            },
        ],
        metrics_contract={
            "primary": "economic_pnl_after_entry_ai_cost_usd"
        },
    )
    assert created is True
    assert experiment["status"] == "DRAFT"
    assert not any(experiment["authority"].values())

    conn = await AsyncConnection.connect(
        DATABASE_URL,
        row_factory=dict_row,
    )
    try:
        selected_ids: dict[str, UUID] = {}
        for index in range(1, 500):
            candidate_id = uuid5(
                NAMESPACE_URL,
                f"{experiment['id']}:{index}",
            )
            variant_key, _ = choose_variant(
                experiment_id=experiment["id"],
                definition_fingerprint=(
                    experiment["definition_fingerprint"]
                ),
                assignment_salt=experiment["assignment_salt"],
                agent_id=candidate_id,
                variants=experiment["variants"],
            )
            selected_ids.setdefault(variant_key, candidate_id)
            if {"control", "treatment"} <= set(selected_ids):
                break

        assert {"control", "treatment"} <= set(selected_ids)

        control_agent_id = await _insert_agent(
            conn,
            suffix=f"{suffix}-control",
            agent_id=selected_ids["control"],
        )
        treatment_agent_id = await _insert_agent(
            conn,
            suffix=f"{suffix}-treatment",
            agent_id=selected_ids["treatment"],
        )
        late_agent_id = await _insert_agent(
            conn,
            suffix=f"{suffix}-late",
        )
        await conn.commit()

        control_assignment = await repository.assign_agent(
            experiment_id=experiment["id"],
            agent_id=control_agent_id,
        )
        treatment_assignment = await repository.assign_agent(
            experiment_id=experiment["id"],
            agent_id=treatment_agent_id,
        )
        assert control_assignment["variant_key"] == "control"
        assert treatment_assignment["variant_key"] == "treatment"

        agent_id = control_agent_id
        assignment = control_assignment
        repeated = await repository.assign_agent(
            experiment_id=experiment["id"],
            agent_id=agent_id,
        )
        assert repeated["id"] == assignment["id"]
        assert repeated["variant_key"] == assignment["variant_key"]
        assert assignment["variant_key"] in {
            "control",
            "treatment",
        }

        await repository.append_event(
            experiment_id=experiment["id"],
            event_type="started",
            details={"test": True},
        )
        running = await repository.get_experiment(
            experiment_id=experiment["id"]
        )
        assert running is not None
        assert running["status"] == "RUNNING"
        assert running["enrollment_policy"] == "fixed_pre_start_v1"

        control_runtime = (
            await repository.get_active_runtime_assignments(
                agent_id=control_agent_id,
            )
        )
        treatment_runtime = (
            await repository.get_active_runtime_assignments(
                agent_id=treatment_agent_id,
            )
        )
        assert len(control_runtime) == 1
        assert len(treatment_runtime) == 1
        assert control_runtime[0]["variant_key"] == "control"
        assert treatment_runtime[0]["variant_key"] == "treatment"

        control_overlay = build_runtime_sizing_overlay(
            base_genome={"entry_cash_pct": "0.07"},
            assignments=control_runtime,
        )
        treatment_overlay = build_runtime_sizing_overlay(
            base_genome={"entry_cash_pct": "0.07"},
            assignments=treatment_runtime,
        )
        assert (
            control_overlay["effective_genome"]["entry_cash_pct"]
            == "0.08"
        )
        assert (
            treatment_overlay["effective_genome"]["entry_cash_pct"]
            == "0.1"
        )

        with pytest.raises(
            PaperExperimentRepositoryError,
            match="assignments are frozen",
        ):
            await repository.assign_agent(
                experiment_id=experiment["id"],
                agent_id=late_agent_id,
            )

        decision_id = await _insert_decision(
            conn,
            agent_id=agent_id,
        )
        await conn.commit()

        inserted = await repository.record_decision_exposures(
            agent_id=agent_id,
            decision_id=decision_id,
            context_snapshot={"test": True},
            assignment_ids=[assignment["id"]],
        )
        assert inserted == 1
        assert (
            await repository.record_decision_exposures(
                agent_id=agent_id,
                decision_id=decision_id,
                context_snapshot={"test": True},
                assignment_ids=[assignment["id"]],
            )
            == 0
        )

        detail = await repository.get_experiment(
            experiment_id=experiment["id"]
        )
        assert detail is not None
        row = next(
            item
            for item in detail["variant_metrics"]
            if item["variant_key"] == assignment["variant_key"]
        )
        assert row["assignments"] == 1
        assert row["exposures"] == 1
        assert row["outcomes"] == 0

        async with conn.cursor() as cur:
            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.paper_experiment_assignments (
                      experiment_id,
                      agent_id,
                      variant_key,
                      assignment_fingerprint
                    )
                    values (%s, %s, 'not-defined', %s)
                    """,
                    (
                        experiment["id"],
                        late_agent_id,
                        "f" * 64,
                    ),
                )
            await conn.rollback()

            wrong_variant = (
                "treatment"
                if assignment["variant_key"] == "control"
                else "control"
            )
            second_decision_id = await _insert_decision(
                conn,
                agent_id=agent_id,
            )
            await conn.commit()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    insert into public.paper_experiment_exposures (
                      experiment_id,
                      assignment_id,
                      agent_id,
                      decision_id,
                      variant_key,
                      context_snapshot
                    )
                    values (%s, %s, %s, %s, %s, '{}'::jsonb)
                    """,
                    (
                        experiment["id"],
                        assignment["id"],
                        agent_id,
                        second_decision_id,
                        wrong_variant,
                    ),
                )
            await conn.rollback()

            with pytest.raises(Exception):
                await cur.execute(
                    """
                    update public.paper_experiments
                    set name = 'mutated'
                    where id = %s
                    """,
                    (experiment["id"],),
                )
            await conn.rollback()
    finally:
        await conn.close()
