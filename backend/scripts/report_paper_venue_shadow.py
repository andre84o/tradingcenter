from __future__ import annotations

import asyncio

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.okx_adapter import OKXAdapter


async def main() -> None:
    settings = get_settings()
    adapter = OKXAdapter(
        maker_fee_bps=settings.okx_shadow_maker_fee_bps,
        taker_fee_bps=settings.okx_shadow_taker_fee_bps,
        slippage_bps=settings.okx_shadow_slippage_bps,
        profile_version=settings.okx_shadow_profile_version,
    )
    profile = adapter.profile(
        liquidity_mode=settings.paper_venue_shadow_liquidity_mode
    )

    conn = await AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select
                    coalesce(
                        nullif(
                            tlo.entry_genome->>'lineage',
                            ''
                        ),
                        a.lineage
                    ) as lineage,
                    tlo.symbol,
                    count(*)::integer as trades,
                    avg(
                        pvs.actual_economic_return_pct
                    ) as actual_economic_return_pct,
                    avg(
                        pvs.simulated_economic_return_pct
                    ) as okx_economic_return_pct,
                    avg(
                        pvs.improvement_vs_actual_economic_pct
                    ) as improvement_pct_points,
                    avg(
                        pvs.simulated_total_friction_pct
                    ) as okx_total_friction_pct,
                    sum(
                        pvs.simulated_economic_pnl_usd
                    ) as okx_economic_pnl_usd
                from public.paper_venue_shadow_outcomes pvs
                join public.trade_learning_outcomes tlo
                  on tlo.id = pvs.trade_learning_outcome_id
                join public.agents a
                  on a.id = tlo.agent_id
                where pvs.venue = %s
                  and pvs.profile_version = %s
                  and pvs.liquidity_mode = %s
                group by 1, 2
                order by 1, 2
                """,
                (
                    profile.venue,
                    profile.profile_version,
                    profile.liquidity_mode,
                ),
            )
            rows = [
                dict(row)
                for row in await cur.fetchall()
            ]

            await cur.execute(
                """
                select
                    count(*)::integer as trades,
                    avg(
                        actual_economic_return_pct
                    ) as actual_economic_return_pct,
                    avg(
                        simulated_economic_return_pct
                    ) as okx_economic_return_pct,
                    avg(
                        improvement_vs_actual_economic_pct
                    ) as improvement_pct_points,
                    avg(
                        simulated_total_friction_pct
                    ) as okx_total_friction_pct,
                    sum(
                        simulated_economic_pnl_usd
                    ) as okx_economic_pnl_usd
                from public.paper_venue_shadow_outcomes
                where venue = %s
                  and profile_version = %s
                  and liquidity_mode = %s
                """,
                (
                    profile.venue,
                    profile.profile_version,
                    profile.liquidity_mode,
                ),
            )
            total = dict(await cur.fetchone() or {})
    finally:
        await conn.close()

    print("=== PAPER VENUE SHADOW ===")
    print(f"venue={profile.venue}")
    print(f"profile_version={profile.profile_version}")
    print(f"liquidity_mode={profile.liquidity_mode}")
    print(f"fee_bps={profile.fee_bps}")
    print(f"slippage_bps={profile.slippage_bps}")
    print("execution_authority=false")
    print()

    for row in rows:
        print(
            f"{row['lineage']} | {row['symbol']} | "
            f"trades={row['trades']} | "
            "actual_economic_pct="
            f"{row['actual_economic_return_pct']:.4f} | "
            "okx_economic_pct="
            f"{row['okx_economic_return_pct']:.4f} | "
            "improvement_pp="
            f"{row['improvement_pct_points']:.4f}"
        )

    print()
    print("=== TOTAL ===")
    print(f"trades={total.get('trades', 0)}")
    for key in (
        "actual_economic_return_pct",
        "okx_economic_return_pct",
        "improvement_pct_points",
        "okx_total_friction_pct",
        "okx_economic_pnl_usd",
    ):
        value = total.get(key)
        print(
            f"{key}="
            f"{value:.4f}" if value is not None else f"{key}=null"
        )


if __name__ == "__main__":
    asyncio.run(main())
