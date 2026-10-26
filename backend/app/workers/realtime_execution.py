from __future__ import annotations

import asyncio
import time
from decimal import Decimal
from typing import Any

from app.config import get_settings
from app.domain.models import ExecutionMode
from app.services.market_data.adapter import (
    MarketDataAdapter,
    MarketDataAdapterError,
    RealtimeTicker,
    create_market_data_adapter,
)
from app.services.execution_context import (
    assert_spot_venue_preflight,
    build_spot_execution_context,
)
from app.services.paper_protective_execution import (
    attach_research_partial_exit_state,
    execute_paper_protective_exit,
    protective_exit_reason,
    research_partial_exit_reached,
)
from app.services.repository_factory import (
    create_colony_repository,
    create_market_data_repository,
)


class RealtimePaperExecutionWorker:
    def __init__(
        self,
        *,
        settings: Any,
        market_repository: Any,
        colony_repository: Any,
        market_data_adapter: MarketDataAdapter | None = None,
    ) -> None:
        self.settings = settings
        self.market_repository = market_repository
        self.colony_repository = colony_repository
        self.market_data_adapter = market_data_adapter
        self._last_persisted: dict[str, float] = {}
        self._last_position_refresh: dict[str, float] = {}
        self._positions: dict[str, list[dict[str, Any]]] = {}

    async def _persist_if_due(
        self,
        ticker: RealtimeTicker,
        monotonic_now: float,
    ) -> int | None:
        last = self._last_persisted.get(ticker.symbol)
        if (
            last is not None
            and monotonic_now - last
            < self.settings.realtime_price_persist_seconds
        ):
            return None
        observation_id = (
            await self.market_repository.upsert_realtime_price(
                ticker.as_record()
            )
        )
        self._last_persisted[ticker.symbol] = monotonic_now
        return (
            int(observation_id)
            if observation_id is not None
            else None
        )

    async def _positions_for_symbol(
        self,
        *,
        symbol: str,
        monotonic_now: float,
    ) -> list[dict[str, Any]]:
        last = self._last_position_refresh.get(symbol)
        if (
            last is None
            or monotonic_now - last
            >= self.settings.realtime_position_refresh_seconds
        ):
            self._positions[symbol] = (
                await attach_research_partial_exit_state(
                    repository=self.colony_repository,
                    positions=(
                        await self.colony_repository.get_realtime_open_positions(
                            symbol=symbol,
                        )
                    ),
                    settings=self.settings,
                )
            )
            self._last_position_refresh[symbol] = monotonic_now
        return self._positions.get(symbol, [])

    async def handle_ticker(self, ticker: RealtimeTicker) -> int:
        monotonic_now = time.monotonic()
        market_observation_id = await self._persist_if_due(
            ticker,
            monotonic_now,
        )

        positions = await self._positions_for_symbol(
            symbol=ticker.symbol,
            monotonic_now=monotonic_now,
        )
        if not positions:
            return 0

        # Native USDC observations are persisted unchanged. PAPER exits
        # must use USD-normalized bid/ask with a verified FX reference.
        if ticker.exchange == "okx":
            market_reference = (
                await self.colony_repository.normalize_paper_market_reference(
                    exchange=ticker.exchange,
                    symbol=ticker.symbol,
                    reference={
                        "last_price": ticker.last_price,
                        "bid_price": ticker.bid_price,
                        "ask_price": ticker.ask_price,
                        "observed_at": ticker.observed_at,
                        "source": ticker.source,
                    },
                )
            )
        else:
            market_reference = {
                "last_price": ticker.last_price,
                "bid_price": ticker.bid_price,
                "ask_price": ticker.ask_price,
                "observed_at": ticker.observed_at,
                "source": ticker.source,
            }

        # PAPER models a long-position market exit. The provider's best
        # bid is the executable side, so trigger and execution reference
        # use bid before the existing PAPER slippage model is applied.
        trigger_price = Decimal(str(market_reference["bid_price"]))
        execution_price = trigger_price
        closed_agent_ids: set[str] = set()

        for row in list(positions):
            if protective_exit_reason(
                position=row,
                trigger_price=trigger_price,
                now=ticker.observed_at,
            ) is None and not research_partial_exit_reached(
                position=row,
                trigger_price=trigger_price,
            ):
                continue

            if market_observation_id is None:
                persisted_id = (
                    await self.market_repository.upsert_realtime_price(
                        ticker.as_record()
                    )
                )
                self._last_persisted[ticker.symbol] = monotonic_now
                market_observation_id = (
                    int(persisted_id)
                    if persisted_id is not None
                    else None
                )

            execution_reference = {
                **market_reference,
                "price_usd": str(market_reference["last_price"]),
                "bid_price_usd": str(market_reference["bid_price"]),
                "ask_price_usd": str(market_reference["ask_price"]),
                "observed_at": ticker.observed_at.isoformat(),
                "source": ticker.source,
            }
            if market_observation_id is not None:
                execution_reference["market_observation_id"] = (
                    market_observation_id
                )
            # The venue identity of this ticker, built from the same
            # reference that triggers and prices the exit; the execution
            # venue refuses the order if it does not match.
            execution_context = build_spot_execution_context(
                venue=ticker.exchange,
                symbol=ticker.symbol,
                reference={
                    **market_reference,
                    "source": ticker.source,
                    "observed_at": ticker.observed_at,
                    "market_observation_id": market_observation_id,
                },
            )
            execution_reference["execution_context"] = (
                execution_context.to_snapshot()
            )

            if await execute_paper_protective_exit(
                repository=self.colony_repository,
                agent=row,
                position=row,
                exchange=ticker.exchange,
                trigger_price=trigger_price,
                execution_price=execution_price,
                settings=self.settings,
                now=ticker.observed_at,
                source=ticker.source,
                market_reference=execution_reference,
                execution_context=execution_context,
            ):
                closed_agent_ids.add(str(row["agent_id"]))

        if closed_agent_ids:
            self._positions[ticker.symbol] = [
                row
                for row in positions
                if str(row["agent_id"]) not in closed_agent_ids
            ]
            self._last_position_refresh[ticker.symbol] = 0.0

        return len(closed_agent_ids)


