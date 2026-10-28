from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, AsyncIterator
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.domain.models import TradeAction
from app.services.agent_strategy import evaluate_agent_signal
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    evaluate_registered_strategy,
    get_strategy_definition,
    reference_price_from_snapshots,
    required_timeframes_for_genome,
)


ZERO = Decimal("0")
HUNDRED = Decimal("100")
SHADOW_POLICY_VERSION = "paper-shadow-v1"
SHADOW_EVALUATOR_VERSION = "paper-shadow-signal-quality-v1"
# S4 step B: a result that also carries the run's ledger evidence
# (comparison_metrics.shadow_ledger) for the ledger gate.
SHADOW_LEDGER_EVALUATOR_VERSION = "paper-shadow-ledger-gate-v1"

# Decision 2026-10-20: a daily strategy is shadowed on daily decisions.
# A challenger whose every required timeframe is daily or longer gets one
# observation per symbol per UTC day (the first Intelligence run at least
# DAILY_SHADOW_OFFSET_MINUTES after midnight, once the daily candle has
# closed and been stored), scored on the 24-hour forward return, with its
# own floors. Frozen into the run's config_snapshot; Promotion Gate reads
# the floors from there.
DAILY_SHADOW_POLICY_VERSION = "paper-shadow-daily-v1"
DAILY_SHADOW_MIN_TIMEFRAME_MINUTES = 1440
DAILY_SHADOW_OBSERVATION_INTERVAL_MINUTES = 1440
DAILY_SHADOW_OFFSET_MINUTES = 60
DAILY_SHADOW_FORWARD_HORIZON_MINUTES = 1440
DAILY_SHADOW_MIN_OBSERVATIONS = 60
DAILY_SHADOW_MIN_ACTIONABLE_SIGNALS = 10


def daily_shadow_profile(genome: dict[str, Any]) -> dict[str, Any] | None:
    """The daily Shadow profile for a daily challenger genome, or None."""
    if not isinstance(genome, dict):
        return None
    try:
        timeframes = required_timeframes_for_genome(genome)
    except ValueError:
        return None
    if not timeframes or min(timeframes) < DAILY_SHADOW_MIN_TIMEFRAME_MINUTES:
        return None
    return {
        "shadow_policy_version": DAILY_SHADOW_POLICY_VERSION,
        "observation_interval_minutes": (
            DAILY_SHADOW_OBSERVATION_INTERVAL_MINUTES
        ),
        "observation_offset_minutes": DAILY_SHADOW_OFFSET_MINUTES,
        "forward_horizon_minutes": DAILY_SHADOW_FORWARD_HORIZON_MINUTES,
        "min_observations": DAILY_SHADOW_MIN_OBSERVATIONS,
        "min_actionable_signals_per_side": (
            DAILY_SHADOW_MIN_ACTIONABLE_SIGNALS
        ),
        "challenger_timeframes": sorted(timeframes),
    }


