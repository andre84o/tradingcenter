from __future__ import annotations

from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb


class ResearchResultsRepositoryError(RuntimeError):
    pass


@dataclass
class ExperimentExecutionLease:
    acquired: bool
    fingerprint: str
    connection: AsyncConnection



def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, list):
        return [_json_safe(item) for item in value]
    if isinstance(value, tuple):
        return [_json_safe(item) for item in value]
    if isinstance(value, dict):
        return {
            str(key): _json_safe(item)
            for key, item in value.items()
        }
    return value


def _decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return None


def _profit_factor(strategy: dict[str, Any]) -> Decimal | None:
    audit = strategy.get("trade_audit")
    if not isinstance(audit, list):
        return _decimal(strategy.get("profit_factor"))

    pnl_values = [
        value
        for item in audit
        if isinstance(item, dict)
        for value in [_decimal(item.get("net_pnl_usd"))]
        if value is not None
    ]
    gross_profit = sum(
        (value for value in pnl_values if value > 0),
        Decimal("0"),
    )
    gross_loss = abs(
        sum(
            (value for value in pnl_values if value < 0),
            Decimal("0"),
        )
    )
    if gross_loss <= 0:
        return None
    return gross_profit / gross_loss


def window_record_from_result(
    result: dict[str, Any],
) -> dict[str, Any]:
    window = result.get("window") or {}
    strategy = result.get("strategy") or {}
    benchmarks = result.get("benchmarks") or {}
    buy_hold = benchmarks.get("buy_and_hold") or {}
    sma = benchmarks.get("sma_trend") or {}
    regime = result.get("regime") or {}
    cache = result.get("historical_structure_cache") or {}

    strategy_return = _decimal(strategy.get("return_pct"))
    buy_hold_return = _decimal(buy_hold.get("return_pct"))
    sma_return = _decimal(sma.get("return_pct"))
    wins = int(strategy.get("wins") or 0)
    losses = int(strategy.get("losses") or 0)
    completed = wins + losses

    return {
        "window_index": int(window["index"]),
        "train_start": window["train_start"],
        "train_end": window["train_end"],
        "test_start": window["test_start"],
        "test_end": window["test_end"],
        "embargo_end": window["embargo_end"],
        "strategy_return_pct": strategy_return,
        "max_drawdown_pct": _decimal(
            strategy.get("max_drawdown_pct")
        ),
        "trade_count": int(strategy.get("trade_count") or 0),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (
            Decimal(wins) / Decimal(completed) * Decimal("100")
            if completed > 0
            else None
        ),
        "profit_factor": _profit_factor(strategy),
        "buy_hold_return_pct": buy_hold_return,
        "buy_hold_max_drawdown_pct": _decimal(
            buy_hold.get("max_drawdown_pct")
        ),
        "sma_return_pct": sma_return,
        "sma_max_drawdown_pct": _decimal(
            sma.get("max_drawdown_pct")
        ),
        "strategy_minus_buy_hold_pct": (
            strategy_return - buy_hold_return
            if strategy_return is not None
            and buy_hold_return is not None
            else None
        ),
        "strategy_minus_sma_pct": (
            strategy_return - sma_return
            if strategy_return is not None
            and sma_return is not None
            else None
        ),
        "trend_regime": regime.get("trend_regime"),
        "volatility_regime": regime.get("volatility_regime"),
        "realized_bar_volatility_pct": _decimal(
            regime.get("realized_bar_volatility_pct")
        ),
        "historical_structure_cache": _json_safe(cache),
        "regime_metadata": _json_safe(regime),
        "result": _json_safe(result),
    }


