from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
from psycopg import AsyncConnection, sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.config import get_settings


@dataclass(frozen=True)
class TableSpec:
    name: str
    conflict: tuple[str, ...]
    order: tuple[str, ...]
    json_columns: frozenset[str] = frozenset()
    serial_id: bool = False
    partition_columns: tuple[str, ...] = ()
    partitions: tuple[tuple[Any, ...], ...] = ()


TABLES = (
    TableSpec(
        "agents",
        ("id",),
        ("generation", "born_at", "id"),
        frozenset({"genome"}),
    ),
    TableSpec("paper_accounts", ("agent_id",), ("agent_id",)),
    TableSpec(
        "market_snapshots",
        ("id",),
        ("id",),
        serial_id=True,
    ),
    TableSpec(
        "market_candles",
        ("exchange", "symbol", "interval_minutes", "open_time"),
        ("exchange", "symbol", "interval_minutes", "open_time"),
    ),
    TableSpec(
        "market_order_book_snapshots",
        ("id",),
        ("id",),
        frozenset({"bids", "asks"}),
        True,
    ),
    TableSpec(
        "quant_snapshots",
        ("id",),
        ("id",),
        frozenset({"support_levels", "resistance_levels"}),
        True,
    ),
    TableSpec(
        "news_intelligence_cache",
        ("id",),
        ("created_at", "id"),
        frozenset({"output", "source_urls"}),
    ),
    TableSpec(
        "intelligence_runs",
        ("id",),
        ("started_at", "id"),
        frozenset({"final_decisions", "quant_context"}),
    ),
    TableSpec(
        "intelligence_outputs",
        ("id",),
        ("id",),
        frozenset({"output", "source_urls"}),
        True,
    ),
    TableSpec(
        "ai_usage",
        ("id",),
        ("id",),
        serial_id=True,
    ),
    TableSpec(
        "agent_decisions",
        ("id",),
        ("created_at", "id"),
        frozenset({"market_snapshot", "strategy_snapshot"}),
    ),
    TableSpec(
        "risk_evaluations",
        ("id",),
        ("id",),
        frozenset({"snapshot"}),
        True,
    ),
    TableSpec("trades", ("id",), ("created_at", "id")),
    TableSpec(
        "agent_ledger",
        ("id",),
        ("id",),
        frozenset({"metadata"}),
        True,
    ),
    TableSpec(
        "paper_positions",
        ("agent_id", "symbol"),
        ("agent_id", "symbol"),
    ),
    TableSpec(
        "agent_cycles",
        ("id",),
        ("id",),
        serial_id=True,
    ),
    TableSpec("backtest_runs", ("id",), ("created_at", "id"), frozenset({"result"})),
    TableSpec(
        "historical_candles",
        ("exchange", "symbol", "interval_minutes", "open_time"),
        ("exchange", "symbol", "interval_minutes", "open_time"),
        partition_columns=(
            "exchange",
            "symbol",
            "interval_minutes",
        ),
        partitions=tuple(
            ("kraken", symbol, interval)
            for symbol in ("BTC/USD", "ETH/USD")
            for interval in (1, 5, 15, 60, 240, 1440)
        ),
    ),
    TableSpec(
        "historical_market_structure",
        (
            "exchange",
            "symbol",
            "interval_minutes",
            "source_candle_open_time",
            "market_structure_version",
            "history_candles",
        ),
        (
            "exchange",
            "symbol",
            "interval_minutes",
            "source_candle_open_time",
            "market_structure_version",
            "history_candles",
        ),
        frozenset({"levels"}),
        partition_columns=(
            "exchange",
            "symbol",
            "interval_minutes",
            "market_structure_version",
            "history_candles",
        ),
        partitions=tuple(
            (
                "kraken",
                symbol,
                interval,
                "pivot-cluster-v1",
                120,
            )
            for symbol in ("BTC/USD", "ETH/USD")
            for interval in (1, 5, 15, 60, 240, 1440)
        ),
    ),
)


def _adapt(row: dict[str, Any], spec: TableSpec) -> dict[str, Any]:
    adapted = dict(row)
    for name in spec.json_columns:
        if name in adapted and adapted[name] is not None:
            adapted[name] = Jsonb(adapted[name])
    return adapted


