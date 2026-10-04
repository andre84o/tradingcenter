from __future__ import annotations

from contextlib import asynccontextmanager
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


PROMOTION_POLICY_VERSION = "paper-promotion-gate-v1"
MIN_OBSERVATIONS = 192
MIN_ACTIONABLE_SIGNALS = 24
MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT = Decimal("50")


class PromotionGateError(RuntimeError):
    pass


def _decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _fingerprint(value: Any) -> str:
    payload = json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def promotion_policy_snapshot() -> dict[str, Any]:
    return {
        "policy_version": PROMOTION_POLICY_VERSION,
        "min_observations": MIN_OBSERVATIONS,
        "min_actionable_signals_per_side": MIN_ACTIONABLE_SIGNALS,
        "min_challenger_positive_action_rate_pct": str(
            MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT
        ),
        "require_positive_challenger_mean_action_quality": True,
        "require_positive_mean_action_quality_delta": True,
        "require_positive_positive_action_rate_delta": True,
        "stale_champion_baseline_rejected": True,
        "execution_authority": False,
        "paper_agent_mutation": False,
        "risk_guard_mutation": False,
        "live_authority": False,
    }


def evaluate_promotion_policy(
    *,
    champion_metrics: dict[str, Any],
    challenger_metrics: dict[str, Any],
    comparison_metrics: dict[str, Any],
) -> dict[str, Any]:
    observation_count = int(
        comparison_metrics.get("observation_count")
        or challenger_metrics.get("observation_count")
        or 0
    )
    champion_actionable = int(
        champion_metrics.get("actionable_signals") or 0
    )
    challenger_actionable = int(
        challenger_metrics.get("actionable_signals") or 0
    )
    challenger_quality = _decimal(
        challenger_metrics.get("mean_action_quality_pct")
    )
    challenger_positive_rate = _decimal(
        challenger_metrics.get("positive_action_rate_pct")
    )
    quality_delta = _decimal(
        comparison_metrics.get("mean_action_quality_delta_pct")
    )
    positive_rate_delta = _decimal(
        comparison_metrics.get("positive_action_rate_delta_pct")
    )

    checks = {
        "observation_count": observation_count,
        "champion_actionable_signals": champion_actionable,
        "challenger_actionable_signals": challenger_actionable,
        "challenger_mean_action_quality_pct": (
            str(challenger_quality)
            if challenger_quality is not None
            else None
        ),
        "challenger_positive_action_rate_pct": (
            str(challenger_positive_rate)
            if challenger_positive_rate is not None
            else None
        ),
        "mean_action_quality_delta_pct": (
            str(quality_delta)
            if quality_delta is not None
            else None
        ),
        "positive_action_rate_delta_pct": (
            str(positive_rate_delta)
            if positive_rate_delta is not None
            else None
        ),
    }

    if observation_count < MIN_OBSERVATIONS:
        return {
            "decision": "REJECTED",
            "reason_code": "insufficient_observations",
            "checks": checks,
        }
    if (
        champion_actionable < MIN_ACTIONABLE_SIGNALS
        or challenger_actionable < MIN_ACTIONABLE_SIGNALS
    ):
        return {
            "decision": "REJECTED",
            "reason_code": "insufficient_actionable_signals",
            "checks": checks,
        }
    if (
        challenger_quality is None
        or challenger_positive_rate is None
        or quality_delta is None
        or positive_rate_delta is None
    ):
        return {
            "decision": "REJECTED",
            "reason_code": "incomplete_shadow_metrics",
            "checks": checks,
        }
    if challenger_quality <= Decimal("0"):
        return {
            "decision": "REJECTED",
            "reason_code": "non_positive_challenger_quality",
            "checks": checks,
        }
    if (
        challenger_positive_rate
        < MIN_CHALLENGER_POSITIVE_ACTION_RATE_PCT
    ):
        return {
            "decision": "REJECTED",
            "reason_code": "challenger_positive_rate_below_floor",
            "checks": checks,
        }
    if quality_delta <= Decimal("0"):
        return {
            "decision": "REJECTED",
            "reason_code": "mean_action_quality_not_superior",
            "checks": checks,
        }
    if positive_rate_delta <= Decimal("0"):
        return {
            "decision": "REJECTED",
            "reason_code": "positive_action_rate_not_superior",
            "checks": checks,
        }
    return {
        "decision": "PROMOTED",
        "reason_code": "promotion_gate_passed",
        "checks": checks,
    }


class PostgresPromotionGateRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for Promotion Gate")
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
        challenger_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("paper-promotion-gate-v1",),
                    )
                    candidate_filter = (
                        "and psr.challenger_id = %s"
                        if challenger_id is not None
                        else ""
                    )
                    params: tuple[Any, ...] = (
                        (challenger_id,)
                        if challenger_id is not None
                        else ()
                    )
                    await cur.execute(
                        f"""
                        select
                          psr.id as paper_shadow_run_id,
                          psr.challenger_id,
                          psr.champion_strategy_version_id,
                          psr.challenger_strategy_version_id,
                          psr.config_snapshot as shadow_config_snapshot,
                          psr.provenance as shadow_run_provenance,
                          pr.id as shadow_result_id,
                          pr.evaluator_version,
                          pr.champion_metrics,
                          pr.challenger_metrics,
                          pr.comparison_metrics,
                          pr.provenance as shadow_result_provenance
                        from public.paper_shadow_runs psr
                        join lateral (
                          select ce.event_type
                          from public.challenger_events ce
                          where ce.challenger_id = psr.challenger_id
                          order by ce.created_at desc, ce.id desc
                          limit 1
                        ) latest_challenger on true
                        join lateral (
                          select r.*
                          from public.paper_shadow_results r
                          where r.paper_shadow_run_id = psr.id
                          order by r.created_at desc, r.id desc
                          limit 1
                        ) pr on true
                        where latest_challenger.event_type = 'shadow_completed'
                          and not exists (
                            select 1
                            from public.promotion_gate_decisions pgd
                            where pgd.challenger_id = psr.challenger_id
                          )
                          {candidate_filter}
                        order by psr.created_at asc, psr.id asc
                        limit 1
                        """,
                        params,
                    )
                    candidate = await cur.fetchone()
                    if candidate is None:
                        return None
                    candidate = dict(candidate)

                    await cur.execute(
                        """
                        select *
                        from public.champion_history
                        order by created_at desc, id desc
                        limit 1
                        """
                    )
                    current_champion = await cur.fetchone()
                    if current_champion is None:
                        raise PromotionGateError(
                            "Promotion Gate requires an incumbent Champion"
                        )
                    current_champion = dict(current_champion)

                    policy_snapshot = promotion_policy_snapshot()
                    metrics_snapshot = {
                        "shadow_result_id": candidate["shadow_result_id"],
                        "evaluator_version": candidate["evaluator_version"],
                        "champion_metrics": (
                            candidate.get("champion_metrics") or {}
                        ),
                        "challenger_metrics": (
                            candidate.get("challenger_metrics") or {}
                        ),
                        "comparison_metrics": (
                            candidate.get("comparison_metrics") or {}
                        ),
                    }

                    if (
                        current_champion["strategy_version_id"]
                        != candidate["champion_strategy_version_id"]
                    ):
                        policy_result = {
                            "decision": "REJECTED",
                            "reason_code": "stale_champion_baseline",
                            "checks": {
                                "shadow_champion_strategy_version_id": str(
                                    candidate[
                                        "champion_strategy_version_id"
                                    ]
                                ),
                                "current_champion_strategy_version_id": str(
                                    current_champion[
                                        "strategy_version_id"
                                    ]
                                ),
                            },
                        }
                    else:
                        policy_result = evaluate_promotion_policy(
                            champion_metrics=metrics_snapshot[
                                "champion_metrics"
                            ],
                            challenger_metrics=metrics_snapshot[
                                "challenger_metrics"
                            ],
                            comparison_metrics=metrics_snapshot[
                                "comparison_metrics"
                            ],
                        )

                    policy_fingerprint = _fingerprint(policy_snapshot)
                    evidence_snapshot = {
                        "paper_shadow_run_id": str(
                            candidate["paper_shadow_run_id"]
                        ),
                        "shadow_result_id": candidate["shadow_result_id"],
                        "champion_strategy_version_id": str(
                            candidate["champion_strategy_version_id"]
                        ),
                        "challenger_strategy_version_id": str(
                            candidate["challenger_strategy_version_id"]
                        ),
                        "metrics": metrics_snapshot,
                    }
                    evidence_fingerprint = _fingerprint(evidence_snapshot)
                    provenance = {
                        "policy_result": policy_result,
                        "shadow_config_snapshot": (
                            candidate.get("shadow_config_snapshot") or {}
                        ),
                        "shadow_run_provenance": (
                            candidate.get("shadow_run_provenance") or {}
                        ),
                        "shadow_result_provenance": (
                            candidate.get("shadow_result_provenance") or {}
                        ),
                        "current_champion_history_id": (
                            current_champion["id"]
                        ),
                        "execution_authority": False,
                        "paper_agent_mutation": False,
                        "risk_guard_mutation": False,
                        "live_authority": False,
                        "automatic_rollback": False,
                    }

                    await cur.execute(
                        """
                        insert into public.promotion_gate_decisions (
                          paper_shadow_run_id,
                          shadow_result_id,
                          challenger_id,
                          champion_strategy_version_id,
                          challenger_strategy_version_id,
                          policy_version,
                          policy_fingerprint,
                          evidence_fingerprint,
                          decision,
                          reason_code,
                          execution_authority,
                          policy_snapshot,
                          metrics_snapshot,
                          provenance
                        )
                        values (
                          %s, %s, %s, %s, %s, %s, %s, %s,
                          %s, %s, false, %s, %s, %s
                        )
                        on conflict (challenger_id) do nothing
                        returning *
                        """,
                        (
                            candidate["paper_shadow_run_id"],
                            candidate["shadow_result_id"],
                            candidate["challenger_id"],
                            candidate["champion_strategy_version_id"],
                            candidate["challenger_strategy_version_id"],
                            PROMOTION_POLICY_VERSION,
                            policy_fingerprint,
                            evidence_fingerprint,
                            policy_result["decision"],
                            policy_result["reason_code"],
                            Jsonb(policy_snapshot),
                            Jsonb(metrics_snapshot),
                            Jsonb(provenance),
                        ),
                    )
                    decision_row = await cur.fetchone()
                    if decision_row is None:
                        await cur.execute(
                            """
                            select *
                            from public.promotion_gate_decisions
                            where challenger_id = %s
                            """,
                            (candidate["challenger_id"],),
                        )
                        existing = await cur.fetchone()
                        return dict(existing) if existing is not None else None

                    decision_row = dict(decision_row)
                    source_ref = {
                        "promotion_gate_decision_id": decision_row["id"],
                        "paper_shadow_run_id": str(
                            candidate["paper_shadow_run_id"]
                        ),
                        "shadow_result_id": candidate["shadow_result_id"],
                        "policy_version": PROMOTION_POLICY_VERSION,
                        "policy_fingerprint": policy_fingerprint,
                        "evidence_fingerprint": evidence_fingerprint,
                    }

                    if policy_result["decision"] == "PROMOTED":
                        await cur.execute(
                            """
                            insert into public.challenger_events (
                              challenger_id,
                              event_type,
                              source,
                              source_ref,
                              reason_details
                            )
                            values (%s, 'promoted', 'policy', %s, %s)
                            """,
                            (
                                candidate["challenger_id"],
                                Jsonb(source_ref),
                                Jsonb(
                                    {
                                        "reason_code": policy_result[
                                            "reason_code"
                                        ],
                                        "checks": policy_result["checks"],
                                        "execution_authority": False,
                                    }
                                ),
                            ),
                        )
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
                              %s, %s, %s, 'promoted', %s, %s, %s
                            )
                            """,
                            (
                                candidate[
                                    "challenger_strategy_version_id"
                                ],
                                current_champion[
                                    "strategy_version_id"
                                ],
                                candidate["challenger_id"],
                                policy_result["reason_code"],
                                Jsonb(
                                    {
                                        "promotion_gate_decision_id": (
                                            decision_row["id"]
                                        ),
                                        "paper_shadow_run_id": str(
                                            candidate[
                                                "paper_shadow_run_id"
                                            ]
                                        ),
                                        "shadow_result_id": candidate[
                                            "shadow_result_id"
                                        ],
                                        "checks": policy_result["checks"],
                                        "rollback_candidate_strategy_version_id": str(
                                            current_champion[
                                                "strategy_version_id"
                                            ]
                                        ),
                                    }
                                ),
                                Jsonb(
                                    {
                                        "policy_version": (
                                            PROMOTION_POLICY_VERSION
                                        ),
                                        "policy_fingerprint": (
                                            policy_fingerprint
                                        ),
                                        "evidence_fingerprint": (
                                            evidence_fingerprint
                                        ),
                                        "execution_authority": False,
                                        "paper_agent_mutation": False,
                                        "risk_guard_mutation": False,
                                        "live_authority": False,
                                        "automatic_rollback": False,
                                    }
                                ),
                            ),
                        )
                    else:
                        challenger_reason_code = (
                            "shadow_underperformance"
                            if policy_result["reason_code"]
                            not in {
                                "stale_champion_baseline",
                                "incomplete_shadow_metrics",
                            }
                            else "other"
                        )
                        await cur.execute(
                            """
                            insert into public.challenger_events (
                              challenger_id,
                              event_type,
                              reason_code,
                              reason_details,
                              source,
                              source_ref
                            )
                            values (
                              %s, 'rejected', %s, %s, 'policy', %s
                            )
                            """,
                            (
                                candidate["challenger_id"],
                                challenger_reason_code,
                                Jsonb(
                                    {
                                        "promotion_gate_reason_code": (
                                            policy_result["reason_code"]
                                        ),
                                        "checks": policy_result["checks"],
                                        "execution_authority": False,
                                    }
                                ),
                                Jsonb(source_ref),
                            ),
                        )

                    return decision_row
        except PromotionGateError:
            raise
        except Exception as exc:
            raise PromotionGateError(
                f"Promotion Gate evaluation failed: {exc}"
            ) from exc
