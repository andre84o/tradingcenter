"""Bounded research-only discovery from completed, frozen walk-forward results.

This process deliberately stops BEFORE strategy candidate creation or validation:
the source windows have been inspected to choose the hypothesis and cannot
also establish its out-of-sample validity. No retrospective regime label is
permitted in a live decision rule.
"""
from __future__ import annotations

from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.research_results_repository import PostgresResearchResultsRepository


DISCOVERY_VERSION = "historical-regime-hypothesis-v1"
MIN_SOURCE_WINDOWS = 20
MIN_REGIME_WINDOWS = 2
MIN_REGIME_TRADES = 5
MAX_HYPOTHESES_PER_24H = 2
MAX_SOURCE_EXPERIMENTS = 40


def _finite_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation):
        return None
    return number if number.is_finite() else None


def discover_walk_forward_hypothesis(
    *, experiment: dict[str, Any], windows: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Describe one worst *observed* regime, never prescribe a trade rule.

    Require a complete, chronological, non-overlapping held-out source
    series. The source series is consumed for discovery and cannot be reused
    as independent candidate validation. This method makes no AI calls.
    """
    if (
        experiment.get("status") != "completed"
        or experiment.get("experiment_type") != "walk_forward"
        or not experiment.get("id")
        or not experiment.get("symbol")
        or not experiment.get("strategy_type")
        or len(windows) < MIN_SOURCE_WINDOWS
    ):
        return None

    ordered = sorted(windows, key=lambda row: int(row.get("window_index") or 0))
    if [int(row.get("window_index") or 0) for row in ordered] != list(
        range(1, len(ordered) + 1)
    ):
        return None
    last_end: datetime | None = None
    groups: dict[tuple[str, str], list[tuple[Decimal, int, int]]] = defaultdict(list)
    total_trades = 0
    for row in ordered:
        start = row.get("test_start")
        end = row.get("test_end")
        value = _finite_decimal(row.get("strategy_return_pct"))
        trades = row.get("trade_count")
        if (
            not isinstance(start, datetime)
            or not isinstance(end, datetime)
            or start.tzinfo is None
            or end.tzinfo is None
            or not start < end
            or (last_end is not None and start < last_end)
            or value is None
            or type(trades) is not int
            or trades < 0
        ):
            return None
        last_end = end
        total_trades += trades
        trend = str(row.get("trend_regime") or "")
        volatility = str(row.get("volatility_regime") or "")
        if trend in {"bull", "bear", "range"} and volatility in {"high", "normal"}:
            groups[(trend, volatility)].append(
                (value, trades, int(row["window_index"]))
            )

    if total_trades < MIN_REGIME_TRADES:
        return None
    eligible = []
    for (trend, volatility), items in groups.items():
        n = len(items)
        trades = sum(item[1] for item in items)
        returns = [item[0] for item in items]
        mean_return = sum(returns) / Decimal(n)
        profitable_windows = sum(value > 0 for value in returns)
        if (
            n >= MIN_REGIME_WINDOWS
            and trades >= MIN_REGIME_TRADES
            and profitable_windows == 0
            and mean_return < 0
        ):
            eligible.append({
                "trend": trend,
                "volatility": volatility,
                "mean_return_pct": mean_return,
                "windows": n,
                "trade_count": trades,
                "window_indexes": [item[2] for item in items],
                "profitable_windows": profitable_windows,
            })
    if not eligible:
        return None
    eligible.sort(
        key=lambda item: (
            item["mean_return_pct"],
            -item["windows"],
            item["trend"],
            item["volatility"],
        )
    )
    selected = eligible[0]
    identity_payload = {
        "version": DISCOVERY_VERSION,
        "source_experiment_id": str(experiment["id"]),
        "trend": selected["trend"],
        "volatility": selected["volatility"],
    }
    fingerprint = sha256(
        json.dumps(identity_payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    cutoff = ordered[-1]["test_end"].isoformat()
    return {
        "identity_fingerprint": fingerprint,
        "source_experiment_id": str(experiment["id"]),
        "lineage": str(experiment.get("lineage") or ""),
        "symbol": str(experiment["symbol"]),
        "strategy_type": str(experiment["strategy_type"]),
        "hypothesis_kind": "retrospective_regime_underperformance",
        "evidence": {
            "version": DISCOVERY_VERSION,
            "source_status": "completed",
            "source_window_count": len(ordered),
            "source_trade_count": total_trades,
            "selected_regime": {
                **{k: v for k, v in selected.items() if k != "mean_return_pct"},
                "mean_return_pct": str(selected["mean_return_pct"]),
            },
            "source_evaluation_end": cutoff,
            "selection": "worst_nonprofitable_observed_regime",
            "selection_trial_count": len(groups),
            "multiple_comparisons_warning": True,
            "retrospective_regime_labels_only": True,
            "source_reuse_as_holdout_prohibited": True,
            "causal_improvement_established": False,
        },
        "proposal": {
            "question": (
                "Can independently reconstructable entry filters or exit "
                "policies improve net, cost-aware returns in the observed "
                f"{selected['trend']}/{selected['volatility']} weakness?"
            ),
            "status": "unvalidated_research_hypothesis",
            "next_stage": "independent_holdout_design_required",
            "independent_validation_after": cutoff,
            "no_hindsight_regime_filter": True,
            "precommitted_signal_required": True,
            "no_automatic_backtest": True,
            "no_auto_parameter_mutation": True,
            "execution_authority": False,
            "paper_authority": False,
            "live_authority": False,
        },
    }


class PostgresHistoricalHypothesisLedger:
    """Atomic cross-worker dedup and a persisted rolling research quota."""

    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        async with await AsyncConnection.connect(
            self.database_url, row_factory=dict_row,
        ) as connection:
            yield connection

    async def insert_with_quota(
        self, hypothesis: dict[str, Any], *, max_per_24h: int,
    ) -> str:
        if max_per_24h < 1:
            raise ValueError("max_per_24h must be positive")
        async with self._connection() as connection:
            async with connection.cursor() as cur:
                # Serialize admission across worker restarts and parallel workers.
                await cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("historical-research-discovery-admission-v1",),
                )
                await cur.execute(
                    "select id from public.historical_research_hypotheses "
                    "where identity_fingerprint = %s",
                    (hypothesis["identity_fingerprint"],),
                )
                if await cur.fetchone() is not None:
                    return "existing"
                await cur.execute(
                    "select count(*) as total from "
                    "public.historical_research_hypotheses "
                    "where created_at >= now() - interval '24 hours'"
                )
                count = int((await cur.fetchone())["total"])
                if count >= max_per_24h:
                    return "quota_blocked"
                await cur.execute(
                    """
                    insert into public.historical_research_hypotheses (
                      identity_fingerprint, source_experiment_id,
                      lineage, symbol, strategy_type, hypothesis_kind,
                      evidence, proposal
                    ) values (%s,%s,%s,%s,%s,%s,%s,%s)
                    on conflict (identity_fingerprint) do nothing
                    returning id
                    """,
                    (
                        hypothesis["identity_fingerprint"],
                        UUID(hypothesis["source_experiment_id"]),
                        hypothesis["lineage"],
                        hypothesis["symbol"],
                        hypothesis["strategy_type"],
                        hypothesis["hypothesis_kind"],
                        Jsonb(hypothesis["evidence"]),
                        Jsonb(hypothesis["proposal"]),
                    ),
                )
                return "created" if await cur.fetchone() is not None else "existing"


async def run_historical_research_discovery_once(
    *, research_repository: Any, ledger: Any,
    daily_limit: int = MAX_HYPOTHESES_PER_24H,
) -> dict[str, int]:
    """Read existing experiments only, with no backtesting or trading."""
    result = {"created": 0, "existing": 0, "quota_blocked": 0, "ineligible": 0}
    experiments = await research_repository.get_experiments(
        experiment_type="walk_forward", status="completed",
        limit=MAX_SOURCE_EXPERIMENTS,
    )
    # Multiple sweeps of the same market/strategy are not independent evidence.
    # Prefer the latest completed run for a given pair, never count as replicas.
    seen: set[tuple[str, str]] = set()
    for experiment in experiments:
        pair = (
            str(experiment.get("strategy_type") or ""),
            str(experiment.get("symbol") or ""),
        )
        if pair in seen:
            continue
        seen.add(pair)
        windows = await research_repository.get_experiment_windows(
            experiment_id=UUID(str(experiment["id"])),
        )
        hypothesis = discover_walk_forward_hypothesis(
            experiment=experiment, windows=windows,
        )
        if hypothesis is None:
            result["ineligible"] += 1
            continue
        outcome = await ledger.insert_with_quota(
            hypothesis, max_per_24h=daily_limit,
        )
        result[outcome] += 1
        if outcome == "quota_blocked":
            break
    return result


def build_default_historical_research_discovery(*, database_url: str) -> tuple[Any, Any]:
    return (
        PostgresResearchResultsRepository(database_url=database_url),
        PostgresHistoricalHypothesisLedger(database_url=database_url),
    )
