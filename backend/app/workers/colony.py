import asyncio
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.config import get_settings
from app.domain.models import ExecutionMode, PaperOrderRequest, TradeAction
from app.services.agent_strategy import (
    SEED_AGENT_GENOMES,
    evaluate_agent_signal,
)
from app.services.repository_factory import (
    create_colony_repository,
    create_intelligence_repository,
)
from app.services.lifecycle import lifecycle_state, mutate_genome
from app.services.paper import execute_paper_order
from app.services.risk import RiskContext, evaluate_risk


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _position_values(
    position: dict[str, Any] | None,
) -> tuple[Decimal, Decimal]:
    if not position:
        return Decimal("0"), Decimal("0")
    return (
        _d(position.get("quantity")),
        _d(position.get("average_entry_price_usd")),
    )


async def _colony_risk_snapshot(
    *,
    repository: Any,
    settings,
    exchange: str,
) -> dict[str, Decimal]:
    max_daily_loss = _d(settings.colony_max_daily_loss_pct)
    max_exposure = _d(settings.colony_max_total_exposure_pct)
    if max_daily_loss <= 0 and max_exposure <= 0:
        return {
            "starting_net_equity_usd": Decimal("0"),
            "current_net_equity_usd": Decimal("0"),
            "total_exposure_usd": Decimal("0"),
            "daily_loss_usd": Decimal("0"),
            "daily_loss_pct": Decimal("0"),
            "exposure_pct": Decimal("0"),
            "max_daily_loss_pct": Decimal("0"),
            "max_total_exposure_pct": Decimal("0"),
        }

    risk_date = datetime.now(timezone.utc).date()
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
    if max_exposure > 0:
        exposure = await repository.get_colony_total_exposure_usd(
            exchange=exchange,
        )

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
        "daily_loss_usd": daily_loss,
        "daily_loss_pct": daily_loss_pct,
        "exposure_pct": exposure_pct,
        "max_daily_loss_pct": max_daily_loss,
        "max_total_exposure_pct": max_exposure,
    }


async def _risk_context(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    price: Decimal,
    event_risk: Decimal = Decimal("0"),
    critic_risk_level: str = "low",
    critic_block_entry: bool = False,
    colony_risk: dict[str, Decimal] | None = None,
) -> tuple[RiskContext, dict[str, Any] | None]:
    account = await repository.get_account(agent["id"])
    position = await repository.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    quantity, _ = _position_values(position)
    last_trade = await repository.get_last_trade_at(
        agent["id"]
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
            cash_balance_usd=_d(
                account["cash_balance_usd"]
            ),
            position_quantity=quantity,
            market_price_usd=price,
            last_trade_at=last_trade,
            genome=agent.get("genome") or {},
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
            colony_max_daily_loss_pct=_d(
                (colony_risk or {}).get("max_daily_loss_pct")
            ),
            colony_max_total_exposure_pct=_d(
                (colony_risk or {}).get("max_total_exposure_pct")
            ),
        ),
        position,
    )


async def _execute_approved(
    *,
    repository: Any,
    agent: dict[str, Any],
    symbol: str,
    price: Decimal,
    decision_id,
    approval,
) -> bool:
    if not approval.approved or not approval.approved_action:
        return False

    account = await repository.get_account(agent["id"])
    position = await repository.get_position(
        agent_id=agent["id"],
        symbol=symbol,
    )
    quantity, average_entry = _position_values(position)

    fill = execute_paper_order(
        PaperOrderRequest(
            agent_id=agent["id"],
            symbol=symbol,
            action=approval.approved_action,
            market_price_usd=price,
            notional_usd=approval.approved_notional_usd,
            cash_balance_usd=_d(
                account["cash_balance_usd"]
            ),
            position_quantity=quantity,
            average_entry_price_usd=average_entry,
            fee_bps=_d(
                get_settings().paper_fee_bps
            ),
            slippage_bps=_d(
                get_settings().paper_slippage_bps
            ),
            trading_style=str(
                agent["trading_style"]
            ),
        )
    )
    if not fill.filled:
        return False

    await repository.apply_fill(
        decision_id=decision_id,
        agent=agent,
        fill=fill,
        approval=approval,
    )
    return True


