import asyncio
import time
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.services.backtest_fees import paper_spot_fee_bps
from app.services.clock import utc_now
from app.services.strategy_probation import (
    PROBATION_DAYS,
    PROBATION_POLICY_VERSION,
    evaluate_probation,
)
from app.services.risk_classes import (
    RISK_CLASS_POLICY_VERSION,
    derived_colony_caps,
    effective_colony_cap,
    evaluate_risk_class,
)
from app.services.portfolio_heat import build_portfolio_heat
from app.config import get_settings
from app.domain.models import ExecutionMode, TradeAction
from app.services.agent_strategy import (
    AgentSignal,
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)
from app.services.repository_factory import (
    create_colony_repository,
    create_intelligence_repository,
    create_market_data_repository,
    create_quant_repository,
)
from app.services.lifecycle import lifecycle_state, mutate_genome
from app.services.lifecycle_v2 import (
    LIFECYCLE_POLICY_V1,
    evaluate_lifecycle_v1,
    reproduction_eligible_v1,
)
from app.services.execution import create_execution_venue
from app.services.execution_context import (
    ExecutionContext,
    VenueIntegrityError,
    assert_spot_venue_preflight,
    build_spot_execution_context,
)
from app.services.experience_recall import (
    DEFAULT_CANDIDATE_LIMIT,
    build_runtime_experience_recall,
    unavailable_runtime_experience_recall,
)
from app.services.correlated_exposure import (
    build_correlated_exposure_context,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.learning_analysis_repository import (
    LearningAnalysisRepositoryError,
    PostgresLearningAnalysisRepository,
)
from app.services.paper_activation import paper_action_authorized
from app.services.autonomous_replacement import run_autonomous_replacements
from app.services.operator_strategy import (
    PostgresOperatorStrategyRepository,
    attach_operator_assignments,
    operator_paper_authorized,
)
from app.services.paper_capital import account_free_cash_usd, underlying_asset
from app.services.paper_experiment_repository import (
    PaperExperimentRepositoryError,
    PostgresPaperExperimentRepository,
)
from app.services.paper_experiments import (
    PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION,
    build_runtime_sizing_overlay,
)
from app.services.market_regime import classify_point_in_time_regime
from app.services.paper_feature_history import (
    build_paper_feature_history,
)
from app.services.paper_protective_execution import (
    execute_paper_protective_exit,
)
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
)
from app.services.knowledge_strategy_recommendations import (
    PostgresKnowledgeRecommendationReader,
    recommendations_snapshot,
)
from app.services.market_data.adapter import create_market_data_adapter
from app.services.research_history_runtime import (
    research_history_requirement,
    research_history_snapshots,
)
from app.services.paper_research_exits import (
    paper_atr_trail,
    paper_entry_risk_plan,
)
from app.services.risk import RiskContext, evaluate_risk
from app.services.autonomous_trader import (
    AUTHORITY as AUTONOMOUS_TRADER_AUTHORITY,
    INDEPENDENCE as AUTONOMOUS_TRADER_INDEPENDENCE,
    bootstrap_genome_from_seed,
    resolve_autonomous_trader_identity,
    risk_adaptation,
)
from app.services.autonomous_trader_repository import (
    AutonomousTraderRepositoryError,
    PostgresAutonomousTraderRepository,
)
from app.services.autonomous_trader_risk_policy import (
    AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
)
from app.services.research_feature_engine import (
    genome_uses_history_engine,
)


RUNTIME_DECISION_CONTEXT_VERSION = "runtime-decision-context-v1"


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _runtime_decision_context(
    *,
    intelligence_run_id: str | None,
    quant_context: dict[str, Any],
) -> dict[str, Any]:
    snapshot_refs: list[dict[str, Any]] = []
    for symbol in sorted(quant_context):
        intervals = quant_context.get(symbol) or {}
        if not isinstance(intervals, dict):
            continue
        for interval in sorted(intervals, key=lambda value: int(value)):
            snapshot = intervals.get(interval) or {}
            if not isinstance(snapshot, dict):
                continue
            calculated_at = snapshot.get("calculated_at")
            source_candle_open_time = snapshot.get(
                "source_candle_open_time"
            )
            snapshot_refs.append(
                {
                    "symbol": symbol,
                    "interval_minutes": int(interval),
                    "snapshot_id": snapshot.get("id"),
                    "calculated_at": (
                        calculated_at.isoformat()
                        if hasattr(calculated_at, "isoformat")
                        else str(calculated_at or "")
                    ),
                    "source_candle_open_time": (
                        source_candle_open_time.isoformat()
                        if hasattr(source_candle_open_time, "isoformat")
                        else str(source_candle_open_time or "")
                    ),
                }
            )

    quant_context_fingerprint = canonical_fingerprint(snapshot_refs)
    decision_context_fingerprint = canonical_fingerprint(
        {
            "version": RUNTIME_DECISION_CONTEXT_VERSION,
            "intelligence_run_id": intelligence_run_id,
            "quant_context_fingerprint": quant_context_fingerprint,
        }
    )
    return {
        "version": RUNTIME_DECISION_CONTEXT_VERSION,
        "source_intelligence_run_id": intelligence_run_id,
        "quant_context_fingerprint": quant_context_fingerprint,
        "decision_context_fingerprint": decision_context_fingerprint,
        "quant_snapshot_ids": [
            row["snapshot_id"]
            for row in snapshot_refs
            if row["snapshot_id"] is not None
        ],
        "snapshots": snapshot_refs,
    }


async def _operator_assignments(settings: Any) -> dict[str, Any]:
    """Active operator strategy assignments (agent id -> strategy version
    id). Off, not PostgreSQL or unreadable (migration 114 missing) = none:
    such an agent then holds like any research genome without authority."""
    if not getattr(settings, "paper_operator_strategy_execution_enabled", False):
        return {}
    if str(settings.database_backend).strip().lower() != "postgres" or not settings.database_url:
        return {}
    try:
        return await PostgresOperatorStrategyRepository(
            database_url=settings.database_url
        ).active_assignments()
    except Exception as exc:  # noqa: BLE001 - fail closed, never stop the colony
        print(f"[colony] operator assignments unavailable error={type(exc).__name__}: {exc}", flush=True)
        return {}


def _lifecycle_processing_allowed(agent: dict[str, Any]) -> bool:
    execution_role = str(
        agent.get("execution_role") or "evolution"
    )
    if execution_role != "champion":
        return True
    activation_status = str(
        agent.get("paper_activation_status") or ""
    ).upper()
    return activation_status == "ACTIVE"


def _apply_champion_activation_gate(
    *,
    agent: dict[str, Any],
    signal: AgentSignal,
) -> AgentSignal:
    if str(agent.get("execution_role") or "evolution") != "champion":
        return signal

    activation_status = str(
        agent.get("paper_activation_status") or ""
    ).upper()
    allowed, authority_reason = paper_action_authorized(
        status=activation_status,
        action=signal.action,
    )
    if (
        signal.action == TradeAction.BUY
        and agent.get("paper_activation_is_current_champion") is not True
    ):
        allowed = False
        authority_reason = "stale_champion_activation"

    snapshot = {
        **signal.snapshot,
        "paper_activation": {
            "activation_id": agent.get("paper_activation_id"),
            "status": activation_status or None,
            "reason": agent.get("paper_activation_reason"),
            "evidence_fingerprint": agent.get(
                "paper_activation_evidence_fingerprint"
            ),
            "requested_action": signal.action.value,
            "is_current_champion": agent.get(
                "paper_activation_is_current_champion"
            ),
            "authorized": allowed,
            "authority_reason": authority_reason,
        },
    }
    if allowed:
        return AgentSignal(
            action=signal.action,
            confidence=signal.confidence,
            score=signal.score,
            rationale=signal.rationale,
            snapshot=snapshot,
        )

    return AgentSignal(
        action=TradeAction.HOLD,
        confidence=signal.confidence,
        score=signal.score,
        rationale=(
            f"{signal.rationale}; "
            f"activation_gate={authority_reason}"
        ),
        snapshot=snapshot,
    )


STRATEGY_VERSION_BINDING_POLICY = "strategy-version-binding-v1"


def strategy_version_binding_refusal(agent: dict[str, Any]) -> str | None:
    """Why an agent's stored genome is not its strategy version (None = bound).

    S2 (docs/self-improving-system-plan.md): a trading agent's genome must be
    exactly the frozen ``strategy_versions.config_snapshot`` it points at, so
    what is recorded and validated is what trades.
    """
    if not agent.get("strategy_version_id"):
        return "strategy_version_missing"
    version_genome = agent.get("strategy_version_config_snapshot")
    if not isinstance(version_genome, dict):
        return "strategy_version_snapshot_unavailable"
    if canonical_fingerprint(agent.get("genome") or {}) != canonical_fingerprint(
        version_genome
    ):
        return "genome_differs_from_strategy_version"
    return None


def _apply_strategy_version_gate(
    *,
    agent: dict[str, Any],
    signal: AgentSignal,
    enabled: bool,
    autonomous_trader: bool,
) -> AgentSignal:
    """Hold a BUY of an agent not bound to its strategy version.

    Only entries: exits, stops and every other action pass unchanged. Agent
    #1's active genome is versioned by her own generations and is exempt.
    Recorded on every BUY, also with the flag off, so turning it on can be
    checked against what it would have held.
    """
    if signal.action != TradeAction.BUY or autonomous_trader:
        return signal
    reason = strategy_version_binding_refusal(agent)
    blocked = enabled and reason is not None
    snapshot = {
        **signal.snapshot,
        "strategy_version_binding": {
            "policy_version": STRATEGY_VERSION_BINDING_POLICY,
            "enforced": enabled,
            "bound": reason is None,
            "reason": reason,
        },
    }
    if not blocked:
        return replace(signal, snapshot=snapshot)
    return AgentSignal(
        action=TradeAction.HOLD,
        confidence=signal.confidence,
        score=signal.score,
        rationale=f"{signal.rationale}; strategy_version_gate={reason}",
        snapshot={**snapshot, "paper_entry_allowed": False},
    )


