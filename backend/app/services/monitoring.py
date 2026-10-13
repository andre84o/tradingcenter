from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.services.clock import utc_now
from app.services.portfolio_heat import build_portfolio_heat
from app.ai.budget import AIBudgetBlockedError, AIBudgetGuard
from app.config import Settings
from app.services.colony_repository import ColonyRepositoryError
from app.services.component_reachability_audit import (
    build_component_reachability_audit,
)
from app.services.intelligence_repository import IntelligenceRepositoryError
from app.services.quant_reliability import PostgresQuantReliabilityReader
from app.services.learning_repository import (
    LearningRepositoryError,
    PostgresLearningRepository,
)
from app.services.repository_factory import (
    create_colony_repository,
    create_intelligence_repository,
)
from app.services.seed_genome_capability import (
    build_seed_genome_capability_statuses,
)
from app.services.worker_health import get_core_worker_health


ZERO = Decimal("0")
ONE_HUNDRED = Decimal("100")


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return ZERO


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
        }
    return value


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(
                value.strip().replace("Z", "+00:00")
            )
        except ValueError:
            return None
    else:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _latest_time(
    rows: list[dict[str, Any]],
    field: str,
) -> datetime | None:
    values = [
        parsed
        for row in rows
        if (parsed := _parse_time(row.get(field))) is not None
    ]
    return max(values, default=None)


def _freshness(
    *,
    timestamp: datetime | None,
    now: datetime,
    healthy_seconds: int | None,
) -> dict[str, Any]:
    if timestamp is None:
        return {
            "status": "unknown",
            "last_at": None,
            "age_seconds": None,
        }

    age_seconds = max(
        0,
        int((now - timestamp).total_seconds()),
    )
    if healthy_seconds is None:
        status = "observed"
    elif age_seconds <= healthy_seconds:
        status = "healthy"
    elif age_seconds <= healthy_seconds * 2:
        status = "delayed"
    else:
        status = "stale"

    return {
        "status": status,
        "last_at": timestamp.isoformat(),
        "age_seconds": age_seconds,
    }