def observation_bucket(
    config: dict[str, Any],
    observed_at: datetime,
) -> tuple[datetime, datetime] | None:
    """The [start, end) bucket that may hold one observation, or None.

    None for the default Shadow (every Intelligence run is observed).
    """
    interval = int(config.get("observation_interval_minutes") or 0)
    if interval <= 0:
        return None
    offset = timedelta(minutes=int(config.get("observation_offset_minutes") or 0))
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    shifted = observed_at - offset - epoch
    step = timedelta(minutes=interval)
    start = epoch + offset + step * (shifted // step)
    return start, start + step


class PaperShadowError(RuntimeError):
    pass


def _d(value: Any, default: str = "0") -> Decimal:
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal(default)


def _metric(value: Decimal) -> str:
    return str(value.quantize(Decimal("0.00000001")))


def _signal_payload(signal: Any, reference_price: Decimal) -> dict[str, Any]:
    action = (
        signal.action.value
        if isinstance(signal.action, TradeAction)
        else str(signal.action)
    ).upper()
    return {
        "action": action,
        "confidence": _metric(_d(signal.confidence)),
        "score": _metric(_d(signal.score)),
        "rationale": str(signal.rationale),
        "snapshot": signal.snapshot,
        "reference_price_usd": _metric(reference_price),
    }


def evaluate_shadow_signal(
    *,
    genome: dict[str, Any],
    symbol: str,
    intelligence_run: dict[str, Any],
    feature_history_result: dict[str, Any] | None = None,
    runtime_score_normalization: str | None = None,
) -> dict[str, Any]:
    """Evaluate a strategy on the same point-in-time inputs as PAPER.

    ``runtime_score_normalization`` is the PAPER setting, so a
    weighted_signal_v1 Champion is scored exactly as the colony scores it.
    """

    quant_context = intelligence_run.get("quant_context") or {}
    snapshots = quant_context.get(symbol) or {}
    if not isinstance(snapshots, dict) or not snapshots:
        raise PaperShadowError(
            f"Shadow evaluation is missing quant context for {symbol}"
        )

    reference_price = reference_price_from_snapshots(snapshots)
    if reference_price <= ZERO:
        raise PaperShadowError(
            f"Shadow evaluation has no positive reference price for {symbol}"
        )

    history_result = feature_history_result or {
        "ok": True,
        "required": False,
        "feature_history": {},
        "audit": None,
    }
    if (
        history_result.get("required") is True
        and history_result.get("ok") is not True
    ):
        return {
            "action": "HOLD",
            "confidence": "0.00000000",
            "score": "0.00000000",
            "rationale": (
                "PAPER Shadow feature_history blocked="
                f"{history_result.get('reason') or 'unknown'}"
            ),
            "snapshot": {
                "strategy_type": str(
                    genome.get("strategy_type")
                    or WEIGHTED_SIGNAL_V1.strategy_type
                ),
                "entry_allowed": False,
                "failed_gate": "feature_history",
                "paper_shadow_feature_history": (
                    history_result.get("audit")
                ),
            },
            "reference_price_usd": _metric(reference_price),
        }

    feature_history = (
        history_result.get("feature_history")
        if history_result.get("ok") is True
        else None
    )
    definition = get_strategy_definition(genome)
    if definition.strategy_type == WEIGHTED_SIGNAL_V1.strategy_type:
        signal = evaluate_agent_signal(
            genome=genome,
            symbol=symbol,
            intelligence_run=intelligence_run,
            runtime_score_normalization=runtime_score_normalization,
        )
    else:
        signal = evaluate_registered_strategy(
            genome=genome,
            snapshots=snapshots,
            current_price=reference_price,
            feature_history=feature_history,
        )
        if signal is None:
            raise PaperShadowError(
                f"No shadow evaluator for {definition.strategy_type}"
            )

    payload = _signal_payload(signal, reference_price)
    audit = history_result.get("audit")
    if isinstance(audit, dict):
        payload["snapshot"] = {
            **payload["snapshot"],
            "paper_shadow_feature_history": audit,
        }
    return payload


def _mean(values: list[Decimal]) -> Decimal | None:
    if not values:
        return None
    return sum(values, ZERO) / Decimal(len(values))


def signal_quality_metrics(
    rows: list[dict[str, Any]],
    *,
    decision_key: str,
) -> dict[str, Any]:
    action_counts = {
        "BUY": 0,
        "SELL": 0,
        "HOLD": 0,
    }
    action_quality: list[Decimal] = []
    buy_returns: list[Decimal] = []
    sell_avoided_returns: list[Decimal] = []
    hold_returns: list[Decimal] = []
    positive_actions = 0

    for row in rows:
        decision = row.get(decision_key) or {}
        action = str(decision.get("action") or "HOLD").upper()
        if action not in action_counts:
            action = "HOLD"
        action_counts[action] += 1

        forward_return = _d(row.get("forward_return_pct"))
        if action == "BUY":
            quality = forward_return
            buy_returns.append(forward_return)
        elif action == "SELL":
            quality = -forward_return
            sell_avoided_returns.append(-forward_return)
        else:
            hold_returns.append(forward_return)
            continue

        action_quality.append(quality)
        if quality > ZERO:
            positive_actions += 1

    quality_mean = _mean(action_quality)
    buy_mean = _mean(buy_returns)
    sell_mean = _mean(sell_avoided_returns)
    hold_mean = _mean(hold_returns)
    actionable = len(action_quality)

    return {
        "observation_count": len(rows),
        "buy_signals": action_counts["BUY"],
        "sell_signals": action_counts["SELL"],
        "hold_signals": action_counts["HOLD"],
        "actionable_signals": actionable,
        "action_quality_sample_size": actionable,
        "mean_action_quality_pct": (
            _metric(quality_mean)
            if quality_mean is not None
            else None
        ),
        "positive_action_rate_pct": (
            _metric(
                Decimal(positive_actions)
                / Decimal(actionable)
                * HUNDRED
            )
            if actionable
            else None
        ),
        "mean_forward_return_on_buy_pct": (
            _metric(buy_mean)
            if buy_mean is not None
            else None
        ),
        "mean_avoided_return_on_sell_pct": (
            _metric(sell_mean)
            if sell_mean is not None
            else None
        ),
        "mean_forward_return_on_hold_pct": (
            _metric(hold_mean)
            if hold_mean is not None
            else None
        ),
    }


def compare_signal_quality(
    rows: list[dict[str, Any]],
    *,
    champion_metrics: dict[str, Any],
    challenger_metrics: dict[str, Any],
) -> dict[str, Any]:
    disagreements = 0
    for row in rows:
        champion = str(
            (row.get("champion_decision") or {}).get("action") or "HOLD"
        ).upper()
        challenger = str(
            (row.get("challenger_decision") or {}).get("action") or "HOLD"
        ).upper()
        if champion != challenger:
            disagreements += 1

    def delta(key: str) -> str | None:
        left = challenger_metrics.get(key)
        right = champion_metrics.get(key)
        if left is None or right is None:
            return None
        return _metric(_d(left) - _d(right))

    return {
        "observation_count": len(rows),
        "disagreement_count": disagreements,
        "disagreement_rate_pct": (
            _metric(
                Decimal(disagreements)
                / Decimal(len(rows))
                * HUNDRED
            )
            if rows
            else "0.00000000"
        ),
        "mean_action_quality_delta_pct": delta(
            "mean_action_quality_pct"
        ),
        "positive_action_rate_delta_pct": delta(
            "positive_action_rate_pct"
        ),
        "actionable_signal_count_delta": (
            int(challenger_metrics["actionable_signals"])
            - int(champion_metrics["actionable_signals"])
        ),
        "descriptive_only": True,
        "promotion_authority": False,
        "automatic_winner_selection": False,
    }


class PostgresPaperShadowRepository:
    def __init__(self, *, database_url: str) -> None:
        if not database_url:
            raise ValueError("DATABASE_URL is required for PAPER Shadow")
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

    async def ensure_incumbent_champion(
        self,
    ) -> dict[str, Any] | None:
        """Seed the first Champion from the best normalized active PAPER agent."""

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("paper-shadow-champion-seed-v1",),
                    )
                    await cur.execute(
                        """
                        select
                          sv.*,
                          ch.id as champion_history_id,
                          ch.action as champion_action,
                          ch.created_at as champion_since
                        from public.champion_history ch
                        join public.strategy_versions sv
                          on sv.id = ch.strategy_version_id
                        order by ch.created_at desc, ch.id desc
                        limit 1
                        """
                    )
                    existing = await cur.fetchone()
                    if existing is not None:
                        return dict(existing)

                    await cur.execute(
                        """
                        select
                          a.*,
                          coalesce(ev.reliable_episodes, 0)::integer
                            as reliable_lifecycle_episodes
                        from public.agents a
                        left join lateral (
                          select count(*) as reliable_episodes
                          from public.trade_learning_outcomes tlo
                          where tlo.agent_id = a.id
                            and tlo.lifecycle_evidence_reliable = true
                        ) ev on true
                        where a.status = 'active'
                          and a.execution_mode = 'paper'
                          and coalesce(a.execution_halted, false) = false
                          and coalesce(a.lifecycle_state, 'ACTIVE') = 'ACTIVE'
                        order by
                          (
                            coalesce(ev.reliable_episodes, 0) > 0
                          ) desc,
                          (
                            a.net_equity_usd
                            / nullif(a.birth_capital_usd, 0)
                          ) desc,
                          coalesce(ev.reliable_episodes, 0) desc,
                          a.born_at asc,
                          a.id asc
                        limit 1
                        """
                    )
                    agent = await cur.fetchone()
                    if agent is None:
                        return None
                    agent = dict(agent)
                    genome = (
                        agent.get("genome")
                        if isinstance(agent.get("genome"), dict)
                        else {}
                    )
                    if not genome:
                        raise PaperShadowError(
                            "Incumbent PAPER agent has no genome"
                        )
                    strategy_type = get_strategy_definition(
                        genome
                    ).strategy_type
                    lineage = (
                        "paper-incumbent:"
                        + str(agent.get("lineage") or agent["id"])
                    )
                    version = f"agent-{agent['id']}"
                    provenance = {
                        "shadow_policy_version": SHADOW_POLICY_VERSION,
                        "seed_source": "active_paper_agent",
                        "source_agent_id": str(agent["id"]),
                        "source_agent_lineage": str(
                            agent.get("lineage") or ""
                        ),
                        "birth_capital_usd": str(
                            agent.get("birth_capital_usd")
                        ),
                        "net_equity_usd": str(
                            agent.get("net_equity_usd")
                        ),
                        "normalized_net_equity": str(
                            _d(agent.get("net_equity_usd"))
                            / _d(agent.get("birth_capital_usd"), "1")
                        ),
                        "reliable_lifecycle_episodes": int(
                            agent.get("reliable_lifecycle_episodes") or 0
                        ),
                        "selection_rule": (
                            "prefer_reliable_lifecycle_evidence_then_"
                            "highest_normalized_net_equity_"
                            "active_unhalted_paper_agent"
                        ),
                        "execution_authority": False,
                    }

                    await cur.execute(
                        """
                        insert into public.strategy_versions (
                          lineage,
                          version,
                          strategy_type,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s)
                        on conflict (lineage, version) do nothing
                        returning *
                        """,
                        (
                            lineage,
                            version,
                            strategy_type,
                            Jsonb(genome),
                            Jsonb(provenance),
                        ),
                    )
                    strategy_version = await cur.fetchone()
                    if strategy_version is None:
                        await cur.execute(
                            """
                            select *
                            from public.strategy_versions
                            where lineage = %s and version = %s
                            """,
                            (lineage, version),
                        )
                        strategy_version = await cur.fetchone()
                    if strategy_version is None:
                        raise PaperShadowError(
                            "Incumbent Strategy Version was not persisted"
                        )
                    strategy_version = dict(strategy_version)

                    await cur.execute(
                        """
                        insert into public.champion_history (
                          strategy_version_id,
                          action,
                          reason_code,
                          reason_details,
                          provenance
                        )
                        values (%s, 'seeded', 'paper_incumbent_seed', %s, %s)
                        returning id, created_at
                        """,
                        (
                            strategy_version["id"],
                            Jsonb(
                                {
                                    "source_agent_id": str(agent["id"]),
                                    "selection_rule": provenance[
                                        "selection_rule"
                                    ],
                                }
                            ),
                            Jsonb(provenance),
                        ),
                    )
                    history = await cur.fetchone()
                    return {
                        **strategy_version,
                        "champion_history_id": history["id"],
                        "champion_action": "seeded",
                        "champion_since": history["created_at"],
                    }
        except PaperShadowError:
            raise
        except Exception as exc:
            raise PaperShadowError(
                f"Champion seed/read failed: {exc}"
            ) from exc

    async def start_next_shadow_run(
        self,
        *,
        champion_strategy_version_id: UUID,
        symbols: list[str],
        forward_horizon_minutes: int,
        min_observations: int,
        challenger_id: UUID | None = None,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        "select pg_advisory_xact_lock(hashtext(%s))",
                        ("paper-shadow-start-v2",),
                    )
                    candidate_filter = (
                        "and c.id = %s"
                        if challenger_id is not None
                        else ""
                    )
                    params: tuple[Any, ...] = (
                        (challenger_id,)
                        if challenger_id is not None
                        else ()
                    )
                    await cur.execute(
                        f"""
                        select
                          c.id as challenger_id,
                          c.strategy_version_id,
                          c.provenance as challenger_provenance,
                          sv.config_snapshot as challenger_config,
                          sv.strategy_type as challenger_strategy_type,
                          latest.event_type as latest_challenger_event,
                          pd.id as previous_evaluation_id,
                          pd.decision as previous_decision,
                          pd.reason_codes as previous_reason_codes,
                          pd.created_at as previous_evaluated_at,
                          previous_run.id as previous_shadow_run_id,
                          previous_run.config_snapshot
                            as previous_shadow_config
                        from public.challengers c
                        join public.strategy_versions sv
                          on sv.id = c.strategy_version_id
                        join lateral (
                          select ce.event_type
                          from public.challenger_events ce
                          where ce.challenger_id = c.id
                          order by ce.created_at desc, ce.id desc
                          limit 1
                        ) latest on true
                        left join lateral (
                          select d.*
                          from public.promotion_gate_decisions d
                          where d.challenger_id = c.id
                          order by
                            d.evaluation_sequence_number desc,
                            d.id desc
                          limit 1
                        ) pd on true
                        left join lateral (
                          select psr.*
                          from public.paper_shadow_runs psr
                          where psr.challenger_id = c.id
                          order by psr.created_at desc, psr.id desc
                          limit 1
                        ) previous_run on true
                        where (
                          (
                            latest.event_type = 'marked_eligible'
                            and previous_run.id is null
                          )
                          or (
                            latest.event_type = 'promotion_invalidated'
                            and pd.decision = 'INVALIDATED'
                            and not exists (
                              select 1
                              from public.paper_shadow_runs newer
                              where newer.challenger_id = c.id
                                and newer.created_at > pd.created_at
                            )
                          )
                          or (
                            latest.event_type = 'promotion_deferred'
                            and pd.decision = 'DEFERRED'
                            and (
                              pd.reason_codes
                              ?| array[
                                'insufficient_observations',
                                'insufficient_actionable_signals',
                                'incomplete_shadow_metrics',
                                'missing_shadow_ledger'
                              ]
                            )
                            and not exists (
                              select 1
                              from public.paper_shadow_runs newer
                              where newer.challenger_id = c.id
                                and newer.created_at > pd.created_at
                            )
                          )
                        )
                          and not exists (
                            select 1
                            from public.paper_shadow_runs active_run
                            join lateral (
                              select pe.event_type
                              from public.paper_shadow_events pe
                              where pe.paper_shadow_run_id = active_run.id
                              order by pe.created_at desc, pe.id desc
                              limit 1
                            ) active_event on true
                            where active_run.challenger_id = c.id
                              and active_event.event_type = 'started'
                          )
                          {candidate_filter}
                        order by c.created_at asc, c.id asc
                        for update of c skip locked
                        limit 1
                        """,
                        params,
                    )
                    candidate = await cur.fetchone()
                    if candidate is None:
                        return None
                    candidate = dict(candidate)

                    previous_decision = str(
                        candidate.get("previous_decision") or ""
                    )
                    previous_config = (
                        candidate.get("previous_shadow_config")
                        if isinstance(
                            candidate.get("previous_shadow_config"),
                            dict,
                        )
                        else {}
                    )
                    daily = daily_shadow_profile(
                        candidate.get("challenger_config") or {}
                    )
                    base_min_observations = (
                        daily["min_observations"]
                        if daily is not None
                        else min_observations
                    )
                    effective_min_observations = base_min_observations
                    retry_kind: str | None = None
                    if previous_decision == "DEFERRED":
                        previous_min = int(
                            previous_config.get("min_observations")
                            or base_min_observations
                        )
                        effective_min_observations = max(
                            base_min_observations,
                            previous_min + base_min_observations,
                        )
                        retry_kind = "deferred_more_shadow_evidence"
                    elif previous_decision == "INVALIDATED":
                        retry_kind = "invalidated_new_champion_baseline"

                    config_snapshot = {
                        "shadow_policy_version": SHADOW_POLICY_VERSION,
                        "evaluator_version": SHADOW_EVALUATOR_VERSION,
                        "symbols": symbols,
                        "forward_horizon_minutes": (
                            forward_horizon_minutes
                        ),
                        "min_observations": effective_min_observations,
                        "base_min_observations": base_min_observations,
                        "retry_kind": retry_kind,
                        "result_semantics": "signal_quality_descriptive_only",
                    }
                    if daily is not None:
                        config_snapshot.update(
                            {
                                key: value
                                for key, value in daily.items()
                                if key != "min_observations"
                            }
                        )
                    provenance = {
                        "execution_authority": False,
                        "additional_ai_provider_calls": 0,
                        "automatic_promotion": False,
                        "previous_evaluation_id": (
                            candidate.get("previous_evaluation_id")
                        ),
                        "previous_shadow_run_id": (
                            str(candidate["previous_shadow_run_id"])
                            if candidate.get("previous_shadow_run_id")
                            else None
                        ),
                        "previous_promotion_decision": (
                            previous_decision or None
                        ),
                        "previous_reason_codes": (
                            candidate.get("previous_reason_codes") or []
                        ),
                        "retry_kind": retry_kind,
                        "challenger_provenance": (
                            candidate.get("challenger_provenance") or {}
                        ),
                    }
                    await cur.execute(
                        """
                        insert into public.paper_shadow_runs (
                          challenger_id,
                          champion_strategy_version_id,
                          challenger_strategy_version_id,
                          execution_authority,
                          config_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, false, %s, %s)
                        returning *
                        """,
                        (
                            candidate["challenger_id"],
                            champion_strategy_version_id,
                            candidate["strategy_version_id"],
                            Jsonb(config_snapshot),
                            Jsonb(provenance),
                        ),
                    )
                    run = dict(await cur.fetchone())

                    await cur.execute(
                        """
                        insert into public.paper_shadow_events (
                          paper_shadow_run_id,
                          event_type,
                          details
                        )
                        values (%s, 'started', %s)
                        """,
                        (
                            run["id"],
                            Jsonb(
                                {
                                    "shadow_policy_version": (
                                        config_snapshot[
                                            "shadow_policy_version"
                                        ]
                                    ),
                                    "execution_authority": False,
                                    "retry_kind": retry_kind,
                                    "previous_evaluation_id": (
                                        candidate.get(
                                            "previous_evaluation_id"
                                        )
                                    ),
                                }
                            ),
                        ),
                    )
                    await cur.execute(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          source,
                          source_ref,
                          reason_details
                        )
                        values (
                          %s, 'shadow_started', 'paper_shadow', %s, %s
                        )
                        """,
                        (
                            candidate["challenger_id"],
                            Jsonb(
                                {
                                    "paper_shadow_run_id": str(run["id"]),
                                    "previous_evaluation_id": (
                                        candidate.get(
                                            "previous_evaluation_id"
                                        )
                                    ),
                                }
                            ),
                            Jsonb(
                                {
                                    "execution_authority": False,
                                    "automatic_promotion": False,
                                    "retry_kind": retry_kind,
                                    "min_observations": (
                                        effective_min_observations
                                    ),
                                }
                            ),
                        ),
                    )
                    return run
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow start failed: {exc}"
            ) from exc

    async def list_active_runs(self) -> list[dict[str, Any]]:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select
                          psr.*,
                          csv.config_snapshot as challenger_config,
                          csv.strategy_type as challenger_strategy_type,
                          psv.config_snapshot as champion_config,
                          psv.strategy_type as champion_strategy_type
                        from public.paper_shadow_runs psr
                        join public.strategy_versions csv
                          on csv.id = psr.challenger_strategy_version_id
                        join public.strategy_versions psv
                          on psv.id = psr.champion_strategy_version_id
                        join lateral (
                          select pe.event_type
                          from public.paper_shadow_events pe
                          where pe.paper_shadow_run_id = psr.id
                          order by pe.created_at desc, pe.id desc
                          limit 1
                        ) latest on true
                        where latest.event_type = 'started'
                        order by psr.created_at asc, psr.id asc
                        """
                    )
                    return [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
        except Exception as exc:
            raise PaperShadowError(
                f"Active PAPER Shadow read failed: {exc}"
            ) from exc

    async def append_observation_if_new(
        self,
        *,
        paper_shadow_run_id: UUID,
        intelligence_run_id: UUID,
        observed_at: datetime,
        symbol: str,
        market_regime: dict[str, Any],
        champion_decision: dict[str, Any],
        challenger_decision: dict[str, Any],
        cost_snapshot: dict[str, Any],
        provenance: dict[str, Any],
        bucket: tuple[datetime, datetime] | None = None,
    ) -> bool:
        """Append an observation unless one exists for this run and input.

        With ``bucket`` (daily Shadow) at most one observation per run and
        symbol falls in ``[start, end)``; the check and the insert share one
        transaction under a per-run advisory lock.
        """
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    if bucket is not None:
                        await cur.execute(
                            "select pg_advisory_xact_lock(hashtext(%s))",
                            (f"paper-shadow-bucket:{paper_shadow_run_id}",),
                        )
                        await cur.execute(
                            """
                            select 1
                            from public.paper_shadow_observations
                            where paper_shadow_run_id = %s
                              and symbol = %s
                              and observed_at >= %s
                              and observed_at < %s
                            limit 1
                            """,
                            (
                                paper_shadow_run_id,
                                symbol,
                                bucket[0],
                                bucket[1],
                            ),
                        )
                        if await cur.fetchone() is not None:
                            return False
                    await cur.execute(
                        """
                        insert into public.paper_shadow_observations (
                          paper_shadow_run_id,
                          intelligence_run_id,
                          observed_at,
                          symbol,
                          market_regime,
                          champion_decision,
                          challenger_decision,
                          realized_outcome,
                          cost_snapshot,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, '{}'::jsonb, %s, %s)
                        on conflict (
                          paper_shadow_run_id,
                          intelligence_run_id,
                          symbol
                        ) where intelligence_run_id is not null
                        do nothing
                        returning id
                        """,
                        (
                            paper_shadow_run_id,
                            intelligence_run_id,
                            observed_at,
                            symbol,
                            Jsonb(market_regime),
                            Jsonb(champion_decision),
                            Jsonb(challenger_decision),
                            Jsonb(cost_snapshot),
                            Jsonb(provenance),
                        ),
                    )
                    return await cur.fetchone() is not None
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow observation persistence failed: {exc}"
            ) from exc

    async def build_result_if_ready(
        self,
        *,
        paper_shadow_run_id: UUID,
        forward_horizon_minutes: int,
        min_observations: int,
    ) -> dict[str, Any] | None:
        if forward_horizon_minutes <= 0 or min_observations <= 0:
            raise ValueError(
                "PAPER Shadow horizon and observation minimum must be positive"
            )

        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(minutes=forward_horizon_minutes)
        )
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.paper_shadow_observations
                        where paper_shadow_run_id = %s
                          and observed_at <= %s
                        order by observed_at asc, id asc
                        limit %s
                        """,
                        (
                            paper_shadow_run_id,
                            cutoff,
                            min_observations,
                        ),
                    )
                    observations = [
                        dict(row)
                        for row in await cur.fetchall()
                    ]
                    if len(observations) < min_observations:
                        return None

                    matured: list[dict[str, Any]] = []
                    for observation in observations:
                        target = (
                            observation["observed_at"]
                            + timedelta(
                                minutes=forward_horizon_minutes
                            )
                        )
                        await cur.execute(
                            """
                            select id, completed_at, quant_context
                            from public.intelligence_runs
                            where status = 'completed'
                              and completed_at >= %s
                              and %s = any(symbols)
                            order by completed_at asc, id asc
                            limit 1
                            """,
                            (target, observation["symbol"]),
                        )
                        forward_run = await cur.fetchone()
                        if forward_run is None:
                            return None
                        quant_context = (
                            forward_run.get("quant_context") or {}
                        )
                        snapshots = quant_context.get(
                            observation["symbol"]
                        ) or {}
                        if not isinstance(snapshots, dict):
                            return None
                        forward_price = reference_price_from_snapshots(
                            snapshots
                        )
                        current_price = _d(
                            (
                                observation.get("challenger_decision")
                                or {}
                            ).get("reference_price_usd")
                        )
                        if current_price <= ZERO or forward_price <= ZERO:
                            return None
                        forward_return = (
                            (forward_price / current_price) - Decimal("1")
                        ) * HUNDRED
                        matured.append(
                            {
                                **observation,
                                "forward_intelligence_run_id": (
                                    str(forward_run["id"])
                                ),
                                "forward_observed_at": (
                                    forward_run["completed_at"]
                                ),
                                "forward_price_usd": _metric(
                                    forward_price
                                ),
                                "forward_return_pct": _metric(
                                    forward_return
                                ),
                            }
                        )

                    champion_metrics = signal_quality_metrics(
                        matured,
                        decision_key="champion_decision",
                    )
                    challenger_metrics = signal_quality_metrics(
                        matured,
                        decision_key="challenger_decision",
                    )
                    comparison = compare_signal_quality(
                        matured,
                        champion_metrics=champion_metrics,
                        challenger_metrics=challenger_metrics,
                    )
                    return {
                        "champion_metrics": champion_metrics,
                        "challenger_metrics": challenger_metrics,
                        "comparison_metrics": {
                            **comparison,
                            "forward_horizon_minutes": (
                                forward_horizon_minutes
                            ),
                        },
                        "observation_start": matured[0]["observed_at"],
                        "observation_end": matured[-1]["observed_at"],
                        "provenance": {
                            "shadow_policy_version": SHADOW_POLICY_VERSION,
                            "evaluator_version": SHADOW_EVALUATOR_VERSION,
                            "forward_horizon_minutes": (
                                forward_horizon_minutes
                            ),
                            "observation_ids": [
                                row["id"] for row in matured
                            ],
                            "forward_intelligence_run_ids": [
                                row["forward_intelligence_run_id"]
                                for row in matured
                            ],
                            "descriptive_only": True,
                            "promotion_authority": False,
                            "additional_ai_provider_calls": 0,
                        },
                    }
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow result evaluation failed: {exc}"
            ) from exc

    async def complete_run(
        self,
        *,
        paper_shadow_run_id: UUID,
        result: dict[str, Any],
    ) -> bool:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select challenger_id
                        from public.paper_shadow_runs
                        where id = %s
                        """,
                        (paper_shadow_run_id,),
                    )
                    run = await cur.fetchone()
                    if run is None:
                        raise PaperShadowError(
                            "PAPER Shadow run is missing"
                        )

                    await cur.execute(
                        """
                        insert into public.paper_shadow_results (
                          paper_shadow_run_id,
                          evaluator_version,
                          observation_start,
                          observation_end,
                          champion_metrics,
                          challenger_metrics,
                          comparison_metrics,
                          provenance
                        )
                        values (%s, %s, %s, %s, %s, %s, %s, %s)
                        on conflict (
                          paper_shadow_run_id,
                          evaluator_version
                        ) do nothing
                        returning id
                        """,
                        (
                            paper_shadow_run_id,
                            result.get(
                                "evaluator_version", SHADOW_EVALUATOR_VERSION
                            ),
                            result["observation_start"],
                            result["observation_end"],
                            Jsonb(result["champion_metrics"]),
                            Jsonb(result["challenger_metrics"]),
                            Jsonb(result["comparison_metrics"]),
                            Jsonb(result["provenance"]),
                        ),
                    )
                    inserted = await cur.fetchone() is not None

                    await cur.execute(
                        """
                        insert into public.paper_shadow_events (
                          paper_shadow_run_id,
                          event_type,
                          details
                        )
                        select %s, 'completed', %s
                        where not exists (
                          select 1
                          from public.paper_shadow_events
                          where paper_shadow_run_id = %s
                            and event_type = 'completed'
                        )
                        """,
                        (
                            paper_shadow_run_id,
                            Jsonb(
                                {
                                    "evaluator_version": result.get(
                                        "evaluator_version",
                                        SHADOW_EVALUATOR_VERSION,
                                    ),
                                    "descriptive_only": True,
                                    "automatic_promotion": False,
                                }
                            ),
                            paper_shadow_run_id,
                        ),
                    )
                    await cur.execute(
                        """
                        insert into public.challenger_events (
                          challenger_id,
                          event_type,
                          source,
                          source_ref,
                          reason_details
                        )
                        select %s, 'shadow_completed', 'paper_shadow', %s, %s
                        where not exists (
                          select 1
                          from public.challenger_events
                          where challenger_id = %s
                            and event_type = 'shadow_completed'
                            and source_ref ->> 'paper_shadow_run_id' = %s
                        )
                        """,
                        (
                            run["challenger_id"],
                            Jsonb(
                                {
                                    "paper_shadow_run_id": str(
                                        paper_shadow_run_id
                                    ),
                                    "evaluator_version": result.get(
                                        "evaluator_version",
                                        SHADOW_EVALUATOR_VERSION,
                                    ),
                                }
                            ),
                            Jsonb(
                                {
                                    "descriptive_only": True,
                                    "automatic_promotion": False,
                                }
                            ),
                            run["challenger_id"],
                            # Once per run, not once per challenger: a
                            # follow-up run (after DEFERRED) must reach the
                            # Promotion Gate too.
                            str(paper_shadow_run_id),
                        ),
                    )
                    return inserted
        except PaperShadowError:
            raise
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow completion failed: {exc}"
            ) from exc

    # PAPER Shadow ledger (S4 step A, migration 120): the two virtual paper
    # accounts of a run, one step per side per Intelligence run.

    async def latest_ledger_step(
        self,
        *,
        paper_shadow_run_id: UUID,
        side: str,
    ) -> dict[str, Any] | None:
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select *
                        from public.paper_shadow_ledger_steps
                        where paper_shadow_run_id = %s and side = %s
                        order by id desc
                        limit 1
                        """,
                        (paper_shadow_run_id, side),
                    )
                    row = await cur.fetchone()
                    return dict(row) if row is not None else None
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow ledger read failed: {exc}"
            ) from exc

    async def ledger_candle_high_water(
        self,
        *,
        exchange: str,
        symbol: str,
        base_interval_minutes: int,
        opened_at: datetime,
        now: datetime,
    ) -> Decimal | None:
        """The highest high of base candles closed after ``opened_at`` and
        by ``now`` (the input of PAPER's ATR trail)."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        select max(c.high) as high_water
                        from public.market_candles c
                        where c.exchange = %s
                          and c.symbol = %s
                          and c.interval_minutes = %s
                          and c.open_time + make_interval(mins => %s) > %s
                          and c.open_time + make_interval(mins => %s) <= %s
                        """,
                        (
                            exchange,
                            symbol,
                            base_interval_minutes,
                            base_interval_minutes,
                            opened_at,
                            base_interval_minutes,
                            now,
                        ),
                    )
                    row = await cur.fetchone()
                    value = row["high_water"] if row is not None else None
                    return Decimal(str(value)) if value is not None else None
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow ledger candle read failed: {exc}"
            ) from exc

    async def record_ledger_step(
        self,
        *,
        paper_shadow_run_id: UUID,
        side: str,
        strategy_version_id: UUID,
        intelligence_run_id: UUID,
        stepped_at: datetime,
        state: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> bool:
        """Append one step and its events; False when the step exists."""
        from app.services.paper_shadow_ledger import net_equity

        net, positions_value = net_equity(state)
        risk_class = state.get("risk_class") or {}
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.paper_shadow_ledger_steps (
                          paper_shadow_run_id, side, strategy_version_id,
                          intelligence_run_id, stepped_at, ledger_version,
                          birth_capital_usd, cash_balance_usd,
                          positions_value_usd, net_equity_usd,
                          peak_net_equity_usd, realized_pnl_usd,
                          cumulative_exchange_fee_usd,
                          cumulative_slippage_cost_usd, open_positions,
                          closed_trades, risk_class, failed, prices, state
                        )
                        values (
                          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                          %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        on conflict (
                          paper_shadow_run_id, side, intelligence_run_id
                        ) do nothing
                        returning id
                        """,
                        (
                            paper_shadow_run_id,
                            side,
                            strategy_version_id,
                            intelligence_run_id,
                            stepped_at,
                            state["ledger_version"],
                            state["birth_capital_usd"],
                            state["cash_balance_usd"],
                            positions_value,
                            net,
                            state["peak_net_equity_usd"],
                            state["realized_pnl_usd"],
                            state["cumulative_exchange_fee_usd"],
                            state["cumulative_slippage_cost_usd"],
                            len(state.get("positions") or {}),
                            int(state["closed_trades"]),
                            risk_class.get("risk_class"),
                            bool(state.get("failed")),
                            Jsonb(state.get("prices") or {}),
                            Jsonb(state),
                        ),
                    )
                    step = await cur.fetchone()
                    if step is None:
                        return False
                    for event in events:
                        await cur.execute(
                            """
                            insert into public.paper_shadow_ledger_events (
                              step_id, paper_shadow_run_id, side,
                              event_kind, symbol, action, reason, quantity,
                              market_price_usd, fill_price_usd,
                              gross_notional_usd, exchange_fee_usd, fee_bps,
                              fee_source, slippage_cost_usd,
                              realized_pnl_usd, cash_balance_after_usd,
                              details, occurred_at
                            )
                            values (
                              %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                              %s, %s, %s, %s, %s, %s, %s, %s, %s
                            )
                            """,
                            (
                                step["id"],
                                paper_shadow_run_id,
                                side,
                                event["event_kind"],
                                event.get("symbol"),
                                event.get("action"),
                                event.get("reason"),
                                event.get("quantity"),
                                event.get("market_price_usd"),
                                event.get("fill_price_usd"),
                                event.get("gross_notional_usd"),
                                event.get("exchange_fee_usd"),
                                event.get("fee_bps"),
                                event.get("fee_source"),
                                event.get("slippage_cost_usd"),
                                event.get("realized_pnl_usd"),
                                event.get("cash_balance_after_usd"),
                                Jsonb(event.get("details") or {}),
                                event["occurred_at"],
                            ),
                        )
                    return True
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow ledger persistence failed: {exc}"
            ) from exc

    async def shadow_ledger_evidence(
        self,
        *,
        paper_shadow_run_id: UUID,
        challenger_strategy_version_id: UUID,
    ) -> dict[str, Any]:
        """The run's ledger evidence for the S4 step B gate
        (``shadow_ledger_gate.ledger_evidence``) with the Challenger's
        frozen contract (migration 121, written on first use)."""
        from app.services.shadow_ledger_gate import ledger_evidence
        from app.services.strategy_contract import ensure_strategy_contract

        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    contract = await ensure_strategy_contract(
                        cur, challenger_strategy_version_id
                    )
                    await cur.execute(
                        """
                        select id, side, stepped_at, net_equity_usd,
                               birth_capital_usd, closed_trades, failed, prices
                        from public.paper_shadow_ledger_steps
                        where paper_shadow_run_id = %s
                        order by id asc
                        """,
                        (paper_shadow_run_id,),
                    )
                    rows = [dict(row) for row in await cur.fetchall()]
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow ledger evidence read failed: {exc}"
            ) from exc
        return ledger_evidence(
            champion_steps=[row for row in rows if row["side"] == "champion"],
            challenger_steps=[row for row in rows if row["side"] == "challenger"],
            contract=contract,
        )


    async def reconcile_missing_completions(self) -> int:
        """Append the ``shadow_completed`` event a completed follow-up run
        never got (before the per-run fix, 2026-10-28, only a challenger's
        first completion was recorded, so the Promotion Gate never saw its
        later runs). Only for a challenger whose newest run is completed
        with a result and whose latest event is still ``shadow_started``;
        idempotent, append-only. Returns how many were appended."""
        try:
            async with self._connection() as conn:
                async with conn.cursor() as cur:
                    await cur.execute(
                        """
                        insert into public.challenger_events (
                          challenger_id, event_type, source, source_ref,
                          reason_details
                        )
                        select psr.challenger_id, 'shadow_completed',
                               'paper_shadow',
                               jsonb_build_object(
                                 'paper_shadow_run_id', psr.id::text,
                                 'evaluator_version', result.evaluator_version
                               ),
                               jsonb_build_object(
                                 'descriptive_only', true,
                                 'automatic_promotion', false,
                                 'reconciled_missing_completion', true
                               )
                          from public.paper_shadow_runs psr
                          join lateral (
                            select newest.id
                              from public.paper_shadow_runs newest
                             where newest.challenger_id = psr.challenger_id
                             order by newest.created_at desc, newest.id desc
                             limit 1
                          ) latest_run on latest_run.id = psr.id
                          join lateral (
                            select pe.event_type
                              from public.paper_shadow_events pe
                             where pe.paper_shadow_run_id = psr.id
                             order by pe.created_at desc, pe.id desc
                             limit 1
                          ) run_event on run_event.event_type = 'completed'
                          join lateral (
                            select r.evaluator_version
                              from public.paper_shadow_results r
                             where r.paper_shadow_run_id = psr.id
                             order by r.created_at desc, r.id desc
                             limit 1
                          ) result on true
                          join lateral (
                            select ce.event_type
                              from public.challenger_events ce
                             where ce.challenger_id = psr.challenger_id
                             order by ce.created_at desc, ce.id desc
                             limit 1
                          ) latest_event on latest_event.event_type = 'shadow_started'
                         where not exists (
                           select 1
                             from public.challenger_events done
                            where done.challenger_id = psr.challenger_id
                              and done.event_type = 'shadow_completed'
                              and done.source_ref ->> 'paper_shadow_run_id' = psr.id::text
                         )
                        """
                    )
                    return int(cur.rowcount or 0)
        except Exception as exc:
            raise PaperShadowError(
                f"PAPER Shadow completion reconciliation failed: {exc}"
            ) from exc