async def _process_protective_exits(
    *,
    repository: Any,
    agents: list[dict[str, Any]],
    exchange: str,
) -> int:
    closed = 0
    now = datetime.now(timezone.utc)

    for agent in agents:
        for position in await repository.get_open_positions(
            agent["id"]
        ):
            symbol = str(position["symbol"])
            price = await repository.get_latest_market_price(
                exchange=exchange,
                symbol=symbol,
            )
            stop = (
                _d(position["stop_loss_price_usd"])
                if position.get("stop_loss_price_usd")
                else None
            )
            take = (
                _d(position["take_profit_price_usd"])
                if position.get("take_profit_price_usd")
                else None
            )
            max_exit_at = datetime.fromisoformat(
                str(position["max_exit_at"]).replace(
                    "Z",
                    "+00:00",
                )
            )

            reason: str | None = None
            if stop is not None and price <= stop:
                reason = "stop_loss_exit"
            elif take is not None and price >= take:
                reason = "take_profit_exit"
            elif now >= max_exit_at:
                reason = "maximum_holding_time_exit"

            if reason is None:
                continue

            context, _ = await _risk_context(
                repository=repository,
                agent=agent,
                symbol=symbol,
                price=price,
            )
            confidence = Decimal("1")
            approval = evaluate_risk(
                action=TradeAction.CLOSE,
                confidence=confidence,
                context=context,
                fee_bps=_d(get_settings().paper_fee_bps),
                forced_exit_reason=reason,
                now=now,
            )
            decision_id = await repository.save_decision(
                agent_id=agent["id"],
                symbol=symbol,
                action=TradeAction.CLOSE,
                confidence=confidence,
                rationale=reason,
                strategy_score=Decimal("0"),
                strategy_snapshot={
                    "forced_exit": reason,
                },
                intelligence_run_id=None,
                market_snapshot={
                    "price_usd": str(price),
                    "source": exchange,
                },
            )
            await repository.save_risk_evaluation(
                decision_id=decision_id,
                agent_id=agent["id"],
                symbol=symbol,
                approval=approval,
                snapshot={
                    "forced_exit": reason,
                },
            )
            if await _execute_approved(
                repository=repository,
                agent=agent,
                symbol=symbol,
                price=price,
                decision_id=decision_id,
                approval=approval,
            ):
                closed += 1
                await repository.refresh_agent_equity(
                    agent=agent,
                    exchange=exchange,
                )

    return closed


