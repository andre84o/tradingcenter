from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.champion_health import evaluate_champion_health
from app.services.knowledge_bank import canonical_fingerprint


CHAMPION_HEALTH_HALT_POLICY_VERSION = "champion-health-halt-v1"
CHAMPION_HEALTH_HALT_REASON_CODE = "CHAMPION_HEALTH_DEGRADED_V1"
CHAMPION_HEALTH_HALT_MIN_SAMPLE_SIZE = 20
CHAMPION_HEALTH_HALT_MIN_RECENT_SAMPLE_SIZE = 20
CHAMPION_HEALTH_HALT_MIN_SEVERE_VOTES = 4
CHAMPION_HEALTH_HALT_MAX_POSITIVE_RATE = Decimal("0.35")
CHAMPION_HEALTH_HALT_MIN_CONSECUTIVE_LOSSES = 5


class ChampionHealthHaltError(RuntimeError):
    pass


def _d(value: Any) -> Decimal | None:
    try:
        if value is None:
            return None
        parsed = Decimal(str(value))
    except Exception:
        return None
    return parsed if parsed.is_finite() else None


def evaluate_champion_health_halt(
    *,
    health: dict[str, Any] | None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "policy_version": CHAMPION_HEALTH_HALT_POLICY_VERSION,
        "decision": "NO_ACTION",
        "reason_code": "health_unavailable",
        "halt_required": False,
        "evidence_fingerprint": None,
        "execution_halt_reason": None,
        "authority": {
            "execution_halt": True,
            "automatic_rollback": False,
            "automatic_activation": False,
            "risk_guard_mutation": False,
            "promotion_authority": False,
            "live_execution": False,
        },
    }
    if not isinstance(health, dict):
        return result

    status = str(health.get("status") or "UNKNOWN").upper()
    sample_size = int(health.get("sample_size") or 0)
    recent_sample_size = int(health.get("recent_sample_size") or 0)
    metrics = (
        dict(health.get("metrics") or {})
        if isinstance(health.get("metrics"), dict)
        else {}
    )

    result.update(
        {
            "health_version": health.get("version"),
            "health_status": status,
            "strategy_version_id": health.get("strategy_version_id"),
            "sample_size": sample_size,
            "recent_sample_size": recent_sample_size,
        }
    )

    if status != "DEGRADED":
        result["reason_code"] = "health_not_degraded"
        return result
    if sample_size < CHAMPION_HEALTH_HALT_MIN_SAMPLE_SIZE:
        result["reason_code"] = "forward_sample_too_small"
        return result
    if recent_sample_size < CHAMPION_HEALTH_HALT_MIN_RECENT_SAMPLE_SIZE:
        result["reason_code"] = "recent_window_too_small"
        return result

    recent_mean = _d(metrics.get("recent_mean_net_return_pct"))
    excess_mean = _d(metrics.get("recent_mean_excess_return_pct"))
    economic_total = _d(
        metrics.get("recent_economic_pnl_after_ai_cost_usd")
    )
    positive_rate = _d(metrics.get("recent_positive_return_rate"))
    max_losses = metrics.get("max_consecutive_losses")

    required_values = (
        recent_mean,
        excess_mean,
        economic_total,
        positive_rate,
        max_losses,
    )
    if any(value is None for value in required_values):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "required_health_metric_missing"
        return result

    try:
        consecutive_losses = int(max_losses)
    except (TypeError, ValueError):
        result["decision"] = "BLOCKED"
        result["reason_code"] = "invalid_consecutive_loss_metric"
        return result

    checks = {
        "recent_mean_net_return_negative": recent_mean < 0,
        "recent_economic_pnl_negative": economic_total < 0,
        "recent_mean_excess_return_negative": excess_mean < 0,
        "recent_positive_return_rate_low": (
            positive_rate <= CHAMPION_HEALTH_HALT_MAX_POSITIVE_RATE
        ),
        "consecutive_loss_run_severe": (
            consecutive_losses
            >= CHAMPION_HEALTH_HALT_MIN_CONSECUTIVE_LOSSES
        ),
    }
    severe_votes = sum(int(value) for value in checks.values())
    result["checks"] = checks
    result["severe_votes"] = severe_votes
    result["required_severe_votes"] = (
        CHAMPION_HEALTH_HALT_MIN_SEVERE_VOTES
    )

    # A performance halt must prove both poor returns and negative
    # economics. The remaining independent evidence prevents a couple of
    # unlucky trades from becoming an automatic authority transition.
    if not checks["recent_mean_net_return_negative"]:
        result["reason_code"] = "recent_return_not_negative"
        return result
    if not checks["recent_economic_pnl_negative"]:
        result["reason_code"] = "recent_economics_not_negative"
        return result
    if severe_votes < CHAMPION_HEALTH_HALT_MIN_SEVERE_VOTES:
        result["reason_code"] = "degradation_not_severe_enough"
        return result

    evidence = {
        "policy_version": CHAMPION_HEALTH_HALT_POLICY_VERSION,
        "health_version": health.get("version"),
        "strategy_version_id": health.get("strategy_version_id"),
        "status": status,
        "sample_size": sample_size,
        "recent_sample_size": recent_sample_size,
        "metrics": metrics,
        "reasons": list(health.get("reasons") or []),
        "checks": checks,
        "severe_votes": severe_votes,
    }
    fingerprint = canonical_fingerprint(evidence)
    result.update(
        {
            "decision": "HALT_REQUIRED",
            "reason_code": "sustained_champion_health_degradation",
            "halt_required": True,
            "evidence": evidence,
            "evidence_fingerprint": fingerprint,
            "execution_halt_reason": (
                f"{CHAMPION_HEALTH_HALT_REASON_CODE}:{fingerprint}"
            ),
        }
    )
    return result


class PostgresChampionHealthHaltRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for Champion Health halt"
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

    async def _snapshot(
        self,
        cur: Any,
        *,
        outcome_limit: int,
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        await cur.execute(
            """
            select
              ch.id as champion_history_id,
              ch.action,
              ch.strategy_version_id,
              ch.created_at as champion_since,
              act.activation_id,
              act.execution_authority_status,
              act.latest_event_at as activation_active_since,
              act.agent_id,
              a.execution_role,
              a.execution_mode,
              a.status as agent_status,
              a.strategy_version_id as agent_strategy_version_id,
              a.execution_halted,
              a.execution_halt_reason
            from public.champion_history ch
            left join public.current_paper_strategy_activations act
              on act.champion_history_id = ch.id
            left join public.agents a
              on a.id = act.agent_id
            order by ch.created_at desc, ch.id desc
            limit 1
            """
        )
        champion = await cur.fetchone()
        if champion is None:
            return None, []

        row = dict(champion)
        agent_id = row.get("agent_id")
        strategy_version_id = row.get("strategy_version_id")
        active_since = row.get("activation_active_since")
        if (
            agent_id is None
            or strategy_version_id is None
            or active_since is None
        ):
            return row, []

        await cur.execute(
            """
            select
              id,
              closed_at,
              outcome,
              net_return_pct,
              excess_return_pct,
              economic_pnl_after_entry_ai_cost_usd,
              mfe_pct,
              mae_pct
            from public.trade_learning_outcomes
            where agent_id = %s
              and entry_strategy_version_id = %s
              and closed_at >= %s
              and coalesce(lifecycle_evidence_reliable, true) = true
            order by closed_at desc, id desc
            limit %s
            """,
            (
                agent_id,
                strategy_version_id,
                active_since,
                outcome_limit,
            ),
        )
        outcomes = [dict(item) for item in await cur.fetchall()]
        outcomes.reverse()
        return row, outcomes

    async def evaluate_current(
        self,
        *,
        apply: bool = False,
        outcome_limit: int = 80,
    ) -> dict[str, Any]:
        if not 20 <= outcome_limit <= 500:
            raise ValueError("outcome_limit must be between 20 and 500")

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

                    champion, outcomes = await self._snapshot(
                        cur,
                        outcome_limit=outcome_limit,
                    )
                    if champion is None:
                        return {
                            "policy_version": (
                                CHAMPION_HEALTH_HALT_POLICY_VERSION
                            ),
                            "decision": "NO_ACTION",
                            "reason_code": "no_current_champion",
                            "halt_required": False,
                            "apply_requested": bool(apply),
                            "applied": False,
                        }

                    health = evaluate_champion_health(
                        strategy_version_id=str(
                            champion.get("strategy_version_id") or ""
                        )
                        or None,
                        outcomes=outcomes,
                    )
                    result = evaluate_champion_health_halt(
                        health=health,
                    )
                    result.update(
                        {
                            "champion_history_id": champion.get(
                                "champion_history_id"
                            ),
                            "champion_action": champion.get("action"),
                            "activation_id": champion.get("activation_id"),
                            "activation_status": champion.get(
                                "execution_authority_status"
                            ),
                            "agent_id": (
                                str(champion.get("agent_id"))
                                if champion.get("agent_id") is not None
                                else None
                            ),
                            "agent_execution_role": champion.get(
                                "execution_role"
                            ),
                            "agent_execution_mode": champion.get(
                                "execution_mode"
                            ),
                            "agent_status": champion.get("agent_status"),
                            "execution_halted": bool(
                                champion.get("execution_halted")
                            ),
                            "existing_execution_halt_reason": (
                                champion.get("execution_halt_reason")
                            ),
                            "health": health,
                            "apply_requested": bool(apply),
                            "applied": False,
                        }
                    )

                    if str(champion.get("action") or "").lower() != "promoted":
                        result["decision"] = "NO_ACTION"
                        result["halt_required"] = False
                        result["reason_code"] = "current_champion_not_promoted"
                        return result
                    if (
                        str(
                            champion.get("execution_authority_status") or ""
                        ).upper()
                        != "ACTIVE"
                    ):
                        result["decision"] = "NO_ACTION"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "current_champion_activation_not_active"
                        )
                        return result
                    if champion.get("agent_id") is None:
                        result["decision"] = "BLOCKED"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "active_activation_missing_agent"
                        )
                        return result
                    if str(champion.get("execution_role") or "") != "champion":
                        result["decision"] = "BLOCKED"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "activation_agent_role_mismatch"
                        )
                        return result
                    if str(champion.get("execution_mode") or "") != "paper":
                        result["decision"] = "BLOCKED"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "activation_agent_mode_mismatch"
                        )
                        return result
                    if str(
                        champion.get("agent_strategy_version_id") or ""
                    ) != str(champion.get("strategy_version_id") or ""):
                        result["decision"] = "BLOCKED"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "activation_strategy_version_mismatch"
                        )
                        return result

                    if bool(champion.get("execution_halted")):
                        result["decision"] = "NO_ACTION"
                        result["halt_required"] = False
                        result["reason_code"] = "agent_already_halted"
                        return result

                    if (
                        not apply
                        or result.get("halt_required") is not True
                    ):
                        return result

                    halt_reason = str(
                        result["execution_halt_reason"]
                    )
                    await cur.execute(
                        """
                        update public.agents
                        set execution_halted = true,
                            execution_halt_reason = %s,
                            updated_at = now()
                        where id = %s
                          and execution_role = 'champion'
                          and execution_mode = 'paper'
                          and status = 'active'
                          and strategy_version_id = %s
                          and coalesce(execution_halted, false) = false
                        returning id
                        """,
                        (
                            halt_reason,
                            champion["agent_id"],
                            champion["strategy_version_id"],
                        ),
                    )
                    updated = await cur.fetchone()
                    if updated is None:
                        result["decision"] = "BLOCKED"
                        result["halt_required"] = False
                        result["reason_code"] = (
                            "execution_halt_concurrent_state_change"
                        )
                        return result

                    result["applied"] = True
                    result["execution_halted"] = True
                    return result
        except ChampionHealthHaltError:
            raise
        except Exception as exc:
            raise ChampionHealthHaltError(
                f"Champion Health halt evaluation failed: {exc}"
            ) from exc


__all__ = [
    "CHAMPION_HEALTH_HALT_POLICY_VERSION",
    "CHAMPION_HEALTH_HALT_REASON_CODE",
    "CHAMPION_HEALTH_HALT_MIN_SAMPLE_SIZE",
    "CHAMPION_HEALTH_HALT_MIN_RECENT_SAMPLE_SIZE",
    "CHAMPION_HEALTH_HALT_MIN_SEVERE_VOTES",
    "ChampionHealthHaltError",
    "PostgresChampionHealthHaltRepository",
    "evaluate_champion_health_halt",
]