def _position_values(
    position: dict[str, Any] | None,
) -> tuple[Decimal, Decimal]:
    if not position:
        return Decimal("0"), Decimal("0")
    return (
        _d(position.get("quantity")),
        _d(position.get("average_entry_price_usd")),
    )


async def _latest_market_reference(
    *,
    repository: Any,
    exchange: str,
    symbol: str,
) -> tuple[Decimal, dict[str, Any]]:
    if hasattr(repository, "get_latest_market_reference"):
        reference = await repository.get_latest_market_reference(
            exchange=exchange,
            symbol=symbol,
        )
        price = _d(reference["last_price"])
        observed_at = reference.get("observed_at")
        snapshot: dict[str, Any] = {
            "price_usd": str(price),
            "source": str(reference.get("source") or exchange),
        }
        if reference.get("bid_price") is not None:
            snapshot["bid_price_usd"] = str(reference["bid_price"])
        if reference.get("ask_price") is not None:
            snapshot["ask_price_usd"] = str(reference["ask_price"])
        if observed_at is not None:
            snapshot["observed_at"] = (
                observed_at.isoformat()
                if hasattr(observed_at, "isoformat")
                else str(observed_at)
            )
        for key in (
            "quote_currency", "account_currency",
            "native_last_price_usdc", "native_bid_price_usdc",
            "native_ask_price_usdc", "fx_usdcusd_bid",
            "fx_usdcusd_ask", "fx_source", "fx_observed_at",
            "quote_conversion_version",
        ):
            if reference.get(key) is not None:
                snapshot[key] = str(reference[key])
        if reference.get("market_observation_id") is not None:
            snapshot["market_observation_id"] = int(
                reference["market_observation_id"]
            )
        # The venue identity of this exact reference travels with the
        # decision to the order (docs/multi-venue-masterplan.md section 2).
        # The raw source is recorded, never defaulted: a reference without a
        # known source is refused at execution, not here.
        snapshot["execution_context"] = build_spot_execution_context(
            venue=exchange,
            symbol=symbol,
            reference=reference,
        ).to_snapshot()
        return price, snapshot

    price = await repository.get_latest_market_price(
        exchange=exchange,
        symbol=symbol,
    )
    # This branch reads market_snapshots keyed by the exchange itself, so
    # the exchange is the observation's source.
    return price, {
        "price_usd": str(price),
        "source": exchange,
        "execution_context": build_spot_execution_context(
            venue=exchange,
            symbol=symbol,
            reference={"last_price": price, "source": exchange},
        ).to_snapshot(),
    }


def _execution_context_from_reference(
    market_reference: dict[str, Any] | None,
) -> ExecutionContext | None:
    """The context recorded with the decision's own market reference."""
    snapshot = (market_reference or {}).get("execution_context")
    if snapshot is None:
        return None
    return ExecutionContext.from_snapshot(snapshot)


def _market_reference_age_seconds(
    market_reference: dict[str, Any] | None,
    *,
    now: datetime | None = None,
) -> Decimal | None:
    reference = market_reference or {}
    observed_at = reference.get("observed_at")
    if observed_at is None:
        return None

    if isinstance(observed_at, datetime):
        observed = observed_at
    else:
        try:
            observed = datetime.fromisoformat(
                str(observed_at).replace("Z", "+00:00")
            )
        except ValueError:
            return None

    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)

    current_time = now or utc_now()
    age_seconds = max(
        0.0,
        (current_time - observed.astimezone(timezone.utc)).total_seconds(),
    )
    return Decimal(str(age_seconds))