def _postgrest_literal(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)

    text_value = str(value)
    escaped = text_value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _postgrest_filter_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _cursor_filter(
    order: tuple[str, ...],
    cursor: dict[str, Any],
) -> str:
    clauses: list[str] = []
    for index, column in enumerate(order):
        terms = [
            (
                f"{prefix}.eq."
                f"{_postgrest_literal(cursor[prefix])}"
            )
            for prefix in order[:index]
        ]
        terms.append(
            f"{column}.gt.{_postgrest_literal(cursor[column])}"
        )
        if len(terms) == 1:
            clauses.append(terms[0])
        else:
            clauses.append(f"and({','.join(terms)})")

    return f"({','.join(clauses)})"


def _page_params(
    *,
    spec: TableSpec,
    select: str,
    page_size: int,
    cursor: dict[str, Any] | None,
) -> dict[str, str]:
    params = {
        "select": select,
        "order": ",".join(
            f"{column}.asc" for column in spec.order
        ),
        "limit": str(page_size),
    }
    if cursor is not None:
        params["or"] = _cursor_filter(spec.order, cursor)
    return params


def _partition_page_params(
    *,
    spec: TableSpec,
    partition: tuple[Any, ...],
    select: str,
    page_size: int,
    cursor: dict[str, Any] | None,
) -> dict[str, str]:
    if len(partition) != len(spec.partition_columns):
        raise ValueError("partition does not match partition_columns")

    cursor_columns = tuple(
        column
        for column in spec.order
        if column not in spec.partition_columns
    )
    if not cursor_columns:
        raise ValueError("partitioned table needs cursor columns")

    params = {
        "select": select,
        "order": ",".join(
            f"{column}.asc" for column in cursor_columns
        ),
        "limit": str(page_size),
    }
    for column, value in zip(
        spec.partition_columns,
        partition,
        strict=True,
    ):
        params[column] = f"eq.{_postgrest_filter_value(value)}"

    if cursor is not None:
        if len(cursor_columns) != 1:
            params["or"] = _cursor_filter(
                cursor_columns,
                cursor,
            )
        else:
            column = cursor_columns[0]
            params[column] = (
                f"gt.{_postgrest_filter_value(cursor[column])}"
            )
    return params


def _partition_label(
    spec: TableSpec,
    partition: tuple[Any, ...],
) -> str:
    return ",".join(
        f"{column}={value}"
        for column, value in zip(
            spec.partition_columns,
            partition,
            strict=True,
        )
    )


async def _local_cursor(
    conn: AsyncConnection,
    spec: TableSpec,
) -> dict[str, Any] | None:
    columns = sql.SQL(", ").join(
        sql.Identifier(column) for column in spec.order
    )
    order_by = sql.SQL(", ").join(
        sql.SQL("{} desc").format(sql.Identifier(column))
        for column in spec.order
    )
    query = sql.SQL(
        "select {columns} from public.{table} "
        "order by {order_by} limit 1"
    ).format(
        columns=columns,
        table=sql.Identifier(spec.name),
        order_by=order_by,
    )

    async with conn.cursor() as cur:
        await cur.execute(query)
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def _local_partition_cursor(
    conn: AsyncConnection,
    spec: TableSpec,
    partition: tuple[Any, ...],
) -> dict[str, Any] | None:
    cursor_columns = tuple(
        column
        for column in spec.order
        if column not in spec.partition_columns
    )
    if not cursor_columns:
        raise ValueError("partitioned table needs cursor columns")

    select_columns = sql.SQL(", ").join(
        sql.Identifier(column) for column in cursor_columns
    )
    where_clause = sql.SQL(" and ").join(
        sql.SQL("{} = {}").format(
            sql.Identifier(column),
            sql.Placeholder(),
        )
        for column in spec.partition_columns
    )
    order_by = sql.SQL(", ").join(
        sql.SQL("{} desc").format(sql.Identifier(column))
        for column in cursor_columns
    )
    query = sql.SQL(
        "select {columns} from public.{table} "
        "where {where_clause} "
        "order by {order_by} limit 1"
    ).format(
        columns=select_columns,
        table=sql.Identifier(spec.name),
        where_clause=where_clause,
        order_by=order_by,
    )

    async with conn.cursor() as cur:
        await cur.execute(query, partition)
        row = await cur.fetchone()
    return dict(row) if row is not None else None


