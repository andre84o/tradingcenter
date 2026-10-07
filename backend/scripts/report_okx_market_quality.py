from __future__ import annotations

import argparse
import asyncio
import statistics
from decimal import Decimal
from typing import Any

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings


BPS = Decimal("10000")
ONE = Decimal("1")
ZERO = Decimal("0")


def _d(value: Any) -> Decimal:
    return Decimal(str(value))


def _percentile(
    values: list[Decimal],
    fraction: Decimal,
) -> Decimal | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]

    position = (
        Decimal(len(ordered) - 1)
        * fraction
    )
    lower = int(position)
    upper = min(
        lower + 1,
        len(ordered) - 1,
    )
    weight = position - Decimal(lower)

    return (
        ordered[lower] * (ONE - weight)
        + ordered[upper] * weight
    )


def _walk_buy(
    asks: list[list[str]],
    quote_notional: Decimal,
) -> Decimal | None:
    remaining = quote_notional
    acquired = ZERO

    for level in asks:
        price = _d(level[0])
        size = _d(level[1])
        available_quote = price * size
        used_quote = min(
            remaining,
            available_quote,
        )
        if used_quote > ZERO:
            acquired += used_quote / price
            remaining -= used_quote
        if remaining <= ZERO:
            break

    if remaining > ZERO or acquired <= ZERO:
        return None

    return quote_notional / acquired


def _walk_sell(
    bids: list[list[str]],
    base_quantity: Decimal,
) -> Decimal | None:
    remaining = base_quantity
    proceeds = ZERO
    sold = ZERO

    for level in bids:
        price = _d(level[0])
        size = _d(level[1])
        used_base = min(
            remaining,
            size,
        )
        if used_base > ZERO:
            proceeds += used_base * price
            sold += used_base
            remaining -= used_base
        if remaining <= ZERO:
            break

    if remaining > ZERO or sold <= ZERO:
        return None

    return proceeds / sold


def _fmt_bps(
    value: Decimal | None,
) -> str:
    return (
        f"{value:.4f}bps"
        if value is not None
        else "n/a"
    )


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--hours",
        type=int,
        default=24,
    )
    parser.add_argument(
        "--quote-notional",
        type=Decimal,
        default=Decimal("100"),
    )
    args = parser.parse_args()

    if args.hours <= 0:
        raise SystemExit("--hours must be positive")
    if args.quote_notional <= ZERO:
        raise SystemExit(
            "--quote-notional must be positive"
        )

    settings = get_settings()

    conn = await AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select
                    instrument_id,
                    quote_asset,
                    observed_at,
                    mid_price,
                    spread_bps,
                    bid_depth_quote,
                    ask_depth_quote,
                    bids,
                    asks
                from public.venue_market_observations
                where venue = 'okx'
                  and observed_at >=
                      now() - make_interval(hours => %s)
                order by instrument_id, observed_at
                """,
                (args.hours,),
            )
            rows = [
                dict(row)
                for row in await cur.fetchall()
            ]
    finally:
        await conn.close()

    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        grouped.setdefault(
            str(row["instrument_id"]),
            [],
        ).append(row)

    print("=== OKX VENUE MARKET QUALITY ===")
    print(f"hours={args.hours}")
    print(
        f"quote_notional={args.quote_notional}"
    )
    print()

    for instrument in sorted(grouped):
        items = grouped[instrument]
        spreads: list[Decimal] = []
        bid_depths: list[Decimal] = []
        ask_depths: list[Decimal] = []
        buy_bps: list[Decimal] = []
        sell_bps: list[Decimal] = []
        insufficient_buy = 0
        insufficient_sell = 0

        for row in items:
            mid = _d(row["mid_price"])
            spreads.append(
                _d(row["spread_bps"])
            )
            bid_depths.append(
                _d(row["bid_depth_quote"])
            )
            ask_depths.append(
                _d(row["ask_depth_quote"])
            )

            buy_vwap = _walk_buy(
                row["asks"],
                args.quote_notional,
            )
            if buy_vwap is None:
                insufficient_buy += 1
            else:
                buy_bps.append(
                    (
                        buy_vwap / mid - ONE
                    ) * BPS
                )

            base_quantity = (
                args.quote_notional / mid
            )
            sell_vwap = _walk_sell(
                row["bids"],
                base_quantity,
            )
            if sell_vwap is None:
                insufficient_sell += 1
            else:
                sell_bps.append(
                    (
                        ONE - sell_vwap / mid
                    ) * BPS
                )

        quote = str(
            items[0]["quote_asset"]
        )

        spread_median = statistics.median(
            spreads
        )
        spread_p95 = _percentile(
            spreads,
            Decimal("0.95"),
        )
        buy_median = (
            statistics.median(buy_bps)
            if buy_bps
            else None
        )
        buy_p95 = _percentile(
            buy_bps,
            Decimal("0.95"),
        )
        sell_median = (
            statistics.median(sell_bps)
            if sell_bps
            else None
        )
        sell_p95 = _percentile(
            sell_bps,
            Decimal("0.95"),
        )

        print(
            f"{instrument} | "
            f"n={len(items)} | "
            f"quote={quote} | "
            f"spread_med={spread_median:.4f}bps | "
            f"spread_p95={spread_p95:.4f}bps | "
            f"bid_depth_med="
            f"{statistics.median(bid_depths):.2f} | "
            f"ask_depth_med="
            f"{statistics.median(ask_depths):.2f} | "
            "buy_exec_med="
            f"{_fmt_bps(buy_median)} | "
            "buy_exec_p95="
            f"{_fmt_bps(buy_p95)} | "
            "sell_exec_med="
            f"{_fmt_bps(sell_median)} | "
            "sell_exec_p95="
            f"{_fmt_bps(sell_p95)} | "
            f"insufficient_buy={insufficient_buy} | "
            f"insufficient_sell={insufficient_sell}"
        )


if __name__ == "__main__":
    asyncio.run(main())
