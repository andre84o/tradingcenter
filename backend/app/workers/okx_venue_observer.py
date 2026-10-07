from __future__ import annotations

import asyncio
import time
from typing import Any, Callable

from app.config import get_settings
from app.services.market_data.okx_websocket import (
    OKXBookObservation,
    OKXVenueObserverError,
    stream_okx_book_observations,
)
from app.services.venue_observer_repository import (
    PostgresVenueObserverRepository,
)


class OKXVenueObserverWorker:
    def __init__(
        self,
        *,
        settings: Any,
        repository: PostgresVenueObserverRepository,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.settings = settings
        self.repository = repository
        self.clock = clock
        self._last_persisted: dict[str, float] = {}

    async def handle_observation(
        self,
        observation: OKXBookObservation,
    ) -> bool:
        now = self.clock()
        last = self._last_persisted.get(
            observation.instrument_id
        )
        if (
            last is not None
            and now - last
            < self.settings.okx_venue_observer_persist_seconds
        ):
            return False

        await self.repository.save_observation(
            observation.as_record()
        )
        self._last_persisted[
            observation.instrument_id
        ] = now
        return True


async def run_connection(
    worker: OKXVenueObserverWorker,
) -> None:
    settings = worker.settings

    async for observation in stream_okx_book_observations(
        url=settings.okx_websocket_url,
        instrument_ids=(
            settings.okx_venue_observer_instrument_list
        ),
    ):
        saved = await worker.handle_observation(
            observation
        )
        if saved:
            record = observation.as_record()
            print(
                "[okx-venue-observer] sample "
                f"instrument={observation.instrument_id} "
                f"spread_bps={record['spread_bps']:.6f} "
                f"bid_depth_quote={observation.bid_depth_quote:.2f} "
                f"ask_depth_quote={observation.ask_depth_quote:.2f}",
                flush=True,
            )


async def run_forever() -> None:
    settings = get_settings()

    if not settings.okx_venue_observer_enabled:
        raise RuntimeError(
            "OKX venue observer requires "
            "OKX_VENUE_OBSERVER_ENABLED=true"
        )
    if settings.database_backend != "postgres":
        raise RuntimeError(
            "OKX venue observer requires PostgreSQL"
        )

    repository = PostgresVenueObserverRepository(
        database_url=settings.database_url
    )
    worker = OKXVenueObserverWorker(
        settings=settings,
        repository=repository,
    )

    print(
        "[okx-venue-observer] started "
        f"instruments="
        f"{','.join(settings.okx_venue_observer_instrument_list)} "
        f"url={settings.okx_websocket_url} "
        f"persist_seconds="
        f"{settings.okx_venue_observer_persist_seconds} "
        "execution_authority=false",
        flush=True,
    )

    backoff_seconds = 1.0

    while True:
        try:
            await run_connection(worker)
            backoff_seconds = 1.0
        except asyncio.CancelledError:
            raise
        except (
            OKXVenueObserverError,
            OSError,
            RuntimeError,
        ) as exc:
            print(
                "[okx-venue-observer] reconnect "
                f"error={type(exc).__name__}: {exc} "
                f"backoff_seconds={backoff_seconds:.1f}",
                flush=True,
            )
        except Exception as exc:
            print(
                "[okx-venue-observer] unexpected_error "
                f"error={type(exc).__name__}: {exc} "
                f"backoff_seconds={backoff_seconds:.1f}",
                flush=True,
            )

        await asyncio.sleep(backoff_seconds)
        backoff_seconds = min(
            backoff_seconds * 2,
            30.0,
        )


if __name__ == "__main__":
    asyncio.run(run_forever())
