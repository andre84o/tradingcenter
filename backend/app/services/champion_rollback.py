from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


ROLLBACK_POLICY_VERSION = "champion-auto-rollback-v1"

NO_ACTION = "NO_ACTION"
BLOCKED = "BLOCKED"
ROLLBACK_REQUIRED = "ROLLBACK_REQUIRED"
ROLLBACK_REGISTERED = "ROLLBACK_REGISTERED"


class ChampionRollbackError(RuntimeError):
    pass


def evaluate_automatic_rollback_policy(
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    action = str(snapshot.get("champion_action") or "").lower()
    previous_version_id = snapshot.get(
        "previous_champion_version_id"
    )
    activation_status = str(
        snapshot.get("execution_authority_status") or ""
    ).upper()
    agent_id = snapshot.get("agent_id")
    execution_halted = bool(snapshot.get("execution_halted"))
    halt_reason = str(
        snapshot.get("execution_halt_reason") or ""
    ).strip()
    champion_version_id = snapshot.get("strategy_version_id")
    agent_version_id = snapshot.get("agent_strategy_version_id")
    restore_mode = str(
        snapshot.get("target_restore_mode") or ""
    )
    seeded_target_healthy = bool(
        snapshot.get("seeded_target_healthy")
    )

    checks = {
        "champion_action": action,
        "previous_champion_version_id": (
            str(previous_version_id)
            if previous_version_id is not None
            else None
        ),
        "execution_authority_status": activation_status or None,
        "agent_id": str(agent_id) if agent_id is not None else None,
        "execution_halted": execution_halted,
        "execution_halt_reason": halt_reason or None,
        "strategy_binding_matches": (
            champion_version_id is not None
            and agent_version_id is not None
            and str(champion_version_id) == str(agent_version_id)
        ),
        "target_restore_mode": restore_mode or None,
        "seeded_target_healthy": seeded_target_healthy,
    }

    def result(decision: str, reason_code: str) -> dict[str, Any]:
        return {
            "decision": decision,
            "reason_code": reason_code,
            "policy_version": ROLLBACK_POLICY_VERSION,
            "checks": checks,
            "execution_authority": False,
            "automatic_activation": False,
            "risk_guard_bypassed": False,
        }

    if action != "promoted":
        return result(NO_ACTION, "current_champion_not_promoted")
    if previous_version_id is None:
        return result(BLOCKED, "previous_champion_missing")
    if activation_status != "ACTIVE":
        return result(NO_ACTION, "current_champion_not_active")
    if agent_id is None:
        return result(BLOCKED, "active_activation_missing_agent")
    if not checks["strategy_binding_matches"]:
        return result(BLOCKED, "strategy_binding_mismatch")
    if not execution_halted:
        return result(NO_ACTION, "execution_not_halted")
    if not halt_reason:
        return result(BLOCKED, "execution_halt_reason_missing")
    if restore_mode not in {"prior_activation", "seeded_incumbent"}:
        return result(BLOCKED, "rollback_target_not_restorable")
    if restore_mode == "seeded_incumbent" and not seeded_target_healthy:
        return result(BLOCKED, "seeded_rollback_target_unhealthy")

    return result(
        ROLLBACK_REQUIRED,
        "champion_execution_halted",
    )


class PostgresChampionRollbackRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for Champion rollback"
            )
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(
        self,
    ) -> AsyncIterator[AsyncConnection]:
        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
        )
        try:
            yield conn
            await conn.commit()
        except Exception:
            await conn.rollback()
            raise
        finally:
            await conn.close()

    async def evaluate_next(
        self,
        *,
        apply: bool = False,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("champion-auto-rollback-v1",),
                    )
                    if apply:
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            ("paper-promotion-gate-v2",),
                        )
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            ("champion-paper-active-v1",),
                        )

                    await cur.execute(
                        """
                        select
                          ch.id as champion_history_id,
                          ch.strategy_version_id,
                          ch.previous_champion_version_id,
                          ch.challenger_id,
                          ch.action as champion_action,
                          ch.reason_code as champion_reason_code
                        from public.champion_history ch
                        order by ch.created_at desc, ch.id desc
                        limit 1
                        for update
                        """
                    )
                    champion = await cur.fetchone()
                    if champion is None:
                        return {
                            "decision": NO_ACTION,
                            "reason_code": "no_champion",
                            "policy_version": ROLLBACK_POLICY_VERSION,
                            "execution_authority": False,
                            "automatic_activation": False,
                            "risk_guard_bypassed": False,
                        }
                    snapshot = dict(champion)

                    await cur.execute(
                        """
                        select
                          ca.activation_id,
                          ca.execution_authority_status,
                          ca.agent_id,
                          a.execution_halted,
                          a.execution_halt_reason,
                          a.status as agent_status,
                          a.execution_mode as agent_execution_mode,
                          a.execution_role,
                          a.strategy_version_id
                            as agent_strategy_version_id
                        from public.current_paper_strategy_activations ca
                        left join public.agents a
                          on a.id = ca.agent_id
                        where ca.champion_history_id = %s
                        order by ca.latest_event_at desc,
                                 ca.activation_id desc
                        limit 1
                        """,
                        (champion["champion_history_id"],),
                    )
                    activation = await cur.fetchone()
                    if activation is not None:
                        snapshot.update(dict(activation))

                    target_version_id = champion.get(
                        "previous_champion_version_id"
                    )
                    restore_mode = ""
                    seeded_target_healthy = False
                    target_source_agent_id: str | None = None
                    prior_activation_id: int | None = None

                    if target_version_id is not None:
                        await cur.execute(
                            """
                            select id
                            from public.paper_strategy_activations
                            where strategy_version_id = %s
                            order by created_at desc, id desc
                            limit 1
                            """,
                            (target_version_id,),
                        )
                        prior_activation = await cur.fetchone()
                        if prior_activation is not None:
                            restore_mode = "prior_activation"
                            prior_activation_id = int(
                                prior_activation["id"]
                            )
                        else:
                            await cur.execute(
                                """
                                select provenance
                                from public.strategy_versions
                                where id = %s
                                limit 1
                                """,
                                (target_version_id,),
                            )
                            target = await cur.fetchone()
                            provenance = (
                                target.get("provenance")
                                if target is not None
                                and isinstance(
                                    target.get("provenance"),
                                    dict,
                                )
                                else {}
                            )
                            if (
                                provenance.get("seed_source")
                                == "active_paper_agent"
                                and provenance.get("source_agent_id")
                            ):
                                restore_mode = "seeded_incumbent"
                                target_source_agent_id = str(
                                    provenance["source_agent_id"]
                                )
                                try:
                                    target_agent_uuid = UUID(
                                        target_source_agent_id
                                    )
                                except (TypeError, ValueError):
                                    target_agent_uuid = None
                                if target_agent_uuid is not None:
                                    await cur.execute(
                                        """
                                        select
                                          status,
                                          execution_mode,
                                          execution_halted
                                        from public.agents
                                        where id = %s
                                        limit 1
                                        """,
                                        (target_agent_uuid,),
                                    )
                                    seeded_agent = await cur.fetchone()
                                    seeded_target_healthy = bool(
                                        seeded_agent is not None
                                        and str(
                                            seeded_agent.get("status")
                                            or ""
                                        ).lower()
                                        == "active"
                                        and str(
                                            seeded_agent.get(
                                                "execution_mode"
                                            )
                                            or ""
                                        ).lower()
                                        == "paper"
                                        and not bool(
                                            seeded_agent.get(
                                                "execution_halted"
                                            )
                                        )
                                    )

                    snapshot["target_restore_mode"] = restore_mode
                    snapshot[
                        "seeded_target_healthy"
                    ] = seeded_target_healthy

                    policy = evaluate_automatic_rollback_policy(
                        snapshot
                    )
                    policy["champion_history_id"] = int(
                        champion["champion_history_id"]
                    )
                    policy["strategy_version_id"] = str(
                        champion["strategy_version_id"]
                    )
                    policy["target_strategy_version_id"] = (
                        str(target_version_id)
                        if target_version_id is not None
                        else None
                    )
                    policy["source_activation_id"] = (
                        int(snapshot["activation_id"])
                        if snapshot.get("activation_id") is not None
                        else None
                    )
                    policy["source_agent_id"] = (
                        str(snapshot["agent_id"])
                        if snapshot.get("agent_id") is not None
                        else None
                    )
                    policy["target_source_activation_id"] = (
                        prior_activation_id
                    )
                    policy["target_source_agent_id"] = (
                        target_source_agent_id
                    )
                    policy["apply_requested"] = bool(apply)

                    if policy["decision"] != ROLLBACK_REQUIRED:
                        return policy
                    if not apply:
                        return {
                            **policy,
                            "would_register_rollback": True,
                        }

                    reason_details = {
                        "rollback_policy_version": (
                            ROLLBACK_POLICY_VERSION
                        ),
                        "trigger": "execution_halted",
                        "execution_halt_reason": snapshot.get(
                            "execution_halt_reason"
                        ),
                        "source_champion_history_id": int(
                            champion["champion_history_id"]
                        ),
                        "source_activation_id": policy[
                            "source_activation_id"
                        ],
                        "source_agent_id": policy["source_agent_id"],
                        "target_restore_mode": restore_mode,
                        "target_source_activation_id": (
                            prior_activation_id
                        ),
                        "target_source_agent_id": (
                            target_source_agent_id
                        ),
                    }
                    provenance = {
                        **reason_details,
                        "automatic": True,
                        "execution_authority": False,
                        "automatic_activation": False,
                        "activation_authority_bypassed": False,
                        "risk_guard_bypassed": False,
                    }

                    await cur.execute(
                        """
                        insert into public.champion_history (
                          strategy_version_id,
                          previous_champion_version_id,
                          challenger_id,
                          action,
                          reason_code,
                          reason_details,
                          provenance
                        )
                        values (
                          %s,
                          %s,
                          %s,
                          'rollback',
                          'champion_execution_halted',
                          %s,
                          %s
                        )
                        returning *
                        """,
                        (
                            target_version_id,
                            champion["strategy_version_id"],
                            champion.get("challenger_id"),
                            Jsonb(reason_details),
                            Jsonb(provenance),
                        ),
                    )
                    rollback = dict(await cur.fetchone())
                    return {
                        **policy,
                        "decision": ROLLBACK_REGISTERED,
                        "reason_code": "champion_execution_halted",
                        "rollback_champion_history_id": int(
                            rollback["id"]
                        ),
                        "execution_authority": False,
                        "automatic_activation": False,
                        "risk_guard_bypassed": False,
                    }
        except Exception as exc:
            raise ChampionRollbackError(
                f"Champion automatic rollback failed: {exc}"
            ) from exc