async def _process_lifecycle(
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
        for position in await repository.get_open_positions(
            refreshed["id"]
        ):
            symbol = str(position["symbol"])
            price = await repository.get_latest_market_price(
                exchange=exchange,
                symbol=symbol,
            )
            context, _ = await _risk_context(
                repository=repository,
                agent=refreshed,
                symbol=symbol,
                price=price,
            )
            approval = evaluate_risk(
                action=TradeAction.CLOSE,
                confidence=Decimal("1"),
                context=context,
                fee_bps=_d(settings.paper_fee_bps),
                forced_exit_reason="lifecycle_death_exit",
            )
            decision_id = await repository.save_decision(
                agent_id=refreshed["id"],
                symbol=symbol,
                action=TradeAction.CLOSE,
                confidence=Decimal("1"),
                rationale="lifecycle_death_exit",
                strategy_score=Decimal("0"),
                strategy_snapshot={
                    "forced_exit": "lifecycle_death_exit",
                },
                intelligence_run_id=None,
                market_snapshot={
                    "price_usd": str(price),
                    "source": exchange,
                },
            )
            await repository.save_risk_evaluation(
                decision_id=decision_id,
                agent_id=refreshed["id"],
                symbol=symbol,
                approval=approval,
                snapshot={
                    "forced_exit": "lifecycle_death_exit",
                },
            )
            await _execute_approved(
                repository=repository,
                agent=refreshed,
                symbol=symbol,
                price=price,
                decision_id=decision_id,
                approval=approval,
            )

        await repository.refresh_agent_equity(
            agent=refreshed,
            exchange=exchange,
        )
        await repository.mark_agent_dead(
            agent_id=refreshed["id"],
        )
        return "dead"

    if state == "reproduce":
        account = await repository.get_account(refreshed["id"])
        birth_capital = _d(refreshed["birth_capital_usd"])
        if _d(account["cash_balance_usd"]) < birth_capital:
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


async def run_once() -> None:
    settings = get_settings()
    if settings.execution_mode != ExecutionMode.PAPER:
        raise RuntimeError(
            "Autonomous colony worker requires EXECUTION_MODE=paper"
        )
    colony = create_colony_repository(settings)
    intelligence = create_intelligence_repository(settings)

    agents = await colony.ensure_seed_agents(
        seed_genomes=SEED_AGENT_GENOMES,
        birth_capital_usd=Decimal(
            str(settings.agent_birth_capital_usd)
        ),
        day_max_hold_minutes=settings.day_max_hold_minutes,
        swing_max_hold_minutes=settings.swing_max_hold_minutes,
    )
    exchange = settings.market_data_provider.lower()

    protective_closed = await _process_protective_exits(
        repository=colony,
        agents=agents,
        exchange=exchange,
    )

    colony_risk_enabled = (
        settings.colony_max_daily_loss_pct > 0
        or settings.colony_max_total_exposure_pct > 0
    )
    if colony_risk_enabled:
        for agent in agents:
            await colony.refresh_agent_equity(
                agent=agent,
                exchange=exchange,
            )
        agents = await colony.get_active_agents()
    initial_colony_risk = await _colony_risk_snapshot(
        repository=colony,
        settings=settings,
        exchange=exchange,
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

    intelligence_run = (
        await intelligence.get_latest_completed_run()
    )
    if intelligence_run is None:
        print(
            "[colony] no completed intelligence run",
            flush=True,
        )
        return

    run_id = str(intelligence_run["id"])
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
        claimed = await colony.claim_cycle(
            agent_id=agent["id"],
            intelligence_run_id=run_id,
            allocated_ai_cost_usd=allocated_cost,
        )
        if not claimed:
            continue

        try:
            await colony.allocate_ai_cost(
                agent_id=agent["id"],
                amount_usd=allocated_cost,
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

            for symbol in settings.market_data_symbol_list:
                price = await colony.get_latest_market_price(
                    exchange=exchange,
                    symbol=symbol,
                )
                signal = evaluate_agent_signal(
                    genome=agent.get("genome") or {},
                    symbol=symbol,
                    intelligence_run=intelligence_run,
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
                    )
                context, position = await _risk_context(
                    repository=colony,
                    agent=agent,
                    symbol=symbol,
                    price=price,
                    event_risk=_d(
                        signal.snapshot.get("event_risk"),
                    ),
                    critic_risk_level=str(
                        signal.snapshot.get("critic_risk_level")
                        or "low"
                    ),
                    critic_block_entry=(
                        bool(
                            signal.snapshot.get("critic_block_entry")
                        )
                        or ai_budget_paused
                    ),
                    colony_risk=colony_risk,
                )
                approval = evaluate_risk(
                    action=signal.action,
                    confidence=signal.confidence,
                    context=context,
                    fee_bps=_d(settings.paper_fee_bps),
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
                        "agent_genome": agent.get("genome") or {},
                    },
                    intelligence_run_id=run_id,
                    market_snapshot={
                        "price_usd": str(price),
                        "source": exchange,
                        "position_quantity": (
                            str(position["quantity"])
                            if position
                            else "0"
                        ),
                    },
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
                        "ai_budget_paused": ai_budget_paused,
                        "colony_starting_net_equity_usd": str(
                            context.colony_starting_net_equity_usd
                        ),
                        "colony_current_net_equity_usd": str(
                            context.colony_current_net_equity_usd
                        ),
                        "colony_total_exposure_usd": str(
                            context.colony_total_exposure_usd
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
                ):
                    trades += 1

            await colony.refresh_agent_equity(
                agent=agent,
                exchange=exchange,
            )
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
                intelligence_run_id=run_id,
            )
            processed += 1
        except Exception as exc:
            await colony.fail_cycle(
                agent_id=agent["id"],
                intelligence_run_id=run_id,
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