async def _get_page(
    client: httpx.AsyncClient,
    *,
    url: str,
    headers: dict[str, str],
    params: dict[str, str],
    attempts: int = 5,
) -> list[dict[str, Any]]:
    delay = 1.0
    for attempt in range(1, attempts + 1):
        response = await client.get(
            url,
            headers=headers,
            params=params,
        )
        if response.status_code < 400:
            return response.json() or []

        retryable = (
            response.status_code == 429
            or response.status_code >= 500
        )
        if not retryable or attempt == attempts:
            response.raise_for_status()

        print(
            f"[retry] status={response.status_code} "
            f"attempt={attempt}/{attempts} "
            f"delay_seconds={delay:g}",
            flush=True,
        )
        await asyncio.sleep(delay)
        delay = min(delay * 2, 15.0)

    raise RuntimeError("Supabase page request exhausted retries")


async def _scan_partitioned_source_count(
    client: httpx.AsyncClient,
    rest_url: str,
    headers: dict[str, str],
    spec: TableSpec,
    page_size: int,
) -> int:
    total = 0
    select_columns = tuple(
        dict.fromkeys((*spec.order, *spec.conflict))
    )
    select = ",".join(select_columns)
    cursor_columns = tuple(
        column
        for column in spec.order
        if column not in spec.partition_columns
    )

    for partition in spec.partitions:
        cursor: dict[str, Any] | None = None
        partition_total = 0
        while True:
            rows = await _get_page(
                client,
                url=f"{rest_url}/{spec.name}",
                headers=headers,
                params=_partition_page_params(
                    spec=spec,
                    partition=partition,
                    select=select,
                    page_size=page_size,
                    cursor=cursor,
                ),
            )
            if not rows:
                break

            partition_total += len(rows)
            total += len(rows)
            cursor = {
                column: rows[-1][column]
                for column in cursor_columns
            }
            if len(rows) < page_size:
                break

        print(
            f"[verify-scan] table={spec.name} "
            f"partition=({_partition_label(spec, partition)}) "
            f"counted={partition_total}",
            flush=True,
        )

    return total


async def _scan_source_count(
    client: httpx.AsyncClient,
    rest_url: str,
    headers: dict[str, str],
    spec: TableSpec,
    page_size: int,
) -> int:
    if spec.partitions:
        return await _scan_partitioned_source_count(
            client,
            rest_url,
            headers,
            spec,
            page_size,
        )

    total = 0
    cursor: dict[str, Any] | None = None
    select_columns = tuple(
        dict.fromkeys((*spec.order, *spec.conflict))
    )
    select = ",".join(select_columns)

    while True:
        rows = await _get_page(
            client,
            url=f"{rest_url}/{spec.name}",
            headers=headers,
            params=_page_params(
                spec=spec,
                select=select,
                page_size=page_size,
                cursor=cursor,
            ),
        )
        if not rows:
            break

        total += len(rows)
        cursor = rows[-1]
        if len(rows) < page_size:
            break

        if total % (page_size * 100) == 0:
            print(
                f"[verify-scan] table={spec.name} "
                f"counted={total}",
                flush=True,
            )

    return total


async def _local_count(
    conn: AsyncConnection,
    table: str,
) -> int:
    async with conn.cursor() as cur:
        await cur.execute(
            sql.SQL("select count(*) as count from public.{}").format(
                sql.Identifier(table)
            )
        )
        row = await cur.fetchone()
        return int(row["count"])