def directional_swing_window_record(
    *,
    result: dict[str, Any],
    evaluation_start: datetime,
    entry_window_end: datetime,
    exit_tail_end: datetime,
    window_index: int = 1,
) -> dict[str, Any]:
    if window_index <= 0:
        raise ValueError("window_index must be positive")
    if evaluation_start >= entry_window_end:
        raise ValueError(
            "entry_window_end must be after evaluation_start"
        )
    if exit_tail_end < entry_window_end:
        raise ValueError(
            "exit_tail_end must be at or after entry_window_end"
        )

    wins = int(result.get("wins") or 0)
    losses = int(result.get("losses") or 0)
    completed = wins + losses
    trade_audit = result.get("trades")
    if not isinstance(trade_audit, list):
        trade_audit = []

    return {
        "window_index": window_index,
        "train_start": evaluation_start,
        "train_end": evaluation_start,
        "test_start": evaluation_start,
        "test_end": exit_tail_end,
        "embargo_end": exit_tail_end,
        "strategy_return_pct": _decimal(
            result.get("return_pct")
        ),
        "max_drawdown_pct": _decimal(
            result.get("max_drawdown_pct")
        ),
        "trade_count": int(
            result.get("trade_count") or 0
        ),
        "wins": wins,
        "losses": losses,
        "win_rate_pct": (
            _decimal(result.get("win_rate_pct"))
            if result.get("win_rate_pct") is not None
            else (
                Decimal(wins)
                / Decimal(completed)
                * Decimal("100")
                if completed > 0
                else None
            )
        ),
        "profit_factor": _profit_factor(
            {"trade_audit": trade_audit}
        ),
        "buy_hold_return_pct": None,
        "buy_hold_max_drawdown_pct": None,
        "sma_return_pct": None,
        "sma_max_drawdown_pct": None,
        "strategy_minus_buy_hold_pct": None,
        "strategy_minus_sma_pct": None,
        "trend_regime": None,
        "volatility_regime": None,
        "realized_bar_volatility_pct": None,
        "historical_structure_cache": {},
        "regime_metadata": {
            "research_kind": "directional_swing",
            "entry_window_end": (
                entry_window_end.isoformat()
            ),
            "exit_tail_end": exit_tail_end.isoformat(),
            "no_training_window": True,
            "synthetic_short": bool(
                result.get("synthetic_short")
            ),
        },
        "result": _json_safe(result),
    }


class PostgresResearchResultsRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError(
                "DATABASE_URL is required for research results"
            )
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

    async def create_experiment(
        self,
        *,
        name: str,
        experiment_type: str,
        symbol: str,
        lineage: str,
        strategy_type: str,
        mode: str,
        evaluation_start: datetime,
        evaluation_end: datetime,
        train_days: int | None = None,
        test_days: int | None = None,
        purge_minutes: int | None = None,
        embargo_days: int | None = None,
        benchmark_interval_minutes: int | None = None,
        benchmark_sma_lookback: int | None = None,
        structure_cache_mode: str | None = None,
        strategy_version: str | None = None,
        config_snapshot: dict[str, Any] | None = None,
        candidate_id: UUID | None = None,
    ) -> dict[str, Any]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_experiments (
                            candidate_id,
                            name,
                            experiment_type,
                            status,
                            symbol,
                            lineage,
                            strategy_type,
                            mode,
                            evaluation_start,
                            evaluation_end,
                            train_days,
                            test_days,
                            purge_minutes,
                            embargo_days,
                            benchmark_interval_minutes,
                            benchmark_sma_lookback,
                            structure_cache_mode,
                            strategy_version,
                            config_snapshot
                        )
                        values (
                            %s, %s, %s, 'running',
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        returning *
                        """,
                        (
                            candidate_id,
                            name,
                            experiment_type,
                            symbol,
                            lineage,
                            strategy_type,
                            mode,
                            evaluation_start,
                            evaluation_end,
                            train_days,
                            test_days,
                            purge_minutes,
                            embargo_days,
                            benchmark_interval_minutes,
                            benchmark_sma_lookback,
                            structure_cache_mode,
                            strategy_version,
                            Jsonb(_json_safe(config_snapshot or {})),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research experiment creation failed: {exc}"
            ) from exc

    async def _create_idempotent_experiment_on_connection(
        self,
        *,
        conn: AsyncConnection,
        plan: dict[str, Any],
        acquire_transaction_lock: bool,
    ) -> tuple[dict[str, Any], bool]:
        raw_candidate_id = plan.get("candidate_id")
        candidate_id = (
            UUID(str(raw_candidate_id))
            if raw_candidate_id is not None
            else None
        )
        fingerprint = str(
            plan.get("experiment_fingerprint") or ""
        ).strip()
        config_snapshot = plan.get("config_snapshot")
        if not fingerprint:
            raise ValueError(
                "experiment_fingerprint is required"
            )
        if not isinstance(config_snapshot, dict):
            raise ValueError(
                "config_snapshot is required"
            )
        if (
            str(
                config_snapshot.get(
                    "experiment_fingerprint"
                )
                or ""
            )
            != fingerprint
        ):
            raise ValueError(
                "Experiment fingerprint does not match config snapshot"
            )

        async with conn.cursor() as cur:
            if acquire_transaction_lock:
                await cur.execute(
                    """
                    select pg_advisory_xact_lock(
                        hashtextextended(%s, 0)
                    )
                    """,
                    (fingerprint,),
                )
            await cur.execute(
                """
                select *
                  from public.research_experiments
                 where candidate_id is not distinct from %s
                   and config_snapshot
                       ->>'experiment_fingerprint' = %s
                 order by created_at asc, id asc
                 limit 1
                """,
                (
                    candidate_id,
                    fingerprint,
                ),
            )
            existing = await cur.fetchone()
            if existing is not None:
                return dict(existing), False

            await cur.execute(
                """
                insert into public.research_experiments (
                    candidate_id,
                    name,
                    experiment_type,
                    status,
                    symbol,
                    lineage,
                    strategy_type,
                    mode,
                    evaluation_start,
                    evaluation_end,
                    train_days,
                    test_days,
                    purge_minutes,
                    embargo_days,
                    benchmark_interval_minutes,
                    benchmark_sma_lookback,
                    structure_cache_mode,
                    strategy_version,
                    config_snapshot
                )
                values (
                    %s, %s, %s, 'running',
                    %s, %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s, %s, %s, %s, %s
                )
                returning *
                """,
                (
                    candidate_id,
                    plan["name"],
                    plan["experiment_type"],
                    plan["symbol"],
                    plan["lineage"],
                    plan["strategy_type"],
                    plan["mode"],
                    plan["evaluation_start"],
                    plan["evaluation_end"],
                    plan.get("train_days"),
                    plan.get("test_days"),
                    plan.get("purge_minutes"),
                    plan.get("embargo_days"),
                    plan.get(
                        "benchmark_interval_minutes"
                    ),
                    plan.get(
                        "benchmark_sma_lookback"
                    ),
                    plan.get("structure_cache_mode"),
                    plan.get("strategy_version"),
                    Jsonb(_json_safe(config_snapshot)),
                ),
            )
            row = await cur.fetchone()
            if row is None:
                raise ResearchResultsRepositoryError(
                    "Idempotent research experiment insert "
                    "returned no row"
                )
            return dict(row), True

    async def create_idempotent_experiment(
        self,
        *,
        plan: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        try:
            async with self._connection() as conn:
                return await (
                    self._create_idempotent_experiment_on_connection(
                        conn=conn,
                        plan=plan,
                        acquire_transaction_lock=True,
                    )
                )
        except ResearchResultsRepositoryError:
            raise
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                "Idempotent research experiment creation failed: "
                f"{exc}"
            ) from exc

    async def create_idempotent_experiment_locked(
        self,
        *,
        lease: ExperimentExecutionLease,
        plan: dict[str, Any],
    ) -> tuple[dict[str, Any], bool]:
        if not lease.acquired:
            raise ResearchResultsRepositoryError(
                "Execution lease was not acquired"
            )
        fingerprint = str(
            plan.get("experiment_fingerprint") or ""
        ).strip()
        if fingerprint != lease.fingerprint:
            raise ValueError(
                "Execution lease fingerprint does not match plan"
            )
        try:
            return await (
                self._create_idempotent_experiment_on_connection(
                    conn=lease.connection,
                    plan=plan,
                    acquire_transaction_lock=False,
                )
            )
        except ResearchResultsRepositoryError:
            raise
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                "Locked research experiment creation failed: "
                f"{exc}"
            ) from exc

    @asynccontextmanager
    async def experiment_execution_lock(
        self,
        *,
        fingerprint: str,
    ) -> AsyncIterator[ExperimentExecutionLease]:
        normalized = str(fingerprint or "").strip()
        if not normalized:
            raise ValueError(
                "experiment fingerprint is required for execution lock"
            )

        conn = await AsyncConnection.connect(
            self.database_url,
            row_factory=dict_row,
            autocommit=True,
        )
        acquired = False
        try:
            async with conn.cursor() as cur:
                await cur.execute(
                    """
                    select pg_try_advisory_lock(
                        hashtextextended(%s, 0)
                    ) as acquired
                    """,
                    (normalized,),
                )
                row = await cur.fetchone()
                acquired = bool(
                    row and row.get("acquired")
                )

            lease = ExperimentExecutionLease(
                acquired=acquired,
                fingerprint=normalized,
                connection=conn,
            )
            yield lease
        finally:
            if acquired and not conn.closed:
                try:
                    async with conn.cursor() as cur:
                        await cur.execute(
                            """
                            select pg_advisory_unlock(
                                hashtextextended(%s, 0)
                            )
                            """,
                            (normalized,),
                        )
                except Exception:
                    pass
            if not conn.closed:
                await conn.close()

    async def assert_execution_lease_alive(
        self,
        *,
        lease: ExperimentExecutionLease,
    ) -> None:
        if not lease.acquired or lease.connection.closed:
            raise ResearchResultsRepositoryError(
                "Execution lease connection is not alive"
            )
        try:
            async with lease.connection.cursor() as cur:
                await cur.execute("select 1 as alive")
                row = await cur.fetchone()
                if not row or int(row["alive"]) != 1:
                    raise ResearchResultsRepositoryError(
                        "Execution lease health check failed"
                    )
        except ResearchResultsRepositoryError:
            raise
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                "Execution lease connection was lost: "
                f"{exc}"
            ) from exc

    async def mark_experiment_status(
        self,
        *,
        experiment_id: UUID,
        status: str,
        summary: dict[str, Any] | None = None,
        error_metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        if status not in {
            "running",
            "completed",
            "failed",
            "interrupted",
        }:
            raise ValueError(f"Unsupported research status: {status}")

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        update public.research_experiments
                           set status = %s,
                               started_at = coalesce(started_at, now()),
                               completed_at = case
                                 when %s = 'running' then null
                                 else now()
                               end,
                               summary = case
                                 when %s then %s
                                 else summary
                               end,
                               error_metadata = case
                                 when %s then %s
                                 else error_metadata
                               end,
                               updated_at = now()
                         where id = %s
                        returning *
                        """,
                        (
                            status,
                            status,
                            summary is not None,
                            Jsonb(_json_safe(summary or {})),
                            error_metadata is not None,
                            Jsonb(_json_safe(error_metadata or {})),
                            experiment_id,
                        ),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research experiment status update failed: {exc}"
            ) from exc

    async def upsert_window(
        self,
        *,
        experiment_id: UUID,
        result: dict[str, Any],
    ) -> dict[str, Any]:
        row = window_record_from_result(result)
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_experiment_windows (
                            experiment_id,
                            window_index,
                            train_start,
                            train_end,
                            test_start,
                            test_end,
                            embargo_end,
                            strategy_return_pct,
                            max_drawdown_pct,
                            trade_count,
                            wins,
                            losses,
                            win_rate_pct,
                            profit_factor,
                            buy_hold_return_pct,
                            buy_hold_max_drawdown_pct,
                            sma_return_pct,
                            sma_max_drawdown_pct,
                            strategy_minus_buy_hold_pct,
                            strategy_minus_sma_pct,
                            trend_regime,
                            volatility_regime,
                            realized_bar_volatility_pct,
                            historical_structure_cache,
                            regime_metadata,
                            result
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s
                        )
                        on conflict (experiment_id, window_index)
                        do update set
                            train_start = excluded.train_start,
                            train_end = excluded.train_end,
                            test_start = excluded.test_start,
                            test_end = excluded.test_end,
                            embargo_end = excluded.embargo_end,
                            strategy_return_pct = excluded.strategy_return_pct,
                            max_drawdown_pct = excluded.max_drawdown_pct,
                            trade_count = excluded.trade_count,
                            wins = excluded.wins,
                            losses = excluded.losses,
                            win_rate_pct = excluded.win_rate_pct,
                            profit_factor = excluded.profit_factor,
                            buy_hold_return_pct = excluded.buy_hold_return_pct,
                            buy_hold_max_drawdown_pct = excluded.buy_hold_max_drawdown_pct,
                            sma_return_pct = excluded.sma_return_pct,
                            sma_max_drawdown_pct = excluded.sma_max_drawdown_pct,
                            strategy_minus_buy_hold_pct = excluded.strategy_minus_buy_hold_pct,
                            strategy_minus_sma_pct = excluded.strategy_minus_sma_pct,
                            trend_regime = excluded.trend_regime,
                            volatility_regime = excluded.volatility_regime,
                            realized_bar_volatility_pct = excluded.realized_bar_volatility_pct,
                            historical_structure_cache = excluded.historical_structure_cache,
                            regime_metadata = excluded.regime_metadata,
                            result = excluded.result,
                            updated_at = now()
                        returning *
                        """,
                        (
                            experiment_id,
                            row["window_index"],
                            row["train_start"],
                            row["train_end"],
                            row["test_start"],
                            row["test_end"],
                            row["embargo_end"],
                            row["strategy_return_pct"],
                            row["max_drawdown_pct"],
                            row["trade_count"],
                            row["wins"],
                            row["losses"],
                            row["win_rate_pct"],
                            row["profit_factor"],
                            row["buy_hold_return_pct"],
                            row["buy_hold_max_drawdown_pct"],
                            row["sma_return_pct"],
                            row["sma_max_drawdown_pct"],
                            row["strategy_minus_buy_hold_pct"],
                            row["strategy_minus_sma_pct"],
                            row["trend_regime"],
                            row["volatility_regime"],
                            row["realized_bar_volatility_pct"],
                            Jsonb(row["historical_structure_cache"]),
                            Jsonb(row["regime_metadata"]),
                            Jsonb(row["result"]),
                        ),
                    )
                    return dict(await cur.fetchone())
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research window persistence failed: {exc}"
            ) from exc

    async def upsert_directional_swing_window(
        self,
        *,
        experiment_id: UUID,
        result: dict[str, Any],
        evaluation_start: datetime,
        entry_window_end: datetime,
        exit_tail_end: datetime,
        window_index: int = 1,
    ) -> dict[str, Any]:
        row = directional_swing_window_record(
            result=result,
            evaluation_start=evaluation_start,
            entry_window_end=entry_window_end,
            exit_tail_end=exit_tail_end,
            window_index=window_index,
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.research_experiment_windows (
                            experiment_id,
                            window_index,
                            train_start,
                            train_end,
                            test_start,
                            test_end,
                            embargo_end,
                            strategy_return_pct,
                            max_drawdown_pct,
                            trade_count,
                            wins,
                            losses,
                            win_rate_pct,
                            profit_factor,
                            buy_hold_return_pct,
                            buy_hold_max_drawdown_pct,
                            sma_return_pct,
                            sma_max_drawdown_pct,
                            strategy_minus_buy_hold_pct,
                            strategy_minus_sma_pct,
                            trend_regime,
                            volatility_regime,
                            realized_bar_volatility_pct,
                            historical_structure_cache,
                            regime_metadata,
                            result
                        )
                        values (
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, %s, %s
                        )
                        on conflict (
                            experiment_id,
                            window_index
                        )
                        do update set
                            train_start = excluded.train_start,
                            train_end = excluded.train_end,
                            test_start = excluded.test_start,
                            test_end = excluded.test_end,
                            embargo_end = excluded.embargo_end,
                            strategy_return_pct = (
                                excluded.strategy_return_pct
                            ),
                            max_drawdown_pct = (
                                excluded.max_drawdown_pct
                            ),
                            trade_count = excluded.trade_count,
                            wins = excluded.wins,
                            losses = excluded.losses,
                            win_rate_pct = excluded.win_rate_pct,
                            profit_factor = excluded.profit_factor,
                            buy_hold_return_pct = (
                                excluded.buy_hold_return_pct
                            ),
                            buy_hold_max_drawdown_pct = (
                                excluded.buy_hold_max_drawdown_pct
                            ),
                            sma_return_pct = excluded.sma_return_pct,
                            sma_max_drawdown_pct = (
                                excluded.sma_max_drawdown_pct
                            ),
                            strategy_minus_buy_hold_pct = (
                                excluded.strategy_minus_buy_hold_pct
                            ),
                            strategy_minus_sma_pct = (
                                excluded.strategy_minus_sma_pct
                            ),
                            trend_regime = excluded.trend_regime,
                            volatility_regime = (
                                excluded.volatility_regime
                            ),
                            realized_bar_volatility_pct = (
                                excluded.realized_bar_volatility_pct
                            ),
                            historical_structure_cache = (
                                excluded.historical_structure_cache
                            ),
                            regime_metadata = (
                                excluded.regime_metadata
                            ),
                            result = excluded.result,
                            updated_at = now()
                        returning *
                        """,
                        (
                            experiment_id,
                            row["window_index"],
                            row["train_start"],
                            row["train_end"],
                            row["test_start"],
                            row["test_end"],
                            row["embargo_end"],
                            row["strategy_return_pct"],
                            row["max_drawdown_pct"],
                            row["trade_count"],
                            row["wins"],
                            row["losses"],
                            row["win_rate_pct"],
                            row["profit_factor"],
                            row["buy_hold_return_pct"],
                            row["buy_hold_max_drawdown_pct"],
                            row["sma_return_pct"],
                            row["sma_max_drawdown_pct"],
                            row["strategy_minus_buy_hold_pct"],
                            row["strategy_minus_sma_pct"],
                            row["trend_regime"],
                            row["volatility_regime"],
                            row[
                                "realized_bar_volatility_pct"
                            ],
                            Jsonb(
                                row[
                                    "historical_structure_cache"
                                ]
                            ),
                            Jsonb(row["regime_metadata"]),
                            Jsonb(row["result"]),
                        ),
                    )
                    saved = await cur.fetchone()
                    if saved is None:
                        raise ResearchResultsRepositoryError(
                            "Directional swing window upsert "
                            "returned no row"
                        )
                    return dict(saved)
        except ResearchResultsRepositoryError:
            raise
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                "Directional swing window persistence failed: "
                f"{exc}"
            ) from exc

    async def get_experiments(
        self,
        *,
        lineage: str | None = None,
        symbol: str | None = None,
        experiment_type: str | None = None,
        exclude_experiment_type: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["true"]
        params: list[Any] = []
        for column, value in (
            ("e.lineage", lineage),
            ("e.symbol", symbol),
            ("e.experiment_type", experiment_type),
            ("e.status", status),
        ):
            if value is not None:
                clauses.append(f"{column} = %s")
                params.append(value)
        if exclude_experiment_type is not None:
            clauses.append("e.experiment_type <> %s")
            params.append(exclude_experiment_type)
        params.extend((limit, offset))

        query = f"""
            select
              e.*,
              coalesce(w.window_count, 0)::integer as window_count,
              c.full_name as strategy_full_name,
              c.last_name as strategy_last_name,
              c.strategy_number as strategy_number
            from public.research_experiments e
            left join public.strategy_candidates c
              on c.id = e.candidate_id
            left join lateral (
              select count(*) as window_count
              from public.research_experiment_windows rw
              where rw.experiment_id = e.id
            ) w on true
            where {" and ".join(clauses)}
            order by e.created_at desc
            limit %s
            offset %s
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(query, tuple(params))
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research experiment listing failed: {exc}"
            ) from exc

    async def get_strategy_ideas(
        self,
        *,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """Strategy Lab "Idéer från forskning": candidates that were never
        tested (no research_experiments row), newest first, with their
        research source and why they are not tested (status, rejection
        reason, the features they need). Read-only."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select c.id, c.full_name, c.strategy_number, c.lineage,
                               c.status, c.origin_type, c.created_at,
                               c.validation_summary->>'final_status' as final_status,
                               c.validation_summary->>'rejection_reason' as rejection_reason,
                               coalesce(
                                 c.validation_summary #> '{feature_gap,required_features}',
                                 c.genome #> '{rule_spec,required_features}',
                                 '[]'::jsonb
                               ) as required_features,
                               c.title,
                               rs.id as source_id, rs.source_type,
                               rs.title as source_title,
                               rs.original_filename as source_filename,
                               count(*) over ()::integer as total_count
                          from public.strategy_candidates c
                          left join public.research_sources rs
                            on rs.id = c.research_source_id
                         where not exists (
                           select 1 from public.research_experiments e
                            where e.candidate_id = c.id
                         )
                           and c.status <> 'archived'
                         order by c.created_at desc, c.id
                         limit %s offset %s
                        """,
                        (limit, offset),
                    )
                    rows = [dict(r) for r in await cur.fetchall()]
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Strategy ideas read failed: {exc}"
            ) from exc
        total = rows[0]["total_count"] if rows else 0
        return {
            "total": total,
            "ideas": [{k: v for k, v in r.items() if k != "total_count"} for r in rows],
        }

    async def get_strategy_lab_page(
        self,
        *,
        include_untested: bool = False,
        limit: int = 20,
        offset: int = 0,
        archived: bool = False,
        without_strategy: bool = False,
        candidate_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """One page of Strategy Lab strategies with every run, in four
        queries whatever the page size (no query per strategy or run).
        ``candidate_ids`` limits the page to those strategies ("Klarar
        kraven"); runs without a strategy are then never included.

        A strategy is a candidate; experiments without a candidate are
        grouped by lineage. Pages are ordered by the latest run (or the
        creation of an untested candidate), newest first.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        with exp as (
                          select e.candidate_id,
                                 case when e.candidate_id is null
                                      then e.lineage end as orphan_lineage,
                                 count(*)::integer as experiment_count,
                                 max(e.created_at) as last_tested_at
                            from public.research_experiments e
                           group by 1, 2
                        ),
                        strategies as (
                          select c.id as candidate_id,
                                 null::text as orphan_lineage,
                                 coalesce(x.experiment_count, 0)
                                   as experiment_count,
                                 x.last_tested_at,
                                 coalesce(x.last_tested_at, c.created_at)
                                   as sort_at
                            from public.strategy_candidates c
                            left join exp x on x.candidate_id = c.id
                           where (%s or x.experiment_count is not null)
                             -- Archived strategies only in the archived
                             -- view (strategy_archive), never in the library.
                             and ((c.status = 'archived') = %s)
                             -- Runs without a strategy have their own list.
                             and not %s
                             -- "Klarar kraven": only these strategies.
                             and (%s::uuid[] is null or c.id = any(%s::uuid[]))
                          union all
                          select null, x.orphan_lineage, x.experiment_count,
                                 x.last_tested_at, x.last_tested_at
                            from exp x
                           where x.candidate_id is null and not %s and %s
                             and %s::uuid[] is null
                        )
                        select *, count(*) over ()::integer as total_count
                          from strategies
                         order by sort_at desc,
                                  candidate_id nulls last,
                                  orphan_lineage
                         limit %s
                        offset %s
                        """,
                        (
                            include_untested, archived, without_strategy,
                            candidate_ids, candidate_ids,
                            archived, without_strategy, candidate_ids, limit, offset,
                        ),
                    )
                    identities = [dict(r) for r in await cur.fetchall()]
                    total = identities[0]["total_count"] if identities else 0
                    candidate_ids = [
                        r["candidate_id"]
                        for r in identities
                        if r["candidate_id"] is not None
                    ]
                    lineages = [
                        r["orphan_lineage"]
                        for r in identities
                        if r["candidate_id"] is None
                    ]
                    candidates: list[dict[str, Any]] = []
                    if candidate_ids:
                        await cur.execute(
                            """
                            select
                              c.id, c.origin_type, c.research_source_id,
                              c.title, c.strategy_type, c.lineage,
                              c.hypothesis, c.genome, c.evidence, c.status,
                              jsonb_build_object(
                                'final_status',
                                  c.validation_summary->'final_status',
                                'rejection_reason',
                                  c.validation_summary->'rejection_reason',
                                'failed_challenger_checks',
                                  c.validation_summary
                                    ->'failed_challenger_checks',
                                'challenger_eligibility_version',
                                  c.validation_summary
                                    ->'challenger_eligibility_version',
                                'challenger_eligibility',
                                  c.validation_summary
                                    ->'challenger_eligibility',
                                'strategy_version',
                                  c.validation_summary->'strategy_version'
                              ) as validation_summary,
                              c.full_name, c.last_name, c.strategy_number,
                              c.created_at,
                              case when rs.id is null then null
                              else jsonb_build_object(
                                'source_type', rs.source_type,
                                'source_url', rs.source_url,
                                'title', rs.title,
                                'original_filename', rs.original_filename,
                                'rule_review_status',
                                  rs.metadata->'rule_review_state'
                                    ->>'status'
                              ) end as research_source,
                              ch.challenger,
                              ep.status as evidence_policy_status
                            from public.strategy_candidates c
                            left join public.research_sources rs
                              on rs.id = c.research_source_id
                            left join lateral (
                              select jsonb_build_object(
                                'id', h.id,
                                'source_kind', h.source_kind,
                                'strategy_version', sv.version,
                                'latest_event', (
                                  select ev.event_type
                                    from public.challenger_events ev
                                   where ev.challenger_id = h.id
                                   order by ev.created_at desc, ev.id desc
                                   limit 1
                                ),
                                'promotion_decision', (
                                  select pg.decision
                                    from public.promotion_gate_decisions pg
                                   where pg.challenger_id = h.id
                                   order by pg.created_at desc, pg.id desc
                                   limit 1
                                ),
                                'paper_activated', exists (
                                  select 1
                                    from public.paper_strategy_activations a
                                   where a.strategy_version_id
                                         = h.strategy_version_id
                                )
                              ) as challenger
                                from public.challengers h
                                join public.strategy_versions sv
                                  on sv.id = h.strategy_version_id
                               where h.source_candidate_id = c.id
                               order by h.created_at desc, h.id desc
                               limit 1
                            ) ch on true
                            left join lateral (
                              -- Same Evidence Policy lookup as
                              -- strategy_proposal (research sources only).
                              select e.status
                                from public.learning_evidence_policy_evaluations e
                               where c.origin_type = 'research_source'
                                 and e.lineage = c.lineage
                                 and e.strategy_version = any(
                                       array_remove(
                                         ARRAY[
                                           nullif(c.genome->>'version', ''),
                                           nullif(c.genome->>'lineage', ''),
                                           nullif(
                                             c.validation_summary
                                               ->>'strategy_version',
                                             ''
                                           ),
                                           nullif(c.lineage, '')
                                         ],
                                         null
                                       )
                                     )
                               order by e.created_at desc, e.id desc
                               limit 1
                            ) ep on true
                            where c.id = any(%s)
                            """,
                            (candidate_ids,),
                        )
                        candidates = [dict(r) for r in await cur.fetchall()]
                    experiments: list[dict[str, Any]] = []
                    if candidate_ids or lineages:
                        # The summary without its heavy per-window and
                        # diagnosis payloads; windows come from their table.
                        await cur.execute(
                            """
                            select
                              e.id, e.candidate_id, e.name,
                              e.experiment_type, e.status, e.symbol,
                              e.lineage, e.strategy_type, e.mode,
                              e.evaluation_start, e.evaluation_end,
                              e.strategy_version, e.experiment_number,
                              e.created_at, e.completed_at,
                              e.summary - 'windows' - 'diagnosis'
                                - 'trades' - 'trade_audit' as summary,
                              e.error_metadata,
                              e.config_snapshot->'genome'->'rule_spec'
                                ->'entry_rules'->0->>'timeframe_minutes'
                                as timeframe_minutes,
                              e.config_snapshot->'provenance'
                                ->>'spec_version' as spec_version,
                              e.config_snapshot->'provenance'
                                ->'parameter_overrides'->'overrides'
                                as parameter_overrides
                            from public.research_experiments e
                            where e.candidate_id = any(%s)
                               or (e.candidate_id is null
                                   and e.lineage = any(%s))
                            order by e.created_at desc, e.id desc
                            """,
                            (candidate_ids, lineages),
                        )
                        experiments = [dict(r) for r in await cur.fetchall()]
                    windows: list[dict[str, Any]] = []
                    if experiments:
                        await cur.execute(
                            """
                            select experiment_id, window_index, test_start,
                                   test_end, strategy_return_pct,
                                   trade_count, wins, losses
                              from public.research_experiment_windows
                             where experiment_id = any(%s)
                             order by experiment_id, window_index
                            """,
                            ([e["id"] for e in experiments],),
                        )
                        windows = [dict(r) for r in await cur.fetchall()]
                    return {
                        "total": total,
                        "identities": identities,
                        "candidates": candidates,
                        "experiments": experiments,
                        "windows": windows,
                    }
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Strategy Lab listing failed: {exc}"
            ) from exc

    async def get_experiment(
        self,
        *,
        experiment_id: UUID,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          e.*,
                          coalesce(w.window_count, 0)::integer
                            as window_count
                        from public.research_experiments e
                        left join lateral (
                          select count(*) as window_count
                          from public.research_experiment_windows rw
                          where rw.experiment_id = e.id
                        ) w on true
                        where e.id = %s
                        """,
                        (experiment_id,),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research experiment read failed: {exc}"
            ) from exc

    async def get_experiment_windows(
        self,
        *,
        experiment_id: UUID,
    ) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.research_experiment_windows
                        where experiment_id = %s
                        order by window_index
                        """,
                        (experiment_id,),
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise ResearchResultsRepositoryError(
                f"Research experiment windows read failed: {exc}"
            ) from exc
