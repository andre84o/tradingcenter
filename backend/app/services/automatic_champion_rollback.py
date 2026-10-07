from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.knowledge_bank import canonical_fingerprint


AUTOMATIC_ROLLBACK_POLICY_VERSION = "automatic-champion-rollback-v1"
AUTOMATIC_ROLLBACK_TRIGGER = "execution_halted=true"


class AutomaticChampionRollbackError(RuntimeError):
    pass


def _authority() -> dict[str, bool]:
    return {
        "automatic_activation": False,
        "execution_authority": False,
        "paper_agent_mutation": False,
        "risk_guard_mutation": False,
        "promotion_authority": False,
        "live_authority": False,
    }


def evaluate_automatic_rollback(
    snapshot: dict[str, Any] | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "policy_version": AUTOMATIC_ROLLBACK_POLICY_VERSION,
        "trigger_condition": AUTOMATIC_ROLLBACK_TRIGGER,
        "decision": "NO_ACTION",
        "reason_code": "no_current_champion",
        "rollback_required": False,
        "rollback_target_strategy_version_id": None,
        "rollback_evidence_fingerprint": None,
        "authority": _authority(),
    }
    if not isinstance(snapshot, dict):
        return result

    result.update(
        {
            "champion_history_id": snapshot.get("champion_history_id"),
            "current_strategy_version_id": str(
                snapshot.get("strategy_version_id") or ""
            ) or None,
            "previous_champion_version_id": str(
                snapshot.get("previous_champion_version_id") or ""
            ) or None,
            "activation_id": snapshot.get("activation_id"),
            "activation_status": snapshot.get(
                "execution_authority_status"
            ),
            "agent_id": str(snapshot.get("agent_id") or "") or None,
            "execution_halted": bool(
                snapshot.get("execution_halted")
            ),
            "execution_halt_reason": str(
                snapshot.get("execution_halt_reason") or ""
            ) or None,
        }
    )

    if str(snapshot.get("action") or "").lower() != "promoted":
        result["reason_code"] = "current_champion_not_promoted"
        return result
    if not snapshot.get("previous_champion_version_id"):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "previous_champion_missing"
        return result
    if snapshot.get("activation_id") is None:
        result["reason_code"] = "current_champion_not_activated"
        return result
    if (
        str(snapshot.get("execution_authority_status") or "").upper()
        != "ACTIVE"
    ):
        result["reason_code"] = "current_champion_activation_not_active"
        return result
    if snapshot.get("agent_id") is None:
        result["decision"] = "BLOCKED"
        result["reason_code"] = "active_activation_missing_agent"
        return result
    if str(snapshot.get("agent_execution_role") or "") != "champion":
        result["decision"] = "BLOCKED"
        result["reason_code"] = "activation_agent_role_mismatch"
        return result
    if str(snapshot.get("agent_execution_mode") or "") != "paper":
        result["decision"] = "BLOCKED"
        result["reason_code"] = "activation_agent_mode_mismatch"
        return result
    if str(
        snapshot.get("agent_strategy_version_id") or ""
    ) != str(snapshot.get("strategy_version_id") or ""):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "activation_strategy_version_mismatch"
        return result
    if not bool(snapshot.get("execution_halted")):
        result["reason_code"] = "current_champion_not_halted"
        return result

    halt_reason = str(
        snapshot.get("execution_halt_reason") or ""
    ).strip().upper()
    if not halt_reason:
        result["decision"] = "BLOCKED"
        result["reason_code"] = "execution_halt_reason_missing"
        return result
    if (
        snapshot.get("target_activation_id") is None
        and snapshot.get("target_seed_champion_history_id") is None
    ):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "rollback_target_provenance_missing"
        return result

    fingerprint = canonical_fingerprint(
        {
            "policy_version": AUTOMATIC_ROLLBACK_POLICY_VERSION,
            "champion_history_id": snapshot["champion_history_id"],
            "strategy_version_id": str(snapshot["strategy_version_id"]),
            "previous_champion_version_id": str(
                snapshot["previous_champion_version_id"]
            ),
            "activation_id": snapshot["activation_id"],
            "agent_id": str(snapshot["agent_id"]),
            "execution_halt_reason": halt_reason,
            "target_activation_id": snapshot.get(
                "target_activation_id"
            ),
            "target_seed_champion_history_id": snapshot.get(
                "target_seed_champion_history_id"
            ),
        }
    )
    result.update(
        {
            "decision": "ROLLBACK_REQUIRED",
            "reason_code": "active_champion_execution_halted",
            "rollback_required": True,
            "rollback_target_strategy_version_id": str(
                snapshot["previous_champion_version_id"]
            ),
            "rollback_evidence_fingerprint": fingerprint,
        }
    )
    return result


class PostgresAutomaticChampionRollbackRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for automatic Champion rollback"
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

    async def _snapshot(self, cur: Any) -> dict[str, Any] | None:
        await cur.execute(
            """
            select
              ch.id as champion_history_id,
              ch.action,
              ch.strategy_version_id,
              ch.previous_champion_version_id,
              ch.challenger_id,
              ch.reason_code as champion_reason_code,
              ch.reason_details as champion_reason_details,
              ch.provenance as champion_provenance,
              sv.lineage,
              sv.version as strategy_version,
              prev.version as previous_champion_version,
              act.activation_id,
              act.execution_authority_status,
              act.activation_evidence_fingerprint,
              act.agent_id,
              a.strategy_version_id as agent_strategy_version_id,
              a.execution_role as agent_execution_role,
              a.execution_mode as agent_execution_mode,
              a.status as agent_status,
              a.execution_halted,
              a.execution_halt_reason,
              target_activation.id as target_activation_id,
              target_seed.id as target_seed_champion_history_id
            from public.champion_history ch
            join public.strategy_versions sv
              on sv.id = ch.strategy_version_id
            left join public.strategy_versions prev
              on prev.id = ch.previous_champion_version_id
            left join public.current_paper_strategy_activations act
              on act.champion_history_id = ch.id
            left join public.agents a
              on a.id = act.agent_id
            left join lateral (
              select psa.id
              from public.paper_strategy_activations psa
              where psa.strategy_version_id =
                    ch.previous_champion_version_id
              order by psa.created_at desc, psa.id desc
              limit 1
            ) target_activation on true
            left join lateral (
              select seed.id
              from public.champion_history seed
              where seed.strategy_version_id =
                    ch.previous_champion_version_id
                and seed.action = 'seeded'
              order by seed.created_at desc, seed.id desc
              limit 1
            ) target_seed on true
            order by ch.created_at desc, ch.id desc
            limit 1
            """
        )
        row = await cur.fetchone()
        return dict(row) if row is not None else None

    async def evaluate_current(
        self,
        *,
        apply: bool = False,
        trigger_evidence: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("paper-promotion-gate-v2",),
                    )
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("automatic-champion-rollback-v1",),
                    )
                    snapshot = await self._snapshot(cur)
                    result = evaluate_automatic_rollback(snapshot)
                    result["apply_requested"] = bool(apply)
                    result["applied"] = False

                    if (
                        not apply
                        or result["rollback_required"] is not True
                    ):
                        return result

                    assert snapshot is not None
                    reason_details = {
                        "rollback_policy_version": (
                            AUTOMATIC_ROLLBACK_POLICY_VERSION
                        ),
                        "source_champion_history_id": snapshot[
                            "champion_history_id"
                        ],
                        "source_activation_id": snapshot["activation_id"],
                        "source_agent_id": str(snapshot["agent_id"]),
                        "trigger_agent_id": str(snapshot["agent_id"]),
                        "execution_halt_reason": str(
                            snapshot["execution_halt_reason"]
                        ).strip().upper(),
                        "failed_champion_strategy_version_id": str(
                            snapshot["strategy_version_id"]
                        ),
                        "rollback_target_strategy_version_id": str(
                            snapshot["previous_champion_version_id"]
                        ),
                        "rollback_evidence_fingerprint": result[
                            "rollback_evidence_fingerprint"
                        ],
                        "target_activation_id": snapshot.get(
                            "target_activation_id"
                        ),
                        "target_seed_champion_history_id": snapshot.get(
                            "target_seed_champion_history_id"
                        ),
                    }
                    if isinstance(trigger_evidence, dict):
                        trigger_fingerprint = str(
                            trigger_evidence.get(
                                "evidence_fingerprint"
                            )
                            or ""
                        ).strip()
                        halt_reason = str(
                            snapshot["execution_halt_reason"]
                        ).strip().upper()
                        if (
                            trigger_fingerprint
                            and not halt_reason.endswith(
                                trigger_fingerprint.upper()
                            )
                        ):
                            raise AutomaticChampionRollbackError(
                                "Champion Health halt evidence fingerprint "
                                "does not match execution_halt_reason"
                            )
                        reason_details[
                            "trigger_evidence"
                        ] = trigger_evidence
                        reason_details[
                            "trigger_evidence_fingerprint"
                        ] = (
                            trigger_fingerprint or None
                        )
                    provenance = {
                        **reason_details,
                        "automatic_rollback": True,
                        "automatic_activation": False,
                        "execution_authority": False,
                        "paper_agent_mutation": False,
                        "risk_guard_mutation": False,
                        "promotion_authority": False,
                        "live_authority": False,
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
                        values (%s, %s, %s, 'rollback', %s, %s, %s)
                        returning *
                        """,
                        (
                            snapshot["previous_champion_version_id"],
                            snapshot["strategy_version_id"],
                            snapshot.get("challenger_id"),
                            "automatic_execution_halted",
                            Jsonb(reason_details),
                            Jsonb(provenance),
                        ),
                    )
                    rollback = dict(await cur.fetchone())
                    return {
                        **result,
                        "applied": True,
                        "rollback_champion_history_id": rollback["id"],
                        "rollback_action": rollback["action"],
                        "rollback_reason_code": rollback["reason_code"],
                    }
        except AutomaticChampionRollbackError:
            raise
        except Exception as exc:
            raise AutomaticChampionRollbackError(
                f"Automatic Champion rollback failed: {exc}"
            ) from exc