async def run_connection(
    worker: RealtimePaperExecutionWorker,
) -> None:
    settings = worker.settings
    adapter = worker.market_data_adapter
    if adapter is None:
        raise MarketDataAdapterError(
            "Realtime execution requires a market-data adapter"
        )
    async for ticker in adapter.stream_tickers(
        symbols=settings.market_data_symbol_list,
    ):
        closed = await worker.handle_ticker(ticker)
        if closed:
            print(
                "[realtime-execution] protective_exit "
                f"symbol={ticker.symbol} "
                f"bid={ticker.bid_price} closed={closed}",
                flush=True,
            )


async def run_forever() -> None:
    settings = get_settings()
    if not settings.realtime_execution_enabled:
        raise RuntimeError(
            "Realtime execution worker requires "
            "REALTIME_EXECUTION_ENABLED=true"
        )
    if settings.database_backend != "postgres":
        raise RuntimeError(
            "Realtime execution worker requires PostgreSQL"
        )
    if settings.execution_mode != ExecutionMode.PAPER:
        raise RuntimeError(
            "Realtime execution v1 currently supports PAPER only; "
            "LIVE order execution remains locked"
        )

    market_data_adapter = create_market_data_adapter(settings)
    colony_repository = create_colony_repository(settings)
    # Both directions: no open SPOT position the active venue cannot price
    # (the OKX direction keeps its cutover guard).
    await assert_spot_venue_preflight(
        colony_repository, settings.market_data_provider
    )
    worker = RealtimePaperExecutionWorker(
        settings=settings,
        market_repository=create_market_data_repository(settings),
        colony_repository=colony_repository,
        market_data_adapter=market_data_adapter,
    )

    print(
        "[realtime-execution] started "
        f"provider={market_data_adapter.provider} "
        f"symbols={','.join(settings.market_data_symbol_list)} "
        f"persist_seconds={settings.realtime_price_persist_seconds} "
        f"position_refresh_seconds="
        f"{settings.realtime_position_refresh_seconds}",
        flush=True,
    )

    backoff_seconds = 1.0
    while True:
        try:
            await run_connection(worker)
            backoff_seconds = 1.0
        except asyncio.CancelledError:
            raise
        except (MarketDataAdapterError, OSError, RuntimeError) as exc:
            print(
                "[realtime-execution] reconnect "
                f"error={type(exc).__name__}: {exc} "
                f"backoff_seconds={backoff_seconds:.1f}",
                flush=True,
            )
        except Exception as exc:
            print(
                "[realtime-execution] unexpected_error "
                f"error={type(exc).__name__}: {exc} "
                f"backoff_seconds={backoff_seconds:.1f}",
                flush=True,
            )

        await asyncio.sleep(backoff_seconds)
        backoff_seconds = min(backoff_seconds * 2, 30.0)


if __name__ == "__main__":
    asyncio.run(run_forever())