async def build_paper_monitoring_snapshot(
    *,
    settings: Settings,
    overview: dict[str, Any],
) -> dict[str, Any]:
    """Build dashboard-only PAPER observability without changing trade authority."""

    now = utc_now()
    colony = create_colony_repository(settings)
    intelligence = create_intelligence_repository(settings)

    max_daily_loss = _d(settings.colony_max_daily_loss_pct)
    max_exposure = _d(settings.colony_max_total_exposure_pct)

    risk: dict[str, Any]
    try:
        risk_date = now.date()
        current_net = await colony.get_colony_risk_net_equity(
            risk_date=risk_date,
        )
        starting_net = current_net
        if max_daily_loss > ZERO:
            # Uses the same persisted baseline as the colony risk guard.
            starting_net = await colony.get_or_create_colony_daily_baseline(
                risk_date=risk_date,
                starting_net_equity_usd=current_net,
            )

        exposure = await colony.get_colony_total_exposure_usd(
            exchange=settings.market_data_provider.lower(),
        )
        portfolio_heat: dict[str, Any] = {
            "version": "portfolio-heat-evidence-v1",
            "status": "UNAVAILABLE",
            "authority": {
                "observational_only": True,
                "risk_guard_effect": False,
            },
        }
        if (
            hasattr(colony, "get_active_agents")
            and hasattr(colony, "get_open_positions")
            and hasattr(colony, "get_latest_market_price")
        ):
            try:
                heat_positions: list[dict[str, Any]] = []
                for heat_agent in await colony.get_active_agents():
                    heat_positions.extend(
                        await colony.get_open_positions(heat_agent["id"])
                    )
                heat_symbols = sorted(
                    {
                        str(position.get("symbol") or "")
                        for position in heat_positions
                        if position.get("symbol")
                    }
                )
                heat_marks: dict[str, Decimal] = {}
                for heat_symbol in heat_symbols:
                    try:
                        heat_marks[heat_symbol] = (
                            await colony.get_latest_market_price(
                                exchange=settings.market_data_provider.lower(),
                                symbol=heat_symbol,
                            )
                        )
                    except Exception:
                        continue
                portfolio_heat = build_portfolio_heat(
                    positions=heat_positions,
                    marks_by_symbol=heat_marks,
                    net_equity_usd=current_net,
                )
            except Exception as exc:
                portfolio_heat = {
                    **portfolio_heat,
                    "reason": f"{type(exc).__name__}: {exc}",
                }

        daily_pnl = current_net - starting_net
        daily_loss = max(ZERO, -daily_pnl)
        daily_loss_pct = (
            ZERO
            if starting_net <= ZERO
            else daily_loss / starting_net
        )
        exposure_pct = (
            ZERO
            if current_net <= ZERO
            else exposure / current_net
        )
        daily_loss_limit_usd = (
            starting_net * max_daily_loss
            if max_daily_loss > ZERO
            else ZERO
        )
        exposure_limit_usd = (
            current_net * max_exposure
            if max_exposure > ZERO
            else ZERO
        )
        daily_loss_utilization_pct = (
            ZERO
            if daily_loss_limit_usd <= ZERO
            else (
                daily_loss
                / daily_loss_limit_usd
                * ONE_HUNDRED
            )
        )
        exposure_utilization_pct = (
            ZERO
            if exposure_limit_usd <= ZERO
            else (
                exposure
                / exposure_limit_usd
                * ONE_HUNDRED
            )
        )
        risk = {
            "available": True,
            "starting_net_equity_usd": starting_net,
            "current_net_equity_usd": current_net,
            "daily_pnl_usd": daily_pnl,
            "daily_loss_usd": daily_loss,
            "daily_loss_pct": daily_loss_pct * ONE_HUNDRED,
            "daily_loss_limit_pct": max_daily_loss * ONE_HUNDRED,
            "daily_loss_limit_usd": daily_loss_limit_usd,
            "daily_loss_utilization_pct": daily_loss_utilization_pct,
            "total_exposure_usd": exposure,
            "portfolio_heat_status": portfolio_heat.get("status"),
            "stop_risk_usd": portfolio_heat.get("stop_risk_usd"),
            "portfolio_heat_pct": portfolio_heat.get(
                "portfolio_heat_pct"
            ),
            "portfolio_heat": portfolio_heat,
            "exposure_pct": exposure_pct * ONE_HUNDRED,
            "exposure_limit_pct": max_exposure * ONE_HUNDRED,
            "exposure_limit_usd": exposure_limit_usd,
            "exposure_utilization_pct": exposure_utilization_pct,
        }
    except (ColonyRepositoryError, ValueError) as exc:
        risk = {
            "available": False,
            "error": str(exc)[:400],
        }

    ai_budget: dict[str, Any]
    try:
        budget_guard = AIBudgetGuard(settings)
        budget = await budget_guard.snapshot()
        provider_budgets = (
            await budget_guard.provider_snapshots()
        )
        ai_budget = {
            "available": True,
            "enabled": (
                budget.enabled
                or any(item.enabled for item in provider_budgets)
            ),
            "hourly_spend_usd": budget.hourly_spend_usd,
            "daily_spend_usd": budget.daily_spend_usd,
            "hourly_limit_usd": budget.hourly_limit_usd,
            "daily_limit_usd": budget.daily_limit_usd,
            "blocked_reason": budget.exceeded_reason(),
            "providers": [
                {
                    "provider": item.provider,
                    "enabled": item.enabled,
                    "status": item.status,
                    "hourly_spend_usd": item.hourly_spend_usd,
                    "daily_spend_usd": item.daily_spend_usd,
                    "hourly_soft_limit_usd": (
                        item.hourly_soft_limit_usd
                    ),
                    "hourly_hard_limit_usd": (
                        item.hourly_hard_limit_usd
                    ),
                    "daily_soft_limit_usd": (
                        item.daily_soft_limit_usd
                    ),
                    "daily_hard_limit_usd": (
                        item.daily_hard_limit_usd
                    ),
                    "soft_warning_reason": (
                        item.soft_warning_reason()
                    ),
                    "hard_block_reason": (
                        item.hard_exceeded_reason()
                    ),
                }
                for item in provider_budgets
            ],
        }
    except (AIBudgetBlockedError, ValueError) as exc:
        ai_budget = {
            "available": False,
            "enabled": True,
            "error": str(exc)[:400],
        }

    # Diagnostic-only counters. A telemetry outage must not hide otherwise
    # valid AI budgets or affect any trading decisions.
    ai_budget["quant_reliability"] = {"available": False}
    if (
        settings.database_backend.lower() == "postgres"
        and settings.database_url
    ):
        try:
            ai_budget["quant_reliability"] = (
                await PostgresQuantReliabilityReader(
                    settings.database_url
                ).snapshot()
            )
        except Exception as exc:
            ai_budget["quant_reliability"] = {
                "available": False,
                "error": type(exc).__name__,
            }

    latest_intelligence: dict[str, Any] | None = None
    ai_agents: list[dict[str, Any]] = []
    try:
        latest_intelligence = (
            await intelligence.get_latest_completed_run()
        )
        if latest_intelligence is not None:
            latest_by_role: dict[str, dict[str, Any]] = {}
            final_decisions = latest_intelligence.get("final_decisions") or {}
            decision_engine = (
                str(final_decisions.get("decision_engine") or "")
                if isinstance(final_decisions, dict)
                else ""
            )
            for output in latest_intelligence.get("outputs") or []:
                persisted_role = str(output.get("role") or "")
                if persisted_role not in {
                    "quant",
                    "macro",
                    "critic",
                    "chief_trader",
                }:
                    continue

                # Advisory synthesis is persisted with the legacy chief_trader
                # database role. Relabel it only for Python-chief runs so old
                # legacy chief outputs remain distinguishable.
                dashboard_role = (
                    "synthesis"
                    if (
                        persisted_role == "chief_trader"
                        and decision_engine == "python_agent_strategy_v2"
                    )
                    else persisted_role
                )
                latest_by_role[dashboard_role] = output
            ai_agents = [
                {
                    "role": role,
                    "provider": output.get("provider"),
                    "model": output.get("model"),
                    "reused_cache": bool(
                        output.get("reused_cache")
                    ),
                    "estimated_cost_usd": output.get(
                        "estimated_cost_usd"
                    ),
                    "created_at": output.get("created_at"),
                }
                for role, output in latest_by_role.items()
            ]
    except (IntelligenceRepositoryError, ValueError):
        latest_intelligence = None
        ai_agents = []

    genome_capability_statuses: list[dict[str, Any]] = []
    if latest_intelligence is not None:
        reachability_audit = build_component_reachability_audit(
            settings=settings,
            intelligence_run=latest_intelligence,
        )
        genome_capability_statuses = (
            build_seed_genome_capability_statuses(
                reachability_audit
            )
        )

    shadow_summary: list[dict[str, Any]] = []
    if (
        settings.database_backend.strip().lower() == "postgres"
        and settings.database_url
    ):
        try:
            shadow_repository = PostgresLearningRepository(
                database_url=settings.database_url
            )
            shadow_summary = (
                await shadow_repository.get_ai_shadow_summary()
            )
        except (LearningRepositoryError, ValueError):
            shadow_summary = []

    latest_quant_at = _latest_time(
        overview.get("latest_quant") or [],
        "calculated_at",
    )
    latest_decision_at = _latest_time(
        overview.get("recent_decisions") or [],
        "created_at",
    )
    intelligence_completed_at = _parse_time(
        (latest_intelligence or {}).get("completed_at")
    )
    learning_labeled_at = _latest_time(
        shadow_summary,
        "latest_labeled_at",
    )

    freshness = {
        "quant": _freshness(
            timestamp=latest_quant_at,
            now=now,
            healthy_seconds=max(
                180,
                int(settings.quant_poll_seconds) * 3,
            ),
        ),
        "intelligence": _freshness(
            timestamp=intelligence_completed_at,
            now=now,
            healthy_seconds=max(
                1800,
                int(settings.intelligence_poll_seconds) * 2,
            ),
        ),
        "colony_decisions": _freshness(
            timestamp=latest_decision_at,
            now=now,
            healthy_seconds=max(
                1800,
                int(settings.intelligence_poll_seconds) * 2,
            ),
        ),
        # Label activity is event-driven: no eligible row can legitimately
        # mean no new write, so expose recency without pretending it is
        # systemd process health.
        "learning_labels": _freshness(
            timestamp=learning_labeled_at,
            now=now,
            healthy_seconds=None,
        ),
    }

    worker_health = await get_core_worker_health()

    return _json_safe(
        {
            "generated_at": now,
            "risk": risk,
            "ai_budget": ai_budget,
            "ai_kill_switches": {
                "deepseek_quant_enabled": settings.deepseek_quant_enabled,
                "claude_macro_enabled": settings.claude_macro_enabled,
                "claude_critic_enabled": settings.claude_critic_enabled,
                "openai_synthesis_enabled": settings.openai_synthesis_enabled,
            },
            "ai_agents": ai_agents,
            "genome_capability_statuses": (
                genome_capability_statuses
            ),
            "shadow_summary": shadow_summary,
            "freshness": freshness,
            "worker_health": worker_health,
            "freshness_semantics": (
                "Database activity freshness only; worker_health is read "
                "directly from systemd."
            ),
        }
    )
