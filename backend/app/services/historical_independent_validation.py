"""Prospective-only admission boundary for historically discovered hypotheses.

Historical walk-forward windows are hypothesis-generation evidence, NEVER
independent validation. This preflight deliberately cannot enqueue a job:
the existing parameter-genome runner has no provenance-specific historical
range override, and missing candle-integrity/candidate evidence must block.
It identifies the exact temporal and validation requirements before any
future integration into the canonical Research/Challenger chain.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, time, timedelta, timezone
from hashlib import sha256
import json
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.services.research_results_repository import PostgresResearchResultsRepository
from app.services.historical_candidate_precommit import verify_persisted_precommit
from app.services.historical_prospective_validation_contract import (
    build_source_pinned_validation_contract,
)
from app.services.historical_prospective_data_quality import (
    audit_complete_utc_day,
    MAX_CANDLES_PER_INTERVAL,
)


PREFLIGHT_VERSION = "historical-independent-validation-preflight-v1"
MAX_HYPOTHESES_PER_SCAN = 10
REQUIRED_INTERVALS_MINUTES = (1, 5)


def _utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


def _blocked(reason: str, *, source_id: str = "") -> dict[str, Any]:
    return {
        "version": PREFLIGHT_VERSION,
        "status": "blocked",
        "reason": reason,
        "source_experiment_id": source_id,
        "target_validation_track": "existing_parameter_genome",
        "historical_jobs_started": 0,
        "candidate_created": False,
        "execution_authority": False,
        "paper_authority": False,
        "live_authority": False,
        "eligible_for_validation_queue": False,
    }


def build_independent_validation_preflight(
    *,
    hypothesis: dict[str, Any],
    source_experiment: dict[str, Any] | None,
    precommit: dict[str, Any] | None,
    latest_by_interval: dict[int, datetime | None],
    train_days: int,
    test_days: int,
    min_windows: int,
    embargo_days: int,
) -> dict[str, Any]:
    """Return a deterministic prospective plan or a precise blocker.

    Data newer than both (1) the entire parent experiment's evaluation end
    and (2) hypothesis creation time is required. Selection from any earlier
    period is forever contaminated by discovery, even if not present in the
    source's test windows. The result authorizes no backtest or candidate.
    """
    source_id = str(hypothesis.get("source_experiment_id") or "")
    if (
        not hypothesis.get("id")
        or not source_id
        or not isinstance(hypothesis.get("evidence"), dict)
        or not isinstance(hypothesis.get("proposal"), dict)
        or not isinstance(source_experiment, dict)
    ):
        return _blocked("missing_hypothesis_or_source", source_id=source_id)
    evidence = hypothesis["evidence"]
    proposal = hypothesis["proposal"]
    if (
        str(source_experiment.get("id") or "") != source_id
        or source_experiment.get("status") != "completed"
        or source_experiment.get("experiment_type") != "walk_forward"
        or hypothesis.get("strategy_type") != source_experiment.get("strategy_type")
        or hypothesis.get("symbol") != source_experiment.get("symbol")
        or str(hypothesis.get("lineage") or "") != str(source_experiment.get("lineage") or "")
        or hypothesis.get("hypothesis_kind")
        != "retrospective_regime_underperformance"
        or evidence.get("source_reuse_as_holdout_prohibited") is not True
        or evidence.get("retrospective_regime_labels_only") is not True
        or proposal.get("no_hindsight_regime_filter") is not True
        or proposal.get("precommitted_signal_required") is not True
        or proposal.get("status") != "unvalidated_research_hypothesis"
        or proposal.get("execution_authority") is not False
        or proposal.get("paper_authority") is not False
        or proposal.get("live_authority") is not False
    ):
        return _blocked("source_provenance_or_policy_mismatch", source_id=source_id)
    created_at = _utc(hypothesis.get("created_at"))
    recorded_end = _utc(evidence.get("source_evaluation_end"))
    proposal_end = _utc(proposal.get("independent_validation_after"))
    experiment_end = _utc(source_experiment.get("evaluation_end"))
    if (
        None in (created_at, recorded_end, proposal_end, experiment_end)
        or proposal_end != recorded_end
        or experiment_end < recorded_end
    ):
        return _blocked("unverifiable_source_temporal_boundary", source_id=source_id)
    if not verify_persisted_precommit(
        hypothesis=hypothesis, record=precommit,
    ):
        return _blocked("missing_or_invalid_frozen_candidate_precommit", source_id=source_id)
    committed_at = _utc(precommit.get("committed_at")) if precommit else None
    if committed_at is None or committed_at < created_at:
        return _blocked("unverifiable_precommit_temporal_boundary", source_id=source_id)
    if (
        type(train_days) is not int
        or type(test_days) is not int
        or type(min_windows) is not int
        or type(embargo_days) is not int
        or train_days < 1
        or test_days < 1
        or min_windows < 2
        or embargo_days < 0
    ):
        return _blocked("invalid_unchanged_validation_floors", source_id=source_id)

    # Discovery happens at hypothesis creation, not just at last source bar.
    # A full-day boundary also prevents replay of a partly observed day.
    cutoff = max(created_at, recorded_end, experiment_end, committed_at)
    independent_start = datetime.combine(
        cutoff.date() + timedelta(days=1), time.min, tzinfo=timezone.utc
    )
    days_per_half = (
        train_days
        + test_days * min_windows
        + embargo_days * min_windows
    )
    discovery_end = independent_start + timedelta(days=days_per_half)
    holdout_end = discovery_end + timedelta(days=days_per_half)
    identity = {
        "version": PREFLIGHT_VERSION,
        "hypothesis_id": str(hypothesis["id"]),
        "source_experiment_id": source_id,
        "start": independent_start.isoformat(),
        "discovery_end": discovery_end.isoformat(),
        "holdout_end": holdout_end.isoformat(),
        "source_hypothesis_fingerprint": str(
            hypothesis.get("identity_fingerprint") or ""
        ),
        "candidate_precommit_fingerprint": str(precommit["identity_fingerprint"]),
        "candidate_committed_at": committed_at.isoformat(),
    }
    plan = {
        **_blocked("waiting_for_new_independent_history", source_id=source_id),
        "hypothesis_id": str(hypothesis["id"]),
        "hypothesis_fingerprint": str(hypothesis.get("identity_fingerprint") or ""),
        "symbol": str(hypothesis["symbol"]),
        "strategy_type": str(hypothesis["strategy_type"]),
        "source_cutoff": cutoff.isoformat(),
        "candidate_precommit_id": str(precommit["id"]),
        "candidate_precommit_fingerprint": str(precommit["identity_fingerprint"]),
        "candidate_committed_at": committed_at.isoformat(),
        "candidate_parameter": str(precommit["parameter"]),
        "candidate_direction": str(precommit["direction"]),
        "candidate_parent_fingerprint": str(precommit["parent_genome_fingerprint"]),
        "candidate_child_fingerprint": str(precommit["child_genome_fingerprint"]),
        "independent_start": independent_start.isoformat(),
        "discovery_end": discovery_end.isoformat(),
        "holdout_end": holdout_end.isoformat(),
        "required_train_days": train_days,
        "required_test_days": test_days,
        "required_windows_per_half": min_windows,
        "required_embargo_days": embargo_days,
        "source_window_reuse_forbidden": True,
        "prospective_point_in_time_signal_required": True,
        "multi_trial_selection_evidence_required": True,
        "cost_aware_comparison_required": True,
        "regime_safety_required": True,
        "new_candle_integrity_proof_required": True,
        "frozen_candidate_parent_required": True,
        "runner_range_override_required": True,
        "protocol_fingerprint": sha256(
            json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "coverage": {},
    }
    for interval in REQUIRED_INTERVALS_MINUTES:
        latest = _utc(latest_by_interval.get(interval))
        plan["coverage"][str(interval)] = (
            latest.isoformat() if latest is not None else None
        )
        if latest is None or latest < holdout_end:
            return plan
    # A maximum timestamp is not a contiguous candle integrity audit.
    # In particular it must NEVER enable the existing runner, whose global
    # research period still includes the discovery/source evidence.
    return {
        **plan,
        "reason": "fresh_timestamps_not_continuity_or_candidate_proof",
        "status": "blocked",
    }


class PostgresHistoricalValidationPreflightRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        async with await AsyncConnection.connect(
            self.database_url, row_factory=dict_row,
        ) as conn:
            yield conn

    async def recent_hypotheses(self, limit: int = MAX_HYPOTHESES_PER_SCAN) -> list[dict[str, Any]]:
        if limit < 1 or limit > MAX_HYPOTHESES_PER_SCAN:
            raise ValueError("unbounded hypothesis scan not supported")
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select id, identity_fingerprint, source_experiment_id, "
                    "lineage, symbol, strategy_type, hypothesis_kind, "
                    "evidence, proposal, created_at "
                    "from public.historical_research_hypotheses "
                    "order by created_at asc, id asc limit %s",
                    (limit,),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def candidate_precommit(self, *, hypothesis_id: int) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.historical_research_candidate_precommits "
                    "where hypothesis_id = %s",
                    (hypothesis_id,),
                )
                row = await cur.fetchone()
                return dict(row) if row is not None else None

    async def bounded_historical_candle_day(
        self, *, symbol: str, interval: int, day_start: datetime,
    ) -> list[dict[str, Any]]:
        """One range-indexed UTC day, hard-capped at expected count + 1."""
        if interval not in REQUIRED_INTERVALS_MINUTES:
            raise ValueError("unsupported prospective candle interval")
        if (
            not isinstance(day_start, datetime) or day_start.tzinfo is None
            or day_start.utcoffset() != timedelta(0)
            or day_start.time() != time.min
        ):
            raise ValueError("candle integrity query requires full UTC day")
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select open_time, open, high, low, close, volume_base "
                    "from public.historical_candles "
                    "where exchange = %s and symbol = %s "
                    "and interval_minutes = %s "
                    "and open_time >= %s and open_time < %s "
                    "order by open_time asc limit %s",
                    (
                        "kraken", symbol, interval, day_start,
                        day_start + timedelta(days=1),
                        MAX_CANDLES_PER_INTERVAL[interval] + 1,
                    ),
                )
                return [dict(row) for row in await cur.fetchall()]

    async def latest_historical_candles(
        self, *, symbol: str,
    ) -> dict[int, datetime | None]:
        result: dict[int, datetime | None] = {}
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                for interval in REQUIRED_INTERVALS_MINUTES:
                    # Uses the existing (exchange,symbol,interval,open_time)
                    # index; does not count/scan millions of historical rows.
                    await cur.execute(
                        "select max(open_time) as latest "
                        "from public.historical_candles "
                        "where exchange = %s and symbol = %s "
                        "and interval_minutes = %s",
                        ("kraken", symbol, interval),
                    )
                    row = await cur.fetchone()
                    result[interval] = row["latest"] if row else None
        return result


async def run_independent_validation_preflight_once(
    *, settings: Any, hypotheses_repository: Any, research_repository: Any,
) -> dict[str, Any]:
    """Read-only bridge towards existing validation; never queue or trade."""
    hypotheses = await hypotheses_repository.recent_hypotheses()
    statuses: list[dict[str, Any]] = []
    latest_cache: dict[str, dict[int, datetime | None]] = {}
    for hypothesis in hypotheses:
        symbol = str(hypothesis.get("symbol") or "")
        if symbol not in latest_cache:
            latest_cache[symbol] = (
                await hypotheses_repository.latest_historical_candles(symbol=symbol)
            )
        experiment = await research_repository.get_experiment(
            experiment_id=hypothesis["source_experiment_id"],
        )
        precommit = await hypotheses_repository.candidate_precommit(
            hypothesis_id=int(hypothesis["id"]),
        )
        result = build_independent_validation_preflight(
                hypothesis=hypothesis,
                source_experiment=experiment,
                precommit=precommit,
                latest_by_interval=latest_cache[symbol],
                train_days=int(settings.research_walk_forward_train_days),
                test_days=int(settings.research_walk_forward_test_days),
                min_windows=int(settings.research_challenger_min_windows),
                embargo_days=int(settings.research_walk_forward_embargo_days),
        )
        if "protocol_fingerprint" in result:
            contract = build_source_pinned_validation_contract(
                preflight=result, precommit=precommit, settings=settings,
            )
            result["source_pinned_contract"] = contract
            # A single completed day only, after the source and candidate
            # cutoffs. This is a diagnostic and never admits the whole period.
            if contract["status"] == "prospective_contract_frozen_not_admitted":
                start = _utc(result["independent_start"])
                if start is not None:
                    end = start + timedelta(days=1)
                    coverage = latest_cache[symbol]
                    day_available = all(
                        _utc(coverage.get(interval)) is not None
                        and _utc(coverage[interval]) >= (
                            end - timedelta(minutes=interval)
                        )
                        for interval in REQUIRED_INTERVALS_MINUTES
                    )
                    if (
                        day_available
                        and datetime.now(timezone.utc) >= end + timedelta(minutes=5)
                        and hasattr(hypotheses_repository, "bounded_historical_candle_day")
                    ):
                        try:
                            day_rows = {
                                interval: await hypotheses_repository.bounded_historical_candle_day(
                                    symbol=symbol,
                                    interval=interval,
                                    day_start=start,
                                )
                                for interval in REQUIRED_INTERVALS_MINUTES
                            }
                            result["first_day_integrity_probe"] = (
                                audit_complete_utc_day(
                                    day_start=start, rows_by_interval=day_rows,
                                )
                            )
                        except Exception as exc:
                            result["first_day_integrity_probe"] = {
                                "status": "blocked",
                                "reason": "bounded_read_failed",
                                "error_type": type(exc).__name__,
                                "full_period_integrity_proven": False,
                                "queue_authority": False,
                            }
                    else:
                        result["first_day_integrity_probe"] = {
                            "status": "not_observed",
                            "reason": "waiting_for_complete_post_precommit_utc_day",
                            "full_period_integrity_proven": False,
                            "queue_authority": False,
                        }
        statuses.append(result)
    return {
        "reviewed": len(statuses),
        "waiting_for_history": sum(
            item["reason"] == "waiting_for_new_independent_history"
            for item in statuses
        ),
        "blocked": sum(item["status"] == "blocked" for item in statuses),
        "queued": 0,
        "jobs_started": 0,
        "protocols": statuses,
    }


def build_default_independent_preflight(*, database_url: str) -> tuple[Any, Any]:
    return (
        PostgresHistoricalValidationPreflightRepository(database_url=database_url),
        PostgresResearchResultsRepository(database_url=database_url),
    )
