from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from decimal import Decimal
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.execution_impact_calibration import (
    DepthImpactEstimate,
    estimate_depth_impact,
    implied_slippage_bps,
    summarize_impact_estimates,
)


def _json_default(value: Any) -> str:
    if isinstance(value, (Decimal, datetime)):
        return str(value)
    raise TypeError(
        f"Object of type {type(value).__name__} is not JSON serializable"
    )


async def _load_samples(
    *,
    database_url: str,
    source_exchange: str,
    limit: int,
    source_max_age_seconds: int,
    okx_max_age_seconds: int,
) -> list[dict[str, Any]]:
    conn = await AsyncConnection.connect(
        database_url,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select
                  ef.id as fill_id,
                  eo.symbol,
                  eo.side,
                  ef.quantity,
                  ef.fill_price_usd,
                  ef.slippage_cost_usd,
                  ef.filled_at,
                  source_book.observed_at as source_observed_at,
                  source_book.bids as source_bids,
                  source_book.asks as source_asks,
                  okx.observed_at as okx_observed_at,
                  okx.instrument_id as okx_instrument_id,
                  okx.quote_asset as okx_quote_asset,
                  okx.bids as okx_bids,
                  okx.asks as okx_asks
                from public.execution_fills ef
                join public.execution_orders eo
                  on eo.id = ef.order_id
                left join lateral (
                  select
                    m.observed_at,
                    m.bids,
                    m.asks
                  from public.market_order_book_snapshots m
                  where m.exchange = %s
                    and m.symbol = eo.symbol
                    and m.observed_at <= ef.filled_at
                    and m.observed_at >= (
                      ef.filled_at
                      - (%s * interval '1 second')
                    )
                  order by m.observed_at desc
                  limit 1
                ) source_book on true
                left join lateral (
                  select
                    v.observed_at,
                    v.instrument_id,
                    v.quote_asset,
                    v.bids,
                    v.asks
                  from public.venue_market_observations v
                  where v.venue = 'okx'
                    and v.base_asset = split_part(eo.symbol, '/', 1)
                    and v.quote_asset in ('USD', 'USDT')
                    and v.observed_at <= ef.filled_at
                    and v.observed_at >= (
                      ef.filled_at
                      - (%s * interval '1 second')
                    )
                  order by v.observed_at desc
                  limit 1
                ) okx on true
                where eo.execution_mode = 'paper'
                  and eo.simulated is true
                  -- P6: a SPOT book calibration; futures fills are priced
                  -- from the OKX futures book.
                  and ef.market_type = 'SPOT'
                order by ef.filled_at desc, ef.id desc
                limit %s
                """,
                (
                    source_exchange,
                    source_max_age_seconds,
                    okx_max_age_seconds,
                    limit,
                ),
            )
            return list(await cur.fetchall())
    finally:
        await conn.close()


def _age_seconds(
    *,
    fill_at: datetime,
    observed_at: datetime | None,
) -> float | None:
    if observed_at is None:
        return None
    return max(
        0.0,
        (fill_at - observed_at).total_seconds(),
    )


async def run(
    *,
    limit: int,
    source_max_age_seconds: int,
    okx_max_age_seconds: int,
) -> dict[str, Any]:
    settings = get_settings()
    if settings.database_backend != "postgres":
        raise RuntimeError(
            "Execution impact calibration requires PostgreSQL"
        )

    source_exchange = settings.market_data_provider
    samples = await _load_samples(
        database_url=settings.database_url,
        source_exchange=source_exchange,
        limit=limit,
        source_max_age_seconds=source_max_age_seconds,
        okx_max_age_seconds=okx_max_age_seconds,
    )

    source_estimates: list[DepthImpactEstimate] = []
    okx_estimates: list[DepthImpactEstimate] = []
    rows: list[dict[str, Any]] = []

    for sample in samples:
        quantity = sample["quantity"]
        side = str(sample["side"])
        filled_at = sample["filled_at"]
        row: dict[str, Any] = {
            "fill_id": str(sample["fill_id"]),
            "symbol": sample["symbol"],
            "side": side,
            "quantity": quantity,
            "filled_at": filled_at,
            "actual_paper_slippage_bps": implied_slippage_bps(
                side=side,
                fill_price=sample["fill_price_usd"],
                quantity=quantity,
                slippage_cost=sample["slippage_cost_usd"],
            ),
            "source_order_book": None,
            "okx_books5": None,
        }

        if sample.get("source_observed_at") is not None:
            estimate = estimate_depth_impact(
                side=side,
                quantity=quantity,
                bids=sample.get("source_bids") or [],
                asks=sample.get("source_asks") or [],
                source=f"{source_exchange}_order_book",
            )
            source_estimates.append(estimate)
            row["source_order_book"] = {
                **estimate.as_dict(),
                "observed_at": sample["source_observed_at"],
                "age_seconds": _age_seconds(
                    fill_at=filled_at,
                    observed_at=sample[
                        "source_observed_at"
                    ],
                ),
            }

        if sample.get("okx_observed_at") is not None:
            estimate = estimate_depth_impact(
                side=side,
                quantity=quantity,
                bids=sample.get("okx_bids") or [],
                asks=sample.get("okx_asks") or [],
                source="okx_books5",
            )
            okx_estimates.append(estimate)
            row["okx_books5"] = {
                **estimate.as_dict(),
                "instrument_id": sample.get(
                    "okx_instrument_id"
                ),
                "quote_asset": sample.get(
                    "okx_quote_asset"
                ),
                "observed_at": sample["okx_observed_at"],
                "age_seconds": _age_seconds(
                    fill_at=filled_at,
                    observed_at=sample["okx_observed_at"],
                ),
            }

        rows.append(row)

    return {
        "version": "execution-impact-calibration-v1",
        "generated_at": datetime.now().astimezone(),
        "policy": {
            "descriptive_only": True,
            "execution_authority": False,
            "risk_guard_authority": False,
            "paper_slippage_mutation": False,
            "purpose": (
                "Compare configured PAPER slippage with captured "
                "source-exchange and OKX depth before any model change."
            ),
        },
        "configured_paper_slippage_bps": (
            settings.paper_slippage_bps
        ),
        "source_exchange": source_exchange,
        "source_order_book_max_age_seconds": (
            source_max_age_seconds
        ),
        "okx_books5_max_age_seconds": (
            okx_max_age_seconds
        ),
        "source_summary": summarize_impact_estimates(
            source_estimates,
            configured_slippage_bps=(
                settings.paper_slippage_bps
            ),
        ),
        "okx_summary": summarize_impact_estimates(
            okx_estimates,
            configured_slippage_bps=(
                settings.paper_slippage_bps
            ),
        ),
        "samples": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Report descriptive PAPER execution-impact calibration "
            "from persisted order-book depth."
        )
    )
    parser.add_argument("--limit", type=int, default=200)
    parser.add_argument(
        "--source-max-age-seconds",
        type=int,
        default=120,
    )
    parser.add_argument(
        "--okx-max-age-seconds",
        type=int,
        default=30,
    )
    args = parser.parse_args()

    if min(
        args.limit,
        args.source_max_age_seconds,
        args.okx_max_age_seconds,
    ) <= 0:
        raise SystemExit("All numeric arguments must be positive")

    result = asyncio.run(
        run(
            limit=args.limit,
            source_max_age_seconds=(
                args.source_max_age_seconds
            ),
            okx_max_age_seconds=args.okx_max_age_seconds,
        )
    )
    print(
        json.dumps(
            result,
            indent=2,
            default=_json_default,
        )
    )


if __name__ == "__main__":
    main()