async def _upsert_page(
    conn: AsyncConnection,
    spec: TableSpec,
    rows: list[dict[str, Any]],
) -> None:
    if not rows:
        return

    columns = tuple(rows[0].keys())
    if any(tuple(row.keys()) != columns for row in rows):
        raise RuntimeError(
            f"Supabase returned inconsistent columns for {spec.name}"
        )

    insert_columns = sql.SQL(", ").join(
        sql.Identifier(column) for column in columns
    )
    placeholders = sql.SQL(", ").join(
        sql.Placeholder(column) for column in columns
    )
    conflict_columns = sql.SQL(", ").join(
        sql.Identifier(column) for column in spec.conflict
    )
    update_columns = [
        column
        for column in columns
        if column not in spec.conflict
    ]

    if update_columns:
        update_clause = sql.SQL(", ").join(
            sql.SQL("{} = excluded.{}").format(
                sql.Identifier(column),
                sql.Identifier(column),
            )
            for column in update_columns
        )
        conflict_clause = sql.SQL(
            "do update set {}"
        ).format(update_clause)
    else:
        conflict_clause = sql.SQL("do nothing")

    query = sql.SQL(
        """
        insert into public.{table} ({columns})
        values ({values})
        on conflict ({conflict})
        {conflict_clause}
        """
    ).format(
        table=sql.Identifier(spec.name),
        columns=insert_columns,
        values=placeholders,
        conflict=conflict_columns,
        conflict_clause=conflict_clause,
    )

    async with conn.cursor() as cur:
        await cur.executemany(
            query,
            [_adapt(row, spec) for row in rows],
        )


async def _sync_sequence(
    conn: AsyncConnection,
    table: str,
) -> None:
    query = sql.SQL(
        """
        select setval(
            pg_get_serial_sequence(%s, 'id'),
            greatest(coalesce(max(id), 1), 1),
            count(*) > 0
        )
        from public.{}
        """
    ).format(sql.Identifier(table))
    async with conn.cursor() as cur:
        await cur.execute(query, (f"public.{table}",))


async def _migrate_partitioned_table(
    *,
    client: httpx.AsyncClient,
    conn: AsyncConnection,
    rest_url: str,
    headers: dict[str, str],
    spec: TableSpec,
    page_size: int,
) -> tuple[int, int]:
    copied = 0
    initial_local_count = await _local_count(conn, spec.name)
    cursor_columns = tuple(
        column
        for column in spec.order
        if column not in spec.partition_columns
    )

    for partition in spec.partitions:
        cursor = await _local_partition_cursor(
            conn,
            spec,
            partition,
        )
        label = _partition_label(spec, partition)

        if cursor is not None:
            printable_cursor = ", ".join(
                f"{column}={cursor[column]}"
                for column in cursor_columns
            )
            print(
                f"[resume] table={spec.name} "
                f"partition=({label}) "
                f"after=({printable_cursor})",
                flush=True,
            )
        else:
            print(
                f"[partition] table={spec.name} "
                f"partition=({label}) start=beginning",
                flush=True,
            )

        partition_copied = 0
        while True:
            rows = await _get_page(
                client,
                url=f"{rest_url}/{spec.name}",
                headers=headers,
                params=_partition_page_params(
                    spec=spec,
                    partition=partition,
                    select="*",
                    page_size=page_size,
                    cursor=cursor,
                ),
            )
            if not rows:
                break

            await _upsert_page(conn, spec, rows)
            await conn.commit()
            copied += len(rows)
            partition_copied += len(rows)
            cursor = {
                column: rows[-1][column]
                for column in cursor_columns
            }

            print(
                f"[migrate] table={spec.name} "
                f"partition=({label}) "
                f"partition_copied={partition_copied} "
                f"copied_this_run={copied} "
                f"local_estimate={initial_local_count + copied}",
                flush=True,
            )

            if len(rows) < page_size:
                break

    local_count = await _local_count(conn, spec.name)
    source_count = await _scan_source_count(
        client,
        rest_url,
        headers,
        spec,
        page_size,
    )
    return source_count, local_count