async def _colony_risk_snapshot(
    *,
    repository: Any,
    settings,
    exchange: str,
    derived_caps: tuple[Decimal, Decimal] | None = None,
) -> dict[str, Any]:
    # S2 risk classes: caps derived from the agents' classes; a setting may
    # only tighten them (app.services.risk_classes.effective_colony_cap).
    derived_loss, derived_exposure = derived_caps or (Decimal("0"), Decimal("0"))
    max_daily_loss = effective_colony_cap(
        derived_loss, settings.colony_max_daily_loss_pct
    )
    max_exposure = effective_colony_cap(
        derived_exposure, settings.colony_max_total_exposure_pct
    )
    if max_daily_loss <= 0 and max_exposure <= 0:
        return {
            "starting_net_equity_usd": Decimal("0"),
            "current_net_equity_usd": Decimal("0"),
            "total_exposure_usd": Decimal("0"),
            "stop_risk_usd": Decimal("0"),
            "portfolio_heat_pct": Decimal("0"),
            "portfolio_heat": {
                "version": "portfolio-heat-evidence-v1",
                "status": "NOT_EVALUATED",
                "authority": {
                    "observational_only": True,
                    "risk_guard_effect": False,
                },
            },
            "daily_loss_usd": Decimal("0"),
            "daily_loss_pct": Decimal("0"),
            "exposure_pct": Decimal("0"),
            "max_daily_loss_pct": Decimal("0"),
            "max_total_exposure_pct": Decimal("0"),
            "correlated_exposure": {
                "version": "correlated-exposure-context-v1",
                "status": "NOT_EVALUATED",
                "authority": {
                    "observational_only": True,
                    "risk_guard_effect": False,
                },
            },
        }

    risk_date = utc_now().date()
    current_net = await repository.get_colony_risk_net_equity(
        risk_date=risk_date,
    )
    starting_net = current_net
    if max_daily_loss > 0:
        starting_net = await repository.get_or_create_colony_daily_baseline(
            risk_date=risk_date,
            starting_net_equity_usd=current_net,
        )

    exposure = Decimal("0")
    stale_exposure_symbols: list[str] = []
    if max_exposure > 0:
        exposure = await repository.get_colony_total_exposure_usd(
            exchange=exchange,
        )
        # P2 age gate: exposure valued at a stale SPOT price blocks entries
        # (risk.py ``colony_exposure_price_stale``); exits are unaffected.
        if hasattr(repository, "get_stale_spot_exposure_symbols"):
            stale_exposure_symbols = (
                await repository.get_stale_spot_exposure_symbols(
                    exchange=exchange,
                    max_age_seconds=int(
                        settings.spot_valuation_max_price_age_seconds
                    ),
                )
            )

    correlated_exposure: dict[str, Any] = {
        "version": "correlated-exposure-context-v1",
        "status": "UNAVAILABLE",
        "authority": {
            "observational_only": True,
            "risk_guard_effect": False,
        },
    }
    if (
        exposure > 0
        and hasattr(repository, "get_colony_exposure_by_symbol_usd")
        and hasattr(repository, "get_recent_market_closes")
    ):
        try:
            exposures_by_symbol = (
                await repository.get_colony_exposure_by_symbol_usd(
                    exchange=exchange,
                )
            )
            closes_by_symbol = await repository.get_recent_market_closes(
                exchange=exchange,
                symbols=list(exposures_by_symbol),
                interval_minutes=60,
                limit_per_symbol=72,
            )
            correlated_exposure = build_correlated_exposure_context(
                exposures_by_symbol=exposures_by_symbol,
                price_series_by_symbol=closes_by_symbol,
            )
        except Exception as exc:
            correlated_exposure = {
                **correlated_exposure,
                "reason": f"{type(exc).__name__}: {exc}",
            }

    portfolio_heat: dict[str, Any] = {
        "version": "portfolio-heat-evidence-v1",
        "status": "UNAVAILABLE",
        "stop_risk_usd": Decimal("0"),
        "portfolio_heat_pct": Decimal("0"),
        "authority": {
            "observational_only": True,
            "risk_guard_effect": False,
        },
    }
    if (
        hasattr(repository, "get_active_agents")
        and hasattr(repository, "get_open_positions")
        and hasattr(repository, "get_latest_market_price")
    ):
        try:
            heat_positions: list[dict[str, Any]] = []
            for heat_agent in await repository.get_active_agents():
                heat_positions.extend(
                    await repository.get_open_positions(heat_agent["id"])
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
                        await repository.get_latest_market_price(
                            exchange=exchange,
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

    daily_loss = max(Decimal("0"), starting_net - current_net)
    daily_loss_pct = (
        Decimal("0")
        if starting_net <= 0
        else daily_loss / starting_net
    )
    exposure_pct = (
        Decimal("0")
        if current_net <= 0
        else exposure / current_net
    )
    return {
        "starting_net_equity_usd": starting_net,
        "current_net_equity_usd": current_net,
        "total_exposure_usd": exposure,
        "stop_risk_usd": _d(portfolio_heat.get("stop_risk_usd")),
        "portfolio_heat_pct": _d(
            portfolio_heat.get("portfolio_heat_pct")
        ),
        "portfolio_heat": portfolio_heat,
        "daily_loss_usd": daily_loss,
        "daily_loss_pct": daily_loss_pct,
        "exposure_pct": exposure_pct,
        "max_daily_loss_pct": max_daily_loss,
        "max_total_exposure_pct": max_exposure,
        "correlated_exposure": correlated_exposure,
        "stale_exposure_symbols": stale_exposure_symbols,
    }


def _free_cash_usd(account: dict[str, Any]) -> Decimal:
    """PAPER cash not reserved as futures margin.

    Futures margin is reserved from the same cash pool
    (docs/okx-futures-long-short.md, "Capital model"); SPOT entries and
    reproduction may only use the free part. Without reserved margin this is
    exactly ``cash_balance_usd``.
    """
    # One rule for SPOT and FUTURES (app.services.paper_capital); an
    # insolvency deficit is owed before cash backs a new entry.
    return account_free_cash_usd(account)


async def _agent_futures_capital(
    *,
    repository: Any,
    agent_id: Any,
    symbol: str,
    exchange: str,
) -> dict[str, Any]:
    """The agent's futures positions as seen by a SPOT entry (P3).

    docs/multi-venue-inventory.md, "Gemensamt kapital och skydd (P3)".
    Empty (every RiskContext field neutral) for an agent without futures
    positions, so SPOT is unchanged. An unrealized futures loss reduces the
    free cash, a gain never adds; a position whose loss cannot be valued
    blocks the entry; its notional counts toward the same underlying asset's
    ``max_position_pct`` and toward the agent's SPOT + FUTURES cap.
    """
    if not hasattr(repository, "get_futures_position_valuations"):
        return {}
    valuations = await repository.get_futures_position_valuations(agent_id)
    if not valuations:
        return {}
    unrealized = Decimal("0")
    unavailable = False
    futures_notional = Decimal("0")
    same_underlying = Decimal("0")
    asset = underlying_asset(symbol)
    for valuation in valuations:
        if valuation.unrealized_pnl_usd is None:
            unavailable = True
        else:
            unrealized += valuation.unrealized_pnl_usd
        notional = abs(
            valuation.notional_usd
            if valuation.notional_usd is not None
            else valuation.conservative_notional_usd
        )
        futures_notional += notional
        if underlying_asset(valuation.symbol) == asset:
            same_underlying += notional
    spot = await repository.get_agent_spot_exposure(agent_id, exchange=exchange)
    return {
        "futures_unrealized_pnl_usd": unrealized,
        "futures_valuation_unavailable": unavailable,
        "same_underlying_futures_notional_usd": same_underlying,
        "agent_combined_exposure_usd": (
            max(Decimal("0"), spot.gross_notional_usd) + futures_notional
        ),
        "agent_max_combined_exposure_pct": _d(
            get_settings().paper_futures_max_combined_exposure_pct
        ),
    }


async def _risk_context(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    price: Decimal,
    market_reference: dict[str, Any] | None = None,
    entry_market_reference_max_age_seconds: int = 0,
    event_risk: Decimal = Decimal("0"),
    critic_risk_level: str = "low",
    critic_block_entry: bool = False,
    colony_risk: dict[str, Any] | None = None,
    genome_override: dict[str, Any] | None = None,
    exchange: str | None = None,
) -> tuple[RiskContext, dict[str, Any] | None]:
    account = await repository.get_account(agent["id"])
    # Entries pass the SPOT exchange; exits never need the futures view.
    futures_capital = (
        await _agent_futures_capital(
            repository=repository,
            agent_id=agent["id"],
            symbol=symbol,
            exchange=exchange,
        )
        if exchange is not None
        else {}
    )
    position = await repository.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    quantity, _ = _position_values(position)
    last_trade = await repository.get_last_trade_at(
        agent["id"]
    )

    risk_policy_version = str(
        agent.get("risk_policy_version")
        or "legacy-risk-v0"
    )
    lifecycle_policy_version = str(
        agent.get("lifecycle_policy_version")
        or "legacy-lifecycle-v0"
    )
    lifecycle_state_value = str(
        agent.get("lifecycle_state") or "ACTIVE"
    ).upper()
    reactivation_completed_episodes: int | None = None
    reactivated_at = agent.get("reactivated_at")
    if (
        risk_policy_version == "risk-guard-recovery-v1"
        and lifecycle_state_value == "ACTIVE"
        and reactivated_at is not None
    ):
        if not hasattr(
            repository,
            "get_reactivation_completed_episode_count",
        ):
            raise RuntimeError(
                "Recovery Risk Guard requires PostgreSQL "
                "Lifecycle repository support"
            )
        reactivation_completed_episodes = (
            await repository.get_reactivation_completed_episode_count(
                agent_id=agent["id"],
                reactivated_at=reactivated_at,
            )
        )

    return (
        RiskContext(
            agent_status=str(agent["status"]),
            net_equity_usd=_d(
                agent["net_equity_usd"]
            ),
            peak_net_equity_usd=_d(
                agent["peak_net_equity_usd"]
            ),
            cash_balance_usd=account_free_cash_usd(
                account,
                futures_unrealized_pnl_usd=futures_capital.get(
                    "futures_unrealized_pnl_usd"
                ),
            ),
            position_quantity=quantity,
            market_price_usd=price,
            last_trade_at=last_trade,
            genome=(
                dict(genome_override)
                if genome_override is not None
                else agent.get("genome") or {}
            ),
            position_stop_loss_price_usd=_d(
                (position or {}).get("stop_loss_price_usd")
            ),
            event_risk=event_risk,
            critic_risk_level=critic_risk_level,
            critic_block_entry=critic_block_entry,
            critic_high_risk_size_multiplier=_d(
                get_settings().critic_high_risk_size_multiplier
            ),
            colony_starting_net_equity_usd=_d(
                (colony_risk or {}).get("starting_net_equity_usd")
            ),
            colony_current_net_equity_usd=_d(
                (colony_risk or {}).get("current_net_equity_usd")
            ),
            colony_total_exposure_usd=_d(
                (colony_risk or {}).get("total_exposure_usd")
            ),
            colony_stop_risk_usd=_d(
                (colony_risk or {}).get("stop_risk_usd")
            ),
            colony_portfolio_heat_pct=_d(
                (colony_risk or {}).get("portfolio_heat_pct")
            ),
            correlated_exposure_context=dict(
                (colony_risk or {}).get("correlated_exposure") or {}
            ),
            colony_max_daily_loss_pct=_d(
                (colony_risk or {}).get("max_daily_loss_pct")
            ),
            colony_max_total_exposure_pct=_d(
                (colony_risk or {}).get("max_total_exposure_pct")
            ),
            colony_exposure_stale_symbols=tuple(
                (colony_risk or {}).get("stale_exposure_symbols") or ()
            ),
            risk_policy_version=risk_policy_version,
            lifecycle_policy_version=lifecycle_policy_version,
            lifecycle_state=lifecycle_state_value,
            reactivation_completed_episodes=(
                reactivation_completed_episodes
            ),
            execution_halted=bool(
                agent.get("execution_halted")
            ),
            market_reference_age_seconds=(
                _market_reference_age_seconds(market_reference)
            ),
            entry_market_reference_max_age_seconds=Decimal(
                str(entry_market_reference_max_age_seconds)
            ),
            market_reference_source=str(
                (market_reference or {}).get("source") or ""
            ),
            risk_class=agent.get("risk_class"),
            futures_valuation_unavailable=bool(
                futures_capital.get("futures_valuation_unavailable")
            ),
            same_underlying_futures_notional_usd=_d(
                futures_capital.get("same_underlying_futures_notional_usd")
            ),
            agent_combined_exposure_usd=_d(
                futures_capital.get("agent_combined_exposure_usd")
            ),
            agent_max_combined_exposure_pct=_d(
                futures_capital.get("agent_max_combined_exposure_pct")
            ),
        ),
        position,
    )


async def _autonomous_trader_state(
    *,
    agent: dict[str, Any],
    settings: Any,
    repository: Any,
) -> dict[str, Any] | None:
    """Agent #1 autonomous trader state for this cycle, or None.

    None for every agent that is not the verified Agent #1 identity (they
    run exactly as before). For her: the active genome (G0 is bootstrapped
    once from her current genome), and the deterministic risk adaptation
    from her own closed outcomes on that genome. Any failure yields
    ``status=unavailable`` and her decisions HOLD (fail closed).
    """
    identity = resolve_autonomous_trader_identity(
        agent=agent,
        settings=settings,
    )
    if not identity["matched"]:
        if identity["enabled"] and identity["reason"] not in {
            "different_agent",
        }:
            print(
                "[colony] autonomous trader identity not matched "
                f"agent={agent.get('lineage')} reason={identity['reason']}",
                flush=True,
            )
        return None
    state: dict[str, Any] = {
        "identity": identity,
        "status": "unavailable",
        "risk_policy_version": AUTONOMOUS_TRADER_RISK_POLICY_VERSION,
        "independence": dict(AUTONOMOUS_TRADER_INDEPENDENCE),
        "authority": dict(AUTONOMOUS_TRADER_AUTHORITY),
    }
    if repository is None:
        state["reason"] = "postgres_backend_required"
        return state
    seed_genome = agent.get("genome") or {}
    try:
        active = await repository.ensure_bootstrap(
            agent_id=agent["id"],
            genome=bootstrap_genome_from_seed(seed_genome),
            source={
                "seed_genome_fingerprint": canonical_fingerprint(seed_genome),
                "lineage": agent.get("lineage"),
                "agent_number": agent.get("agent_number"),
            },
        )
        genome = dict(active["genome"])
        outcomes = await repository.get_closed_outcomes(
            agent_id=agent["id"],
            genome_fingerprint=active["genome_fingerprint"],
            limit=200,
        )
    except AutonomousTraderRepositoryError as exc:
        state["reason"] = f"repository_error:{type(exc).__name__}"
        print(
            "[colony] autonomous trader genome unavailable "
            f"agent={agent.get('lineage')} error={exc}",
            flush=True,
        )
        return state
    except Exception as exc:  # noqa: BLE001 - fail closed, never crash cycle
        state["reason"] = f"read_failed:{type(exc).__name__}"
        print(
            "[colony] autonomous trader genome unavailable "
            f"agent={agent.get('lineage')} error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return state

    peak = _d(agent.get("peak_net_equity_usd"))
    net = _d(agent.get("net_equity_usd"))
    drawdown = (
        max(Decimal("0"), (peak - net) / peak)
        if peak > 0
        else Decimal("0")
    )
    multiplier, adaptation = risk_adaptation(
        genome=genome,
        outcomes=outcomes,
        drawdown_pct=drawdown,
    )
    return {
        **state,
        "status": "active",
        "genome": genome,
        "genome_version_id": str(active["id"]),
        "generation": int(active["generation"]),
        "genome_fingerprint": str(active["genome_fingerprint"]),
        "risk_multiplier": multiplier,
        "risk_adaptation": adaptation,
    }


def _autonomous_snapshot(state: dict[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in state.items()
        if key not in {"genome", "risk_multiplier"}
    }


async def _knowledge_evidence(
    settings: Any,
) -> tuple[list[dict[str, Any]] | None, str | None]:
    """Knowledge Bank strategy evidence, read once per colony cycle.

    Observational only; a failure is recorded and never fails the cycle.
    """
    if not (
        getattr(settings, "database_backend", "") == "postgres"
        and getattr(settings, "database_url", "")
    ):
        return None, "postgres_backend_required"
    try:
        reader = PostgresKnowledgeRecommendationReader(
            database_url=settings.database_url
        )
        return await reader.latest_strategy_evidence(), None
    except Exception as exc:  # noqa: BLE001 - observational read
        print(
            f"[colony] knowledge recommendations unavailable "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        return None, f"read_failed:{type(exc).__name__}"


async def _research_history_intelligence_runs(
    *,
    agents: list[dict[str, Any]],
    intelligence_run: dict[str, Any],
    symbols: list[str],
    exchange: str,
    runtime_history_candles: int,
    min_candles: int,
    settings: Any,
    now: datetime,
) -> dict[str, dict[str, Any]]:
    """Per-agent intelligence runs for rule-spec genomes' research history.

    An agent whose genome needs a longer closed-candle window than the
    runtime quant snapshots (research_history_candles) gets a copy of the
    cycle's run with those timeframes recomputed; everyone else keeps the
    shared run.
    """
    runs: dict[str, dict[str, Any]] = {}
    cache: dict[tuple[Any, ...], Any] = {}
    runtime_context = intelligence_run.get("quant_context") or {}
    sources: dict[str, Any] = {}
    for agent in agents:
        try:
            requirement = research_history_requirement(
                agent.get("genome") or {},
                runtime_history_candles=runtime_history_candles,
            )
        except ValueError as exc:
            print(
                f"[colony] research history skipped agent={agent['id']} "
                f"reason={exc}",
                flush=True,
            )
            continue
        if requirement is None:
            continue
        if not sources:
            sources = {
                "quant_repository": create_quant_repository(settings),
                "market_data": create_market_data_adapter(settings),
                "market_repository": create_market_data_repository(settings),
            }
        quant_context = dict(runtime_context)
        audits = {}
        for symbol in symbols:
            quant_context[symbol], audits[symbol] = (
                await research_history_snapshots(
                    requirement=requirement,
                    symbol=symbol,
                    exchange=exchange,
                    runtime_snapshots=runtime_context.get(symbol) or {},
                    min_candles=min_candles,
                    as_of=now,
                    cache=cache,
                    **sources,
                )
            )
        print(
            f"[colony] research history agent={agent['id']} "
            f"history={requirement['history_candles']} "
            + " ".join(
                f"{symbol}:{interval}={status}"
                for symbol, audit in audits.items()
                for interval, status in audit["timeframes"].items()
            ),
            flush=True,
        )
        runs[str(agent["id"])] = {
            **intelligence_run,
            "quant_context": quant_context,
            "research_history": audits,
        }
    return runs


async def _update_research_trailing_stops(
    *,
    repository: Any,
    agents: list[dict[str, Any]],
    quant_context: dict[str, Any],
    exchange: str,
    now: datetime,
    agent_quant_contexts: dict[str, dict[str, Any]] | None = None,
) -> int:
    """Ratchet the ATR chandelier stop of rule-spec Champions' positions.

    Runs once per colony cycle before decisions. ATR comes from the cycle's
    quant snapshots (closed candles only); without it the stop stays where
    it is, it is never lowered. The realtime worker and the colony fallback
    enforce the stored stop as before.
    """
    raised = 0
    for agent in agents:
        genome = agent.get("genome") or {}
        try:
            trail = paper_atr_trail(genome)
        except ValueError as exc:
            print(
                f"[colony] research trail skipped agent={agent['id']} "
                f"reason={exc}",
                flush=True,
            )
            continue
        if trail is None:
            continue
        agent_context = (agent_quant_contexts or {}).get(
            str(agent["id"]), quant_context
        )
        for position in await repository.get_open_positions(agent["id"]):
            symbol = str(position["symbol"])
            snapshot = (
                (agent_context.get(symbol) or {}).get(
                    str(trail["atr_timeframe"])
                )
                or {}
            )
            atr = _d(snapshot.get("atr_14"))
            if atr <= 0:
                print(
                    f"[colony] research trail held agent={agent['id']} "
                    f"symbol={symbol} reason=missing_atr",
                    flush=True,
                )
                continue
            update = await repository.raise_research_atr_trailing_stop(
                agent_id=agent["id"],
                symbol=symbol,
                exchange=exchange,
                base_interval_minutes=trail["base_interval_minutes"],
                atr_value=atr,
                atr_multiple=trail["atr_multiple"],
                now=now,
                activation_r=trail.get("activation_r"),
            )
            if update and update["stop_raised"]:
                raised += 1
                print(
                    f"[colony] research trail raised agent={agent['id']} "
                    f"symbol={symbol} "
                    f"stop={update['stop_loss_price_usd']} "
                    f"high_water={update['high_water_usd']} atr={atr}",
                    flush=True,
                )
    return raised


def _with_entry_risk_plan(
    *,
    context: RiskContext,
    action: TradeAction,
    price: Decimal,
    symbol_snapshots: Any,
) -> RiskContext:
    """Attach the ATR entry plan of a research_entry_risk genome to a BUY."""
    if action != TradeAction.BUY:
        return context
    plan = paper_entry_risk_plan(
        genome=context.genome,
        price=price,
        snapshots=(
            symbol_snapshots if isinstance(symbol_snapshots, dict) else {}
        ),
    )
    if plan is None:
        return context
    return replace(context, entry_risk_plan=plan)


def _execution_reference_price(
    *,
    action: TradeAction,
    fallback_price: Decimal,
    market_reference: dict[str, Any] | None,
) -> Decimal:
    reference = market_reference or {}
    if action == TradeAction.BUY:
        candidate = _d(reference.get("ask_price_usd"))
    elif action in {
        TradeAction.SELL,
        TradeAction.CLOSE,
    }:
        candidate = _d(reference.get("bid_price_usd"))
    else:
        return fallback_price

    return candidate if candidate > 0 else fallback_price


async def _execute_approved(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    price: Decimal,
    decision_id,
    approval,
    market_reference: dict[str, Any] | None = None,
) -> bool:
    if not approval.approved or not approval.approved_action:
        return False

    try:
        execution_context = _execution_context_from_reference(
            market_reference
        )
    except VenueIntegrityError as exc:
        print(
            "[colony] NO_EXECUTION venue_integrity "
            f"code={exc.code} agent={agent.get('id')} "
            f"decision_id={decision_id} symbol={symbol} "
            f"detail={exc.message}",
            flush=True,
        )
        return False

    execution_price = _execution_reference_price(
        action=approval.approved_action,
        fallback_price=price,
        market_reference=market_reference,
    )
    settings = get_settings()
    venue = create_execution_venue(settings)
    return await venue.execute_approved(
        repository=repository,
        agent=agent,
        symbol=symbol,
        market_price_usd=execution_price,
        decision_id=decision_id,
        approval=approval,
        settings=settings,
        execution_context=execution_context,
    )


async def _process_protective_exits(
    *,
    repository: Any,
    agents: list[dict[str, Any]],
    exchange: str,
) -> int:
    settings = get_settings()

    if (
        settings.realtime_execution_enabled
        and hasattr(repository, "realtime_prices_fresh")
    ):
        realtime_fresh = await repository.realtime_prices_fresh(
            exchange=exchange,
            symbols=settings.market_data_symbol_list,
            max_age_seconds=settings.realtime_price_stale_seconds,
        )
        if realtime_fresh:
            return 0

    closed = 0
    now = utc_now()
    for agent in agents:
        for position in await repository.get_open_positions(agent["id"]):
            symbol = str(position["symbol"])
            price, market_reference = await _latest_market_reference(
                repository=repository,
                exchange=exchange,
                symbol=symbol,
            )
            execution_price = _execution_reference_price(
                action=TradeAction.CLOSE,
                fallback_price=price,
                market_reference=market_reference,
            )
            try:
                execution_context = _execution_context_from_reference(
                    market_reference
                )
            except VenueIntegrityError as exc:
                print(
                    "[colony] NO_EXECUTION venue_integrity "
                    f"code={exc.code} agent={agent.get('id')} "
                    f"symbol={symbol} path=colony_fallback "
                    f"detail={exc.message}",
                    flush=True,
                )
                continue
            if await execute_paper_protective_exit(
                repository=repository,
                agent=agent,
                position=position,
                exchange=exchange,
                trigger_price=price,
                execution_price=execution_price,
                settings=settings,
                now=now,
                source="colony_fallback",
                market_reference=market_reference,
                execution_context=execution_context,
            ):
                closed += 1
    return closed

async def _close_all_positions_for_lifecycle(
    *,
    repository: Any,
    agent: dict[str, Any],
    exchange: str,
    settings,
    forced_exit_reason: str,
) -> bool:
    for position in await repository.get_open_positions(
        agent["id"]
    ):
        symbol = str(position["symbol"])
        price, market_reference = await _latest_market_reference(
            repository=repository,
            exchange=exchange,
            symbol=symbol,
        )
        context, _ = await _risk_context(
            repository=repository,
            agent=agent,
            symbol=symbol,
            price=price,
        )
        approval = evaluate_risk(
            action=TradeAction.CLOSE,
            confidence=Decimal("1"),
            context=context,
            fee_bps=paper_spot_fee_bps(settings),
            forced_exit_reason=forced_exit_reason,
        )
        decision_id = await repository.save_decision(
            agent_id=agent["id"],
            symbol=symbol,
            action=TradeAction.CLOSE,
            confidence=Decimal("1"),
            rationale=forced_exit_reason,
            strategy_score=Decimal("0"),
            strategy_snapshot={
                "forced_exit": forced_exit_reason,
                "agent_genome": agent.get("genome") or {},
                "strategy_identity": {
                    "strategy_version_id": (
                        str(agent["strategy_version_id"])
                        if agent.get("strategy_version_id")
                        is not None
                        else None
                    ),
                    "genome_fingerprint": canonical_fingerprint(
                        agent.get("genome") or {}
                    ),
                },
            },
            intelligence_run_id=None,
            market_snapshot=market_reference,
        )
        await repository.save_risk_evaluation(
            decision_id=decision_id,
            agent_id=agent["id"],
            symbol=symbol,
            approval=approval,
            snapshot={
                "forced_exit": forced_exit_reason,
            },
        )
        await _execute_approved(
            repository=repository,
            agent=agent,
            symbol=symbol,
            price=price,
            decision_id=decision_id,
            approval=approval,
            market_reference=market_reference,
        )

    remaining = await repository.get_open_positions(
        agent["id"]
    )
    if remaining:
        return False
    # The colony never closes futures positions (phase C has no futures
    # decisions); an agent with an open futures position is not flat and is
    # not marked dead until that position is closed or liquidated.
    if hasattr(repository, "get_open_futures_positions"):
        if await repository.get_open_futures_positions(agent["id"]):
            return False
    return True


async def _process_legacy_lifecycle(
    *,
    repository: Any,
    agent: dict[str, Any],
    exchange: str,
    settings,
) -> str:
    refreshed = await repository.get_agent(agent["id"])
    state = lifecycle_state(
        birth_capital_usd=_d(refreshed["birth_capital_usd"]),
        net_equity_usd=_d(refreshed["net_equity_usd"]),
    )

    if state == "dead":
        closed = await _close_all_positions_for_lifecycle(
            repository=repository,
            agent=refreshed,
            exchange=exchange,
            settings=settings,
            forced_exit_reason="lifecycle_death_exit",
        )
        if not closed:
            return "death_close_pending"

        await repository.refresh_agent_equity(
            agent=refreshed,
            exchange=exchange,
        )
        await repository.mark_agent_dead(
            agent_id=refreshed["id"],
        )
        return "dead"

    if state == "reproduce":
        if _reproduction_gated(settings):
            return REPRODUCTION_GATED
        account = await repository.get_account(refreshed["id"])
        birth_capital = _d(refreshed["birth_capital_usd"])
        if _free_cash_usd(account) < birth_capital:
            return "reproduction_waiting_for_cash"

        child_generation = int(refreshed["generation"]) + 1
        child_genome = mutate_genome(
            refreshed.get("genome") or {},
            parent_id=str(refreshed["id"]),
            child_generation=child_generation,
        )
        child_id = await repository.clone_agent(
            parent_id=refreshed["id"],
            child_genome=child_genome,
        )
        if child_id is not None:
            await repository.refresh_agent_equity(
                agent=refreshed,
                exchange=exchange,
            )
            return f"reproduced:{child_id}"

    return "active"


def _reproduction_gated(settings: Any) -> bool:
    """S2: reproduction no longer creates an unvalidated trading child."""
    return bool(getattr(settings, "lifecycle_gated_reproduction_enabled", False))


REPRODUCTION_GATED = "reproduction_gated_awaiting_validation"


def _risk_classes_enabled(settings: Any) -> bool:
    return bool(getattr(settings, "paper_risk_classes_enabled", False))


async def _process_risk_classes(
    *,
    repository: Any,
    agents: list[dict[str, Any]],
    exchange: str,
    settings,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Give every active agent its class; retire the ones past its drawdown.

    S2 (app.services.risk_classes). Returns the agents that trade this
    cycle, each with ``risk_class`` attached, and the classes by agent id.
    An agent whose class drawdown is breached has its positions closed
    normally, its strategy version marked failed in PAPER and is paused;
    while a close is pending it does not trade.
    Agent #1's autonomous genome keeps its own fixed policy.
    """
    survivors: list[dict[str, Any]] = []
    classes: dict[str, str] = {}
    for agent in agents:
        genome = agent.get("genome") or {}
        if str(genome.get("strategy_type") or "") == "autonomous_trader_v1":
            survivors.append(agent)
            continue
        now = utc_now()
        state = await repository.get_risk_class_state(agent_id=agent["id"])
        closed_trades = 0
        if state is not None:
            closed_trades = await repository.count_closed_trades_since(
                agent_id=agent["id"], since=state["created_at"]
            )
        decision = evaluate_risk_class(
            current=state,
            peak_net_equity_usd=(state or {}).get("peak_net_equity_usd"),
            net_equity_usd=agent.get("net_equity_usd"),
            strategy_version_id=agent.get("strategy_version_id"),
            closed_trades_since=closed_trades,
            now=now,
        )
        if decision.action == "failed":
            closed = await _close_all_positions_for_lifecycle(
                repository=repository,
                agent=agent,
                exchange=exchange,
                settings=settings,
                forced_exit_reason="risk_class_failure_exit",
            )
            if closed:
                await repository.refresh_agent_equity(
                    agent=agent, exchange=exchange
                )
                # The strategy failed, not the agent: the verdict is on the
                # version it traded, and the agent is paused for a new one.
                if agent.get("strategy_version_id"):
                    await repository.record_strategy_paper_verdict(
                        strategy_version_id=agent["strategy_version_id"],
                        agent_id=agent["id"],
                        verdict="failed_in_paper",
                        policy_version=RISK_CLASS_POLICY_VERSION,
                        evidence={"reason": decision.reason, **decision.evidence},
                    )
                await repository.pause_agent_for_risk_class(
                    agent_id=agent["id"],
                    reason=decision.reason,
                    evidence=decision.evidence,
                    policy_version=RISK_CLASS_POLICY_VERSION,
                    transitioned_at=now,
                )
            print(
                "[colony] risk class failure "
                f"agent={agent.get('lineage')} class={decision.risk_class} "
                f"drawdown={decision.evidence.get('drawdown_pct')} "
                f"{'paused' if closed else 'close_pending'}",
                flush=True,
            )
            continue
        if decision.records_event:
            if decision.baseline_net_equity_usd <= 0:
                # No positive equity to start a class from: no entries.
                print(
                    "[colony] risk class skipped "
                    f"agent={agent.get('lineage')} reason=non_positive_equity",
                    flush=True,
                )
                continue
            await repository.record_risk_class_event(
                agent_id=agent["id"],
                risk_class=decision.risk_class,
                previous_class=decision.previous_class,
                reason=decision.action,
                policy_version=RISK_CLASS_POLICY_VERSION,
                strategy_version_id=agent.get("strategy_version_id"),
                baseline_net_equity_usd=decision.baseline_net_equity_usd,
                evidence={"reason": decision.reason, **decision.evidence},
            )
            print(
                "[colony] risk class "
                f"agent={agent.get('lineage')} {decision.previous_class}"
                f"->{decision.risk_class} reason={decision.reason}",
                flush=True,
            )
        else:
            await repository.raise_risk_class_peak(
                agent_id=agent["id"],
                class_event_id=state["id"],
                net_equity_usd=_d(agent.get("net_equity_usd")),
            )
        classes[str(agent["id"])] = decision.risk_class
        survivors.append({**agent, "risk_class": decision.risk_class})
    return survivors, classes


async def _process_strategy_probation(
    *,
    repository: Any,
    agents: list[dict[str, Any]],
    exchange: str,
    settings,
) -> list[dict[str, Any]]:
    """S4 step C: hold every validated strategy to its contract.

    Behind ``PAPER_STRATEGY_PROBATION_ENABLED`` (app.services.strategy_probation).
    An agent whose version breaks its contract over the trailing 90 days
    (after 90 days on it) is handled exactly like a risk class failure: its
    positions are closed normally, the version gets a ``failed_in_paper``
    verdict and the agent is paused, so the autonomous replacement gives it
    the next validated strategy. Agent #1's autonomous genome, the Champion
    (its own health halt and rollback) and agents without a contract are
    left alone.
    """
    if not bool(getattr(settings, "paper_strategy_probation_enabled", False)):
        return agents
    survivors: list[dict[str, Any]] = []
    now = utc_now()
    window_start = now - timedelta(days=PROBATION_DAYS)
    for agent in agents:
        genome = agent.get("genome") or {}
        if (
            str(genome.get("strategy_type") or "") == "autonomous_trader_v1"
            or str(agent.get("execution_role") or "") == "champion"
            or not agent.get("strategy_version_id")
        ):
            survivors.append(agent)
            continue
        inputs = await repository.get_strategy_probation_inputs(
            agent_id=agent["id"],
            strategy_version_id=agent["strategy_version_id"],
            window_start=window_start,
        )
        verdict = evaluate_probation(
            contract=inputs["contract"],
            version_started_at=inputs["version_started_at"],
            now=now,
            net_equity_usd=agent.get("net_equity_usd"),
            net_equity_window_start_usd=inputs["net_equity_window_start_usd"],
            closed_trades_in_window=inputs["closed_trades_in_window"],
        )
        if verdict["status"] != "breached":
            survivors.append(agent)
            continue
        closed = await _close_all_positions_for_lifecycle(
            repository=repository,
            agent=agent,
            exchange=exchange,
            settings=settings,
            forced_exit_reason="strategy_contract_breach_exit",
        )
        if closed:
            await repository.refresh_agent_equity(agent=agent, exchange=exchange)
            evidence = {
                **verdict,
                "window_start_snapshot_at": inputs.get("window_start_snapshot_at"),
            }
            await repository.record_strategy_paper_verdict(
                strategy_version_id=agent["strategy_version_id"],
                agent_id=agent["id"],
                verdict="failed_in_paper",
                policy_version=PROBATION_POLICY_VERSION,
                evidence=evidence,
            )
            await repository.pause_agent_for_risk_class(
                agent_id=agent["id"],
                reason=verdict["reasons"][0],
                evidence=evidence,
                policy_version=PROBATION_POLICY_VERSION,
                transitioned_at=now,
            )
        print(
            "[colony] strategy contract breach "
            f"agent={agent.get('lineage')} reasons={','.join(verdict['reasons'])} "
            f"return_pct={verdict.get('window_return_pct')} "
            f"trades={verdict.get('closed_trades_in_window')} "
            f"{'paused' if closed else 'close_pending'}",
            flush=True,
        )
    return survivors


async def _process_lifecycle_v1(
    *,
    repository: Any,
    agent: dict[str, Any],
    exchange: str,
    settings,
) -> str:
    required = (
        "get_lifecycle_outcomes",
        "apply_lifecycle_transition",
        "update_probation_evidence_status",
    )
    if any(
        not hasattr(repository, name)
        for name in required
    ):
        raise RuntimeError(
            "Lifecycle Policy v1 requires PostgreSQL "
            "Lifecycle repository support"
        )

    refreshed = await repository.get_agent(agent["id"])
    outcomes = await repository.get_lifecycle_outcomes(
        agent_id=refreshed["id"],
    )
    evaluation = evaluate_lifecycle_v1(
        agent=refreshed,
        outcomes=outcomes,
    )

    if (
        evaluation.probation_evidence_status is not None
        and str(refreshed.get("lifecycle_state") or "").upper()
        == "PROBATION"
        and not evaluation.transition_applied
    ):
        await repository.update_probation_evidence_status(
            agent_id=refreshed["id"],
            evidence_status=(
                evaluation.probation_evidence_status
            ),
        )

    if evaluation.transition_applied:
        target = str(evaluation.to_state)
        if target in {"RETIRED", "DEAD"}:
            forced_reason = (
                "lifecycle_retirement_exit"
                if target == "RETIRED"
                else "lifecycle_death_exit"
            )
            closed = await _close_all_positions_for_lifecycle(
                repository=repository,
                agent=refreshed,
                exchange=exchange,
                settings=settings,
                forced_exit_reason=forced_reason,
            )
            if not closed:
                return (
                    "retirement_close_pending"
                    if target == "RETIRED"
                    else "death_close_pending"
                )
            await repository.refresh_agent_equity(
                agent=refreshed,
                exchange=exchange,
            )

        transitioned_at = utc_now()
        await repository.apply_lifecycle_transition(
            agent_id=refreshed["id"],
            evaluation=evaluation,
            transitioned_at=transitioned_at,
        )
        if target == "DEAD":
            return "dead"
        if target == "RETIRED":
            return "retired"
        if target == "PROBATION":
            return "probation"
        if target == "ACTIVE":
            return "reactivated"

    refreshed = await repository.get_agent(agent["id"])
    if reproduction_eligible_v1(agent=refreshed):
        if _reproduction_gated(settings):
            return REPRODUCTION_GATED
        account = await repository.get_account(refreshed["id"])
        birth_capital = _d(refreshed["birth_capital_usd"])
        if _free_cash_usd(account) < birth_capital:
            return "reproduction_waiting_for_cash"

        child_generation = int(refreshed["generation"]) + 1
        child_genome = mutate_genome(
            refreshed.get("genome") or {},
            parent_id=str(refreshed["id"]),
            child_generation=child_generation,
        )
        child_id = await repository.clone_agent(
            parent_id=refreshed["id"],
            child_genome=child_genome,
        )
        if child_id is not None:
            await repository.refresh_agent_equity(
                agent=refreshed,
                exchange=exchange,
            )
            return f"reproduced:{child_id}"

    state = str(
        refreshed.get("lifecycle_state") or "ACTIVE"
    ).lower()
    return state


async def _process_lifecycle(
    *,
    repository: Any,
    agent: dict[str, Any],
    exchange: str,
    settings,
) -> str:
    policy_version = str(
        agent.get("lifecycle_policy_version")
        or "legacy-lifecycle-v0"
    )
    if policy_version == LIFECYCLE_POLICY_V1:
        return await _process_lifecycle_v1(
            repository=repository,
            agent=agent,
            exchange=exchange,
            settings=settings,
        )
    return await _process_legacy_lifecycle(
        repository=repository,
        agent=agent,
        exchange=exchange,
        settings=settings,
    )


async def run_once() -> None:
    settings = get_settings()
    if settings.execution_mode != ExecutionMode.PAPER:
        raise RuntimeError(
            "Autonomous colony worker requires EXECUTION_MODE=paper"
        )
    colony = create_colony_repository(settings)
    intelligence = create_intelligence_repository(settings)
    paper_experiments = (
        PostgresPaperExperimentRepository(
            database_url=settings.database_url
        )
        if (
            settings.database_backend == "postgres"
            and settings.database_url
        )
        else None
    )

    experience_recall_repository = (
        PostgresLearningAnalysisRepository(
            database_url=settings.database_url
        )
        if (
            settings.database_backend == "postgres"
            and settings.database_url
        )
        else None
    )

    autonomous_repository = (
        PostgresAutonomousTraderRepository(
            database_url=settings.database_url
        )
        if (
            getattr(settings, "agent1_autonomous_trader_enabled", False)
            and settings.database_backend == "postgres"
            and settings.database_url
        )
        else None
    )

    # Autonomous replacement (migration 119, owner decision 2026-10-27): an
    # agent the risk classes paused gets the next validated strategy and is
    # resumed before this cycle's agents are read; unavailable = nothing.
    try:
        for item in await run_autonomous_replacements(settings):
            print(
                "[colony] autonomous replacement "
                f"agent={item.get('agent_id')} status={item.get('status')} "
                f"strategy={item.get('candidate_id') or item.get('reason')} "
                f"tier={item.get('evidence_tier')}",
                flush=True,
            )
    except Exception as exc:  # noqa: BLE001 - never stop the colony
        print(f"[colony] autonomous replacement unavailable error={type(exc).__name__}: {exc}", flush=True)

    agents = await colony.ensure_seed_agents(
        seed_genomes=SEED_AGENT_GENOMES,
        birth_capital_usd=Decimal(
            str(settings.agent_birth_capital_usd)
        ),
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )
    exchange = settings.market_data_provider.lower()
    # Operator strategy assignments (migration 114), read once per cycle and
    # put on each agent row where it is read; unreadable = none (fail closed).
    operator_assignments = await _operator_assignments(settings)
    # Before any protective-exit processing or new agent decision: refuse
    # to start when an open SPOT position cannot be priced by the active
    # venue (both directions; the OKX direction keeps its cutover guard).
    await assert_spot_venue_preflight(colony, exchange)

    protective_closed = await _process_protective_exits(
        repository=colony,
        agents=agents,
        exchange=exchange,
    )

    risk_classes_enabled = _risk_classes_enabled(settings)
    colony_risk_enabled = (
        settings.colony_max_daily_loss_pct > 0
        or settings.colony_max_total_exposure_pct > 0
        or risk_classes_enabled
    )
    if colony_risk_enabled:
        for agent in agents:
            await colony.refresh_agent_equity(
                agent=agent,
                exchange=exchange,
            )
        agents = await colony.get_active_agents()
    risk_class_by_agent: dict[str, str] = {}
    derived_caps: tuple[Decimal, Decimal] | None = None
    if risk_classes_enabled:
        agents, risk_class_by_agent = await _process_risk_classes(
            repository=colony,
            agents=agents,
            exchange=exchange,
            settings=settings,
        )
        agents = await _process_strategy_probation(
            repository=colony,
            agents=agents,
            exchange=exchange,
            settings=settings,
        )
        derived_caps = derived_colony_caps(agents)
    initial_colony_risk = await _colony_risk_snapshot(
        repository=colony,
        settings=settings,
        exchange=exchange,
        derived_caps=derived_caps,
    )
    if colony_risk_enabled:
        print(
            "[colony] risk guard "
            f"daily_loss_pct={initial_colony_risk['daily_loss_pct']:.6f} "
            f"max_daily_loss_pct={initial_colony_risk['max_daily_loss_pct']} "
            f"exposure_pct={initial_colony_risk['exposure_pct']:.6f} "
            f"max_exposure_pct={initial_colony_risk['max_total_exposure_pct']}",
            flush=True,
        )

    # Agent #1 needs independent Quant evidence, not a completed AI run.
    # Preserve the shared Intelligence prerequisite for every other agent.
    try:
        shared_intelligence_run = await intelligence.get_latest_completed_run()
    except Exception as exc:  # noqa: BLE001 - independently continue Agent #1
        print(
            "[colony] shared intelligence unavailable "
            f"error={type(exc).__name__}: {exc}",
            flush=True,
        )
        shared_intelligence_run = None
    run_id = (
        str(shared_intelligence_run["id"])
        if shared_intelligence_run is not None
        else None
    )
    runtime_quant_context = await intelligence.get_latest_quant_snapshots(
        exchange=exchange,
        symbols=settings.market_data_symbol_list,
        interval_minutes=settings.analysis_timeframe_list,
    )
    missing_runtime_quant = [
        f"{symbol}:{interval}m"
        for symbol in settings.market_data_symbol_list
        for interval in settings.quant_timeframe_list
        if str(interval) not in runtime_quant_context.get(symbol, {})
    ]
    shared_inputs_ready = (
        shared_intelligence_run is not None and not missing_runtime_quant
    )
    if shared_intelligence_run is None:
        print("[colony] no completed shared intelligence run", flush=True)
    if missing_runtime_quant:
        print(
            "[colony] shared quant context unavailable "
            f"missing={','.join(missing_runtime_quant)}",
            flush=True,
        )
    intelligence_run = {
        **(shared_intelligence_run or {
            "id": None,
            "final_decisions": {},
            "total_ai_cost_usd": Decimal("0"),
        }),
        "quant_context": runtime_quant_context,
    }
    cycle_now = utc_now()
    knowledge_evidence, knowledge_unavailable = await _knowledge_evidence(
        settings
    )
    agent_intelligence_runs = (
        await _research_history_intelligence_runs(
            agents=agents,
            intelligence_run=intelligence_run,
            symbols=settings.market_data_symbol_list,
            exchange=exchange,
            runtime_history_candles=settings.quant_history_candles,
            min_candles=settings.quant_min_candles,
            settings=settings,
            now=cycle_now,
        )
        if shared_inputs_ready else {}
    )
    if shared_inputs_ready:
        # The legacy agents retain their existing shared-data precondition.
        # Without it, do not update their research trailing stops.
        await _update_research_trailing_stops(
            repository=colony,
            agents=agents,
            quant_context=runtime_quant_context,
            exchange=exchange,
            now=cycle_now,
            agent_quant_contexts={
                agent_id: run["quant_context"]
                for agent_id, run in agent_intelligence_runs.items()
            },
        )
    cycle_intelligence_run = intelligence_run
    runtime_decision_context = _runtime_decision_context(
        intelligence_run_id=run_id,
        quant_context=runtime_quant_context,
    )

    final_decisions = intelligence_run.get("final_decisions") or {}
    ai_budget_paused = bool(
        final_decisions.get("ai_budget_paused")
    )
    active_count = max(1, len(agents))
    shared_cost = _d(
        intelligence_run.get("total_ai_cost_usd")
    )
    allocated_cost = (
        shared_cost / Decimal(active_count)
    ).quantize(Decimal("0.00000001"))

    processed = 0
    trades = 0
    holds = 0
    rejected = 0
    deaths = 0
    births = 0

    for agent in agents:
        is_independent_agent1 = resolve_autonomous_trader_identity(
            agent=agent,
            settings=settings,
        )["matched"]
        if not is_independent_agent1 and not shared_inputs_ready:
            continue
        # A dedicated fingerprint on her closed-candle Quant context; the
        # NULL Intelligence FK requires migration 106 before this release.
        agent_run_id = None if is_independent_agent1 else run_id
        agent_decision_context = (
            _runtime_decision_context(
                intelligence_run_id=None,
                quant_context=runtime_quant_context,
            )
            if is_independent_agent1
            else runtime_decision_context
        )
        cycle_claim = await colony.claim_cycle(
            agent_id=agent["id"],
            intelligence_run_id=agent_run_id,
            decision_context_fingerprint=(
                agent_decision_context[
                    "decision_context_fingerprint"
                ]
            ),
            allocated_ai_cost_usd=(
                Decimal("0") if is_independent_agent1 else allocated_cost
            ),
        )
        if cycle_claim is None:
            continue
        # A rule-spec genome with research_history_candles decides on its
        # own longer-history snapshots; everyone else on the shared run.
        intelligence_run = agent_intelligence_runs.get(
            str(agent["id"]), cycle_intelligence_run
        )

        cycle_ai_cost = _d(
            cycle_claim.get("allocated_ai_cost_usd")
        )

        try:
            if cycle_ai_cost > 0:
                await colony.allocate_ai_cost(
                    agent_id=agent["id"],
                    amount_usd=cycle_ai_cost,
                    intelligence_run_id=run_id,
                )
            await colony.refresh_agent_equity(
                agent=agent,
                exchange=exchange,
            )

            refreshed_agents = [
                item
                for item in await colony.get_active_agents()
                if str(item["id"]) == str(agent["id"])
            ]
            if refreshed_agents:
                agent = refreshed_agents[0]
            if risk_classes_enabled:
                agent["risk_class"] = risk_class_by_agent.get(str(agent["id"]))
            attach_operator_assignments([agent], operator_assignments)
            operator_authorized = operator_paper_authorized(
                agent,
                enabled=bool(getattr(settings, "paper_operator_strategy_execution_enabled", False)),
            )

            autonomous = await _autonomous_trader_state(
                agent=agent,
                settings=settings,
                repository=autonomous_repository,
            )
            base_genome = agent.get("genome") or {}
            if autonomous is not None and autonomous["status"] == "active":
                # Agent #1 decides on her own active genome; agents.genome
                # (her seed genome) is left untouched for rollback by flag.
                base_genome = autonomous["genome"]
            execution_role = str(
                agent.get("execution_role") or "evolution"
            )
            experiment_runtime_enabled = bool(
                getattr(
                    settings,
                    "paper_experiment_runtime_enabled",
                    False,
                )
            )
            experiment_runtime = {
                "policy_version": (
                    PAPER_EXPERIMENT_RUNTIME_POLICY_VERSION
                ),
                "enabled": experiment_runtime_enabled,
                "status": (
                    "none"
                    if experiment_runtime_enabled
                    else "disabled"
                ),
                "scope": "risk_sizing_only",
                "effective_genome": dict(base_genome),
                "applied_assignments": [],
                "blocked_assignments": [],
            }
            if autonomous is not None:
                # Her sizing comes only from her genome and the fixed
                # policy; controlled PAPER experiments never overlay it.
                experiment_runtime = {
                    **experiment_runtime,
                    "status": "excluded_autonomous_trader",
                }
            elif (
                paper_experiments is not None
                and experiment_runtime_enabled
            ):
                try:
                    runtime_assignments = (
                        await paper_experiments
                        .get_active_runtime_assignments(
                            agent_id=agent["id"],
                        )
                    )
                    experiment_runtime = (
                        build_runtime_sizing_overlay(
                            base_genome=base_genome,
                            assignments=runtime_assignments,
                            execution_role=execution_role,
                        )
                    )
                except PaperExperimentRepositoryError as exc:
                    experiment_runtime = {
                        **experiment_runtime,
                        "status": "unavailable",
                        "blocked_assignments": [
                            {
                                "reason": "repository_error",
                                "error": (
                                    f"{type(exc).__name__}: {exc}"
                                )[:300],
                            }
                        ],
                    }

            risk_genome = dict(
                experiment_runtime.get("effective_genome")
                or base_genome
            )
            experiment_runtime_audit = {
                key: value
                for key, value in experiment_runtime.items()
                if key != "effective_genome"
            }
            experiment_runtime_audit[
                "base_genome_fingerprint"
            ] = canonical_fingerprint(base_genome)
            experiment_runtime_audit[
                "effective_risk_genome_fingerprint"
            ] = canonical_fingerprint(risk_genome)
            applied_experiment_assignment_ids = [
                UUID(str(item["assignment_id"]))
                for item in experiment_runtime.get(
                    "applied_assignments",
                    [],
                )
                if item.get("assignment_id")
            ]

            if experiment_runtime_audit["blocked_assignments"]:
                print(
                    "[colony] paper experiment runtime blocked "
                    f"agent={agent['lineage']} "
                    f"status={experiment_runtime_audit['status']} "
                    f"blocked="
                    f"{len(experiment_runtime_audit['blocked_assignments'])}",
                    flush=True,
                )

            for symbol in settings.market_data_symbol_list:
                price, market_reference = await _latest_market_reference(
                    repository=colony,
                    exchange=exchange,
                    symbol=symbol,
                )
                activation_status = str(
                    agent.get("paper_activation_status") or ""
                ).upper()
                genome = base_genome
                genome_fingerprint = canonical_fingerprint(genome)
                paper_execution_authorized = (
                    execution_role == "champion"
                    and activation_status
                    in {"ACTIVE", "DRAINING", "SUSPENDED"}
                ) or operator_authorized

                decision_as_of = utc_now()
                quant_context = (
                    intelligence_run.get("quant_context") or {}
                )
                symbol_snapshots = (
                    quant_context.get(symbol) or {}
                    if isinstance(quant_context, dict)
                    else {}
                )
                current_regime = classify_point_in_time_regime(
                    symbol_snapshots
                    if isinstance(symbol_snapshots, dict)
                    else {}
                )
                experience_recall = (
                    unavailable_runtime_experience_recall(
                        lineage=str(agent["lineage"]),
                        symbol=symbol,
                        as_of=decision_as_of,
                        reason="postgres_learning_repository_unavailable",
                    )
                )
                if experience_recall_repository is not None:
                    try:
                        recall_rows = await (
                            experience_recall_repository
                            .get_runtime_recall_outcomes(
                                lineage=str(agent["lineage"]),
                                symbol=symbol,
                                before=decision_as_of,
                                limit=DEFAULT_CANDIDATE_LIMIT,
                            )
                        )
                        experience_recall = (
                            build_runtime_experience_recall(
                                recall_rows,
                                lineage=str(agent["lineage"]),
                                symbol=symbol,
                                as_of=decision_as_of,
                                current_strategy_version_id=(
                                    str(agent["strategy_version_id"])
                                    if agent.get("strategy_version_id")
                                    is not None
                                    else None
                                ),
                                current_genome_fingerprint=(
                                    genome_fingerprint
                                ),
                                current_regime=current_regime,
                            )
                        )
                    except LearningAnalysisRepositoryError as exc:
                        experience_recall = (
                            unavailable_runtime_experience_recall(
                                lineage=str(agent["lineage"]),
                                symbol=symbol,
                                as_of=decision_as_of,
                                reason="repository_error",
                            )
                        )
                        print(
                            "[colony] experience recall unavailable "
                            f"agent={agent['lineage']} "
                            f"symbol={symbol} "
                            f"error={type(exc).__name__}: {exc}",
                            flush=True,
                        )

                history_runtime = None
                if (
                    (execution_role == "champion" or operator_authorized)
                    and genome_uses_history_engine(genome)
                ):
                    history_runtime = (
                        await build_paper_feature_history(
                            repository=colony,
                            agent=agent,
                            symbol=symbol,
                            exchange=exchange,
                            intelligence_run=intelligence_run,
                        )
                    )

                if (
                    autonomous is not None
                    and autonomous["status"] != "active"
                ):
                    signal = AgentSignal(
                        action=TradeAction.HOLD,
                        confidence=Decimal("0"),
                        score=Decimal("0"),
                        rationale=(
                            "autonomous trader genome unavailable "
                            f"reason={autonomous.get('reason')}"
                        ),
                        snapshot={"paper_entry_allowed": False},
                    )
                elif (
                    history_runtime is not None
                    and not history_runtime["ok"]
                ):
                    signal = AgentSignal(
                        action=TradeAction.HOLD,
                        confidence=Decimal("0"),
                        score=Decimal("0"),
                        rationale=(
                            "PAPER feature_history "
                            f"blocked={history_runtime['reason']}"
                        ),
                        snapshot={
                            "strategy_type": genome.get(
                                "strategy_type"
                            ),
                            "research_only": True,
                            "paper_execution_authorized": (
                                paper_execution_authorized
                            ),
                            "paper_entry_allowed": False,
                            "paper_feature_history": (
                                history_runtime["audit"]
                            ),
                        },
                    )
                else:
                    signal = evaluate_agent_signal(
                        genome=genome,
                        symbol=symbol,
                        intelligence_run=intelligence_run,
                        paper_execution_authorized=(
                            paper_execution_authorized
                        ),
                        feature_history=(
                            history_runtime[
                                "feature_history"
                            ]
                            if history_runtime is not None
                            else None
                        ),
                        runtime_score_normalization=(
                            settings.paper_score_normalization_policy
                        ),
                        autonomous_trader_authorized=(
                            autonomous is not None
                        ),
                    )
                    if (
                        history_runtime is not None
                        and history_runtime.get("audit")
                        is not None
                    ):
                        signal = AgentSignal(
                            action=signal.action,
                            confidence=signal.confidence,
                            score=signal.score,
                            rationale=signal.rationale,
                            snapshot={
                                **signal.snapshot,
                                "paper_feature_history": (
                                    history_runtime["audit"]
                                ),
                            },
                        )
                extra_snapshot: dict[str, Any] = {
                    "runtime_experience_recall": experience_recall,
                }
                if autonomous is not None:
                    extra_snapshot["autonomous_trader"] = (
                        _autonomous_snapshot(autonomous)
                    )
                if (
                    get_strategy_definition(genome).strategy_type
                    == WEIGHTED_SIGNAL_V1.strategy_type
                ):
                    # Observational: attached after the decision.
                    extra_snapshot["knowledge_recommendations"] = (
                        recommendations_snapshot(
                            agent_genome=genome,
                            evidence=knowledge_evidence,
                            unavailable_reason=knowledge_unavailable,
                        )
                    )
                signal = AgentSignal(
                    action=signal.action,
                    confidence=signal.confidence,
                    score=signal.score,
                    rationale=signal.rationale,
                    snapshot={**signal.snapshot, **extra_snapshot},
                )
                signal = _apply_champion_activation_gate(
                    agent=agent,
                    signal=signal,
                )
                signal = _apply_strategy_version_gate(
                    agent=agent,
                    signal=signal,
                    enabled=bool(
                        getattr(settings, "paper_strategy_version_required", False)
                    ),
                    autonomous_trader=autonomous is not None,
                )
                colony_risk = initial_colony_risk
                if (
                    colony_risk_enabled
                    and signal.action == TradeAction.BUY
                ):
                    colony_risk = await _colony_risk_snapshot(
                        repository=colony,
                        settings=settings,
                        exchange=exchange,
                        derived_caps=derived_caps,
                    )
                context, position = await _risk_context(
                    repository=colony,
                    agent=agent,
                    symbol=symbol,
                    price=price,
                    exchange=exchange,
                    market_reference=market_reference,
                    entry_market_reference_max_age_seconds=(
                        settings.entry_market_reference_max_age_seconds
                    ),
                    event_risk=_d(
                        signal.snapshot.get("event_risk"),
                    ),
                    critic_risk_level=str(
                        signal.snapshot.get("critic_risk_level")
                        or "low"
                    ),
                    # The shared AI budget pause stops shared AI calls; it
                    # is not a risk input for the autonomous trader, who
                    # uses no shared AI output.
                    critic_block_entry=(
                        bool(
                            signal.snapshot.get("critic_block_entry")
                        )
                        or (ai_budget_paused and autonomous is None)
                    ),
                    colony_risk=colony_risk,
                    genome_override=risk_genome,
                )
                if (
                    autonomous is not None
                    and autonomous["status"] == "active"
                ):
                    context = replace(
                        context,
                        autonomous_trader=True,
                        autonomous_risk_multiplier=(
                            autonomous["risk_multiplier"]
                        ),
                        autonomous_risk_adaptation=(
                            autonomous["risk_adaptation"]
                        ),
                    )
                context = _with_entry_risk_plan(
                    context=context,
                    action=signal.action,
                    price=price,
                    symbol_snapshots=symbol_snapshots,
                )
                approval = evaluate_risk(
                    action=signal.action,
                    confidence=signal.confidence,
                    context=context,
                    fee_bps=paper_spot_fee_bps(settings),
                    slippage_bps=_d(
                        getattr(settings, "paper_slippage_bps", 0)
                    ),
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
                        "runtime_decision_context": agent_decision_context,
                        "paper_experiment_runtime": (
                            experiment_runtime_audit
                        ),
                        # Agent #1 records her active autonomous genome; her
                        # seed strategy version does not describe it.
                        "agent_genome": genome,
                        "strategy_identity": {
                            "strategy_version_id": (
                                str(agent["strategy_version_id"])
                                if agent.get("strategy_version_id")
                                is not None
                                and autonomous is None
                                else None
                            ),
                            "genome_fingerprint": canonical_fingerprint(
                                genome
                            ),
                        },
                    },
                    intelligence_run_id=agent_run_id,
                    market_snapshot={
                        **market_reference,
                        "position_quantity": (
                            str(position["quantity"])
                            if position
                            else "0"
                        ),
                    },
                )
                if paper_experiments is not None:
                    try:
                        exposure_count = (
                            await paper_experiments.record_decision_exposures(
                                agent_id=agent["id"],
                                decision_id=decision_id,
                                context_snapshot={
                                    "symbol": symbol,
                                    "requested_action": signal.action.value,
                                    "strategy_score": str(signal.score),
                                    "strategy_version_id": (
                                        str(agent["strategy_version_id"])
                                        if agent.get("strategy_version_id")
                                        is not None
                                        else None
                                    ),
                                    "paper_experiment_runtime": (
                                        experiment_runtime_audit
                                    ),
                                },
                                assignment_ids=(
                                    applied_experiment_assignment_ids
                                ),
                            )
                        )
                        if exposure_count:
                            print(
                                "[colony] paper experiment exposure "
                                f"agent={agent['lineage']} "
                                f"decision_id={decision_id} "
                                f"count={exposure_count}",
                                flush=True,
                            )
                    except PaperExperimentRepositoryError as exc:
                        print(
                            "[colony] paper experiment exposure unavailable "
                            f"agent={agent['lineage']} "
                            f"error={type(exc).__name__}: {exc}",
                            flush=True,
                        )

                history_audit = signal.snapshot.get(
                    "paper_feature_history"
                )
                if (
                    isinstance(history_audit, dict)
                    and history_audit.get("status") == "ready"
                ):
                    await colony.save_feature_history_audit(
                        decision_id=decision_id,
                        audit=history_audit,
                    )

                await colony.save_risk_evaluation(
                    decision_id=decision_id,
                    agent_id=agent["id"],
                    symbol=symbol,
                    approval=approval,
                    snapshot={
                        "net_equity_usd": str(
                            context.net_equity_usd
                        ),
                        "cash_balance_usd": str(
                            context.cash_balance_usd
                        ),
                        "position_quantity": str(
                            context.position_quantity
                        ),
                        "event_risk": str(context.event_risk),
                        "critic_risk_level": (
                            context.critic_risk_level
                        ),
                        "critic_block_entry": (
                            context.critic_block_entry
                        ),
                        "critic_high_risk_size_multiplier": str(
                            context.critic_high_risk_size_multiplier
                        ),
                        "market_reference_source": (
                            context.market_reference_source
                        ),
                        "market_reference_age_seconds": (
                            str(context.market_reference_age_seconds)
                            if context.market_reference_age_seconds is not None
                            else None
                        ),
                        "entry_market_reference_max_age_seconds": str(
                            context.entry_market_reference_max_age_seconds
                        ),
                        "ai_budget_paused": ai_budget_paused,
                        "paper_experiment_runtime": (
                            experiment_runtime_audit
                        ),
                        "colony_starting_net_equity_usd": str(
                            context.colony_starting_net_equity_usd
                        ),
                        "colony_current_net_equity_usd": str(
                            context.colony_current_net_equity_usd
                        ),
                        "colony_total_exposure_usd": str(
                            context.colony_total_exposure_usd
                        ),
                        "correlated_exposure_context": (
                            context.correlated_exposure_context
                        ),
                        "colony_max_daily_loss_pct": str(
                            context.colony_max_daily_loss_pct
                        ),
                        "colony_max_total_exposure_pct": str(
                            context.colony_max_total_exposure_pct
                        ),
                    },
                )

                if signal.action == TradeAction.HOLD:
                    holds += 1
                    continue
                if not approval.approved:
                    rejected += 1
                    continue
                if await _execute_approved(
                    repository=colony,
                    agent=agent,
                    symbol=symbol,
                    price=price,
                    decision_id=decision_id,
                    approval=approval,
                    market_reference=market_reference,
                ):
                    trades += 1

            await colony.refresh_agent_equity(
                agent=agent,
                exchange=exchange,
            )
            if not _lifecycle_processing_allowed(agent):
                # DRAINING/SUSPENDED Champions keep exit authority but must
                # not reproduce while new-entry authority is unavailable.
                lifecycle_result = "champion_activation_managed"
            else:
                lifecycle_result = await _process_lifecycle(
                    repository=colony,
                    agent=agent,
                    exchange=exchange,
                    settings=settings,
                )
                if lifecycle_result == "dead":
                    deaths += 1
                elif lifecycle_result.startswith("reproduced:"):
                    births += 1

            await colony.complete_cycle(
                agent_id=agent["id"],
                decision_context_fingerprint=(
                    agent_decision_context[
                        "decision_context_fingerprint"
                    ]
                ),
            )
            processed += 1
        except Exception as exc:
            await colony.fail_cycle(
                agent_id=agent["id"],
                decision_context_fingerprint=(
                    agent_decision_context[
                        "decision_context_fingerprint"
                    ]
                ),
                error=f"{type(exc).__name__}: {exc}",
            )
            print(
                "[colony] agent cycle failed "
                f"agent={agent['lineage']} "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    final_colony_risk = (
        await _colony_risk_snapshot(
            repository=colony,
            settings=settings,
            exchange=exchange,
        )
        if colony_risk_enabled
        else initial_colony_risk
    )

    print(
        "[colony] completed "
        f"run_id={run_id} agents={processed} "
        f"trades={trades} holds={holds} "
        f"rejected={rejected} "
        f"protective_exits={protective_closed} "
        f"deaths={deaths} births={births} "
        f"ai_budget_paused={ai_budget_paused} "
        f"colony_daily_loss_pct={final_colony_risk['daily_loss_pct']:.6f} "
        f"colony_exposure_pct={final_colony_risk['exposure_pct']:.6f} "
        f"shared_ai_cost_usd={shared_cost}",
        flush=True,
    )


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[colony] started "
        f"poll_seconds={settings.colony_poll_seconds}",
        flush=True,
    )
    while True:
        started = time.monotonic()
        try:
            await run_once()
        except Exception as exc:
            print(
                "[colony] cycle failed "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )
        elapsed = time.monotonic() - started
        await asyncio.sleep(
            max(
                1.0,
                settings.colony_poll_seconds - elapsed,
            )
        )


if __name__ == "__main__":
    asyncio.run(run_forever())