async def _migrate_table(
    *,
    client: httpx.AsyncClient,
    conn: AsyncConnection,
    rest_url: str,
    headers: dict[str, str],
    spec: TableSpec,
    page_size: int,
) -> tuple[int, int]:
    if spec.partitions:
        return await _migrate_partitioned_table(
            client=client,
            conn=conn,
            rest_url=rest_url,
            headers=headers,
            spec=spec,
            page_size=page_size,
        )

    copied = 0
    initial_local_count = await _local_count(conn, spec.name)
    cursor = await _local_cursor(conn, spec)

    if cursor is not None:
        printable_cursor = ", ".join(
            f"{column}={cursor[column]}"
            for column in spec.order
        )
        print(
            f"[resume] table={spec.name} "
            f"local_rows={initial_local_count} "
            f"after=({printable_cursor})",
            flush=True,
        )

    while True:
        rows = await _get_page(
            client,
            url=f"{rest_url}/{spec.name}",
            headers=headers,
            params=_page_params(
                spec=spec,
                select="*",
                page_size=page_size,
                cursor=cursor,
            ),
        )
        if not rows:
            break

        await _upsert_page(conn, spec, rows)
        await conn.commit()
        copied += len(rows)
        cursor = rows[-1]

        print(
            f"[migrate] table={spec.name} "
            f"copied_this_run={copied} "
            f"local_estimate={initial_local_count + copied}",
            flush=True,
        )

        if len(rows) < page_size:
            break

    if spec.serial_id:
        await _sync_sequence(conn, spec.name)
        await conn.commit()

    local_count = await _local_count(conn, spec.name)
    source_count = await _scan_source_count(
        client,
        rest_url,
        headers,
        spec,
        page_size,
    )
    return source_count, local_count


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Copy TradingCenter public data from Supabase REST "
            "to the local PostgreSQL database."
        )
    )
    parser.add_argument("--page-size", type=int, default=1000)
    parser.add_argument(
        "--tables",
        nargs="*",
        default=None,
        help="Optional subset of table names",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Compare source/local row counts without copying",
    )
    args = parser.parse_args()

    if not 1 <= args.page_size <= 10000:
        raise SystemExit("--page-size must be between 1 and 10000")

    settings = get_settings()
    if not settings.supabase_url or not settings.supabase_secret_key:
        raise SystemExit(
            "SUPABASE_URL and SUPABASE_SECRET_KEY are required"
        )
    if not settings.database_url:
        raise SystemExit("DATABASE_URL is required")

    selected = list(TABLES)
    if args.tables:
        requested = set(args.tables)
        known = {spec.name for spec in TABLES}
        unknown = sorted(requested - known)
        if unknown:
            raise SystemExit(
                "Unknown table(s): " + ", ".join(unknown)
            )
        selected = [
            spec for spec in TABLES if spec.name in requested
        ]

    rest_url = f"{settings.supabase_url.rstrip('/')}/rest/v1"
    headers = {
        "apikey": settings.supabase_secret_key,
        "Content-Type": "application/json",
    }

    conn = await AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                "select current_database() as name, "
                "to_regclass('public.agents') as agents_table"
            )
            target = await cur.fetchone()
        if target["name"] != "tradingcenter":
            raise SystemExit(
                "Refusing migration: DATABASE_URL must target "
                "the tradingcenter database"
            )
        if target["agents_table"] is None:
            raise SystemExit(
                "Local schema is missing. Apply "
                "postgres/migrations/001_initial.sql first."
            )

        failed = False
        async with httpx.AsyncClient(timeout=60.0) as client:
            for spec in selected:
                if args.verify_only:
                    source_count = await _scan_source_count(
                        client,
                        rest_url,
                        headers,
                        spec,
                        args.page_size,
                    )
                    local_count = await _local_count(
                        conn,
                        spec.name,
                    )
                else:
                    source_count, local_count = await _migrate_table(
                        client=client,
                        conn=conn,
                        rest_url=rest_url,
                        headers=headers,
                        spec=spec,
                        page_size=args.page_size,
                    )

                status = (
                    "ok"
                    if source_count == local_count
                    else "mismatch"
                )
                failed = failed or status != "ok"
                print(
                    f"[verify] table={spec.name} "
                    f"supabase={source_count} "
                    f"postgres={local_count} status={status}",
                    flush=True,
                )

        if failed:
            raise SystemExit(
                "Migration verification failed for one or more tables"
            )
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(main())
