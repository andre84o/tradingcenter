"""Immutable, explicit candidate precommit for historical research hypotheses.

This does not select a trade rule from a retrospective regime label. A
parameter and one changed child value must be explicitly provided and
frozen *before* a new independent validation period is observed. No
candidate/evolution queue, backtest, Risk Guard or PAPER/LIVE action occurs.
"""
from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from typing import Any, AsyncIterator

from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from app.services.knowledge_bank import canonical_fingerprint
from app.services.strategy_baseline import get_strategy_baseline
from app.services.strategy_parameter_registry import (
    AUTONOMOUS_FORBIDDEN_PARAMETERS,
    autonomous_sweep_policy,
)

PRECOMMIT_VERSION = "historical-prospective-candidate-precommit-v1"
# Only runtime keys with reproducible deterministic research semantics.
# Capital sizing, exposure, media/news/macro and regime hindsight are barred.
APPROVED_PARAMETERS = frozenset({
    "entry_threshold",
    "min_confidence",
    "exit_threshold",
    "stop_loss_pct",
    "take_profit_rr",
    "cooldown_minutes",
})


class HistoricalCandidatePrecommitBlocked(ValueError):
    pass


def _number(value: Any) -> Decimal:
    if value is None or isinstance(value, bool):
        raise HistoricalCandidatePrecommitBlocked("non_numeric_parameter_value")
    try:
        number = Decimal(str(value))
    except (ValueError, TypeError, InvalidOperation) as exc:
        raise HistoricalCandidatePrecommitBlocked("non_numeric_parameter_value") from exc
    if not number.is_finite():
        raise HistoricalCandidatePrecommitBlocked("non_finite_parameter_value")
    return number


def build_historical_candidate_precommit(
    *,
    hypothesis: dict[str, Any],
    parameter: str,
    direction: str,
    child_value: Any,
) -> dict[str, Any]:
    """Freeze one testable, bounded change of one canonical seed parameter.

    The caller names the parameter, direction and value explicitly; there is
    no hindsight-regime-to-parameter heuristic and no auto-pick of best trial.
    Source ledger hypotheses have no authority to mutate a running genome.
    """
    if (
        not hypothesis.get("id")
        or not hypothesis.get("source_experiment_id")
        or hypothesis.get("hypothesis_kind")
        != "retrospective_regime_underperformance"
        or not isinstance(hypothesis.get("evidence"), dict)
        or hypothesis["evidence"].get("source_reuse_as_holdout_prohibited") is not True
        or hypothesis.get("proposal", {}).get("status")
        != "unvalidated_research_hypothesis"
        or hypothesis.get("proposal", {}).get("paper_authority") is not False
        or hypothesis.get("proposal", {}).get("live_authority") is not False
    ):
        raise HistoricalCandidatePrecommitBlocked("unverified_historical_hypothesis")
    if (
        parameter not in APPROVED_PARAMETERS
        or parameter in AUTONOMOUS_FORBIDDEN_PARAMETERS
        or direction not in {"increase", "decrease"}
    ):
        raise HistoricalCandidatePrecommitBlocked("parameter_or_direction_not_allowed")
    baseline = get_strategy_baseline(str(hypothesis.get("lineage") or ""))
    if (
        baseline is None
        or baseline.source != "seed"
        or baseline.lineage != hypothesis.get("lineage")
        or baseline.strategy_type != hypothesis.get("strategy_type")
        or parameter not in baseline.genome
    ):
        raise HistoricalCandidatePrecommitBlocked("no_matching_reconstructable_seed_parent")
    policy = autonomous_sweep_policy(parameter)
    if policy is None:
        raise HistoricalCandidatePrecommitBlocked("parameter_not_in_bounded_registry")
    parent = deepcopy(baseline.genome)
    parent_value = _number(parent[parameter])
    new_value = _number(child_value)
    if (
        new_value < policy["hard_min"]
        or new_value > policy["hard_max"]
        or new_value == parent_value
        or direction == "increase" and new_value <= parent_value
        or direction == "decrease" and new_value >= parent_value
    ):
        raise HistoricalCandidatePrecommitBlocked("child_out_of_bounds_or_wrong_direction")
    # Only one numeric leaf may differ; do not insert new runtime keys.
    if type(parent[parameter]) is int:
        if new_value != new_value.to_integral_value():
            raise HistoricalCandidatePrecommitBlocked("integer_parameter_requires_integer")
        converted: int | float = int(new_value)
    else:
        converted = float(new_value)
    child = deepcopy(parent)
    child[parameter] = converted
    if child == parent:
        raise HistoricalCandidatePrecommitBlocked("unchanged_child")
    fingerprint_payload = {
        "version": PRECOMMIT_VERSION,
        "hypothesis_id": str(hypothesis["id"]),
        "source_experiment_id": str(hypothesis["source_experiment_id"]),
        "source_hypothesis_fingerprint": str(
            hypothesis.get("identity_fingerprint") or ""
        ),
        "parameter": parameter,
        "direction": direction,
        "parent_genome": parent,
        "child_genome": child,
    }
    return {
        "version": PRECOMMIT_VERSION,
        "hypothesis_id": int(hypothesis["id"]),
        "source_experiment_id": str(hypothesis["source_experiment_id"]),
        "source_hypothesis_fingerprint": str(
            hypothesis.get("identity_fingerprint") or ""
        ),
        "lineage": baseline.lineage,
        "symbol": str(hypothesis["symbol"]),
        "strategy_type": baseline.strategy_type,
        "parameter": parameter,
        "direction": direction,
        "parent_value": str(parent_value),
        "child_value": format(new_value.normalize(), "f"),
        "parent_genome": parent,
        "child_genome": child,
        "parent_genome_fingerprint": canonical_fingerprint(parent),
        "child_genome_fingerprint": canonical_fingerprint(child),
        "identity_fingerprint": canonical_fingerprint(fingerprint_payload),
        "candidate_authority": False,
        "historical_queue_authority": False,
        "execution_authority": False,
        "paper_authority": False,
        "live_authority": False,
    }


def verify_persisted_precommit(
    *, hypothesis: dict[str, Any], record: dict[str, Any] | None,
) -> bool:
    """Fail closed if a stored precommit cannot be reproduced from seed."""
    if record is None or record.get("version") != PRECOMMIT_VERSION:
        return False
    try:
        rebuilt = build_historical_candidate_precommit(
            hypothesis=hypothesis,
            parameter=str(record.get("parameter") or ""),
            direction=str(record.get("direction") or ""),
            child_value=record.get("child_value"),
        )
    except (HistoricalCandidatePrecommitBlocked, TypeError, KeyError, ValueError):
        return False
    for key in (
        "hypothesis_id", "source_experiment_id", "source_hypothesis_fingerprint",
        "lineage", "symbol", "strategy_type", "parameter", "direction",
        "parent_value", "child_value", "parent_genome",
        "child_genome", "parent_genome_fingerprint", "child_genome_fingerprint",
        "identity_fingerprint",
    ):
        # PostgreSQL UUID columns round-trip as UUID objects, while the
        # immutable candidate builder canonicalizes them to strings.
        # Compare the same lexical UUID, not two different Python types.
        if key == "source_experiment_id":
            if str(record.get(key)) != rebuilt[key]:
                return False
        elif record.get(key) != rebuilt[key]:
            return False
    if record.get("candidate_authority") is not False:
        return False
    origin = record.get("selection_origin", "operator")
    if origin == "operator":
        return record.get("selection_policy_version") is None
    if origin != "deterministic_auto":
        return False
    # Fail closed if a row claims to be automatically selected but no
    # longer reproduces the deterministic policy that selected it.
    from app.services.historical_auto_candidate_precommit import (
        AUTO_SELECTION_POLICY_VERSION,
        propose_bounded_auto_candidate,
    )
    if record.get("selection_policy_version") != AUTO_SELECTION_POLICY_VERSION:
        return False
    try:
        expected = propose_bounded_auto_candidate(hypothesis=hypothesis)
    except (HistoricalCandidatePrecommitBlocked, ValueError, KeyError, TypeError):
        return False
    return expected["identity_fingerprint"] == rebuilt["identity_fingerprint"]


class PostgresHistoricalCandidatePrecommitRepository:
    """One immutable precommit per hypothesis. No automatic admission."""

    def __init__(self, *, database_url: str):
        if not database_url:
            raise ValueError("DATABASE_URL required")
        self.database_url = database_url

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection]:
        async with await AsyncConnection.connect(
            self.database_url, row_factory=dict_row,
        ) as conn:
            yield conn

    async def get_for_hypothesis(self, *, hypothesis_id: int) -> dict[str, Any] | None:
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.historical_research_candidate_precommits "
                    "where hypothesis_id = %s",
                    (hypothesis_id,),
                )
                row = await cur.fetchone()
                return dict(row) if row else None

    async def create_auto_bounded(
        self, *, hypothesis_id: int,
        expected_hypothesis_fingerprint: str,
        expected_candidate_fingerprint: str,
        max_per_24h: int,
    ) -> str:
        """Atomic automatic research-only precommit with rolling daily cap.

        A single PostgreSQL transaction validates the immutable source,
        re-derives the *one* permitted deterministic suggestion, prevents
        duplicate/colliding identity and applies a global admission quota.
        No trade or historical validation job can originate from this method.
        """
        if type(max_per_24h) is not int or not 1 <= max_per_24h <= 2:
            raise HistoricalCandidatePrecommitBlocked("invalid_auto_precommit_quota")

        # Late import avoids a circular dependency: policy calls the
        # canonical frozen-candidate builder in this module.
        from app.services.historical_auto_candidate_precommit import (
            AUTO_SELECTION_POLICY_VERSION,
            propose_bounded_auto_candidate,
        )

        async with self._connection() as conn:
            async with conn.cursor() as cur:
                # Global lock persists for the entire transaction, including
                # quota check and insertion. Parallel workers cannot overfill.
                await cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    ("historical-auto-precommit-admission-v1",),
                )
                await cur.execute(
                    "select * from public.historical_research_hypotheses "
                    "where id = %s for share",
                    (hypothesis_id,),
                )
                source = await cur.fetchone()
                if source is None or (
                    source["identity_fingerprint"]
                    != expected_hypothesis_fingerprint
                ):
                    raise HistoricalCandidatePrecommitBlocked(
                        "auto_precommit_source_identity_drift"
                    )
                source = dict(source)
                suggestion = propose_bounded_auto_candidate(hypothesis=source)
                if suggestion["identity_fingerprint"] != expected_candidate_fingerprint:
                    raise HistoricalCandidatePrecommitBlocked(
                        "auto_precommit_selection_identity_drift"
                    )
                payload = build_historical_candidate_precommit(
                    hypothesis=source,
                    parameter=suggestion["parameter"],
                    direction=suggestion["direction"],
                    child_value=suggestion["child_value"],
                )
                await cur.execute(
                    "select pg_advisory_xact_lock(hashtextextended(%s, 0))",
                    (f"historical-research-precommit:{hypothesis_id}",),
                )
                await cur.execute(
                    "select identity_fingerprint from "
                    "public.historical_research_candidate_precommits "
                    "where hypothesis_id = %s",
                    (hypothesis_id,),
                )
                existing = await cur.fetchone()
                if existing is not None:
                    if existing["identity_fingerprint"] != payload["identity_fingerprint"]:
                        raise HistoricalCandidatePrecommitBlocked(
                            "auto_precommit_already_frozen_to_other_candidate"
                        )
                    return "existing"
                await cur.execute(
                    "select count(*) as total from "
                    "public.historical_research_candidate_precommits "
                    "where selection_origin = 'deterministic_auto' "
                    "and committed_at >= now() - interval '24 hours'"
                )
                if int((await cur.fetchone())["total"]) >= max_per_24h:
                    return "quota_blocked"
                await cur.execute(
                    """
                    insert into public.historical_research_candidate_precommits (
                        hypothesis_id, source_experiment_id,
                        source_hypothesis_fingerprint,
                        version, identity_fingerprint, lineage, symbol,
                        strategy_type, parameter, direction, parent_value,
                        child_value, parent_genome, child_genome,
                        parent_genome_fingerprint, child_genome_fingerprint,
                        candidate_authority, selection_origin,
                        selection_policy_version
                    ) values (
                        %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                        %s,%s,%s,%s,false,'deterministic_auto',%s
                    )
                    returning id
                    """,
                    (
                        payload["hypothesis_id"],
                        payload["source_experiment_id"],
                        payload["source_hypothesis_fingerprint"],
                        payload["version"], payload["identity_fingerprint"],
                        payload["lineage"], payload["symbol"],
                        payload["strategy_type"], payload["parameter"],
                        payload["direction"], payload["parent_value"],
                        payload["child_value"], Jsonb(payload["parent_genome"]),
                        Jsonb(payload["child_genome"]),
                        payload["parent_genome_fingerprint"],
                        payload["child_genome_fingerprint"],
                        AUTO_SELECTION_POLICY_VERSION,
                    ),
                )
                if await cur.fetchone() is None:
                    raise RuntimeError("auto_precommit_insert_not_persisted")
                return "created"

    async def create_explicit(
        self, *, hypothesis_id: int, parameter: str,
        direction: str, child_value: Any,
    ) -> dict[str, Any]:
        """Explicit operator-only creation; no automatic caller in workers.

        SQL time is the precommit time, so callers cannot backdate selection.
        If another proposal is already frozen, any change is rejected.
        """
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "select * from public.historical_research_hypotheses "
                    "where id = %s for share",
                    (hypothesis_id,),
                )
                source = await cur.fetchone()
                if not source:
                    raise HistoricalCandidatePrecommitBlocked("hypothesis_not_found")
                payload = build_historical_candidate_precommit(
                    hypothesis=dict(source),
                    parameter=parameter, direction=direction,
                    child_value=child_value,
                )
                await cur.execute(
                    """
                    select pg_advisory_xact_lock(
                      hashtextextended(%s, 0)
                    )
                    """,
                    (f"historical-research-precommit:{hypothesis_id}",),
                )
                await cur.execute(
                    "select * from public.historical_research_candidate_precommits "
                    "where hypothesis_id = %s",
                    (hypothesis_id,),
                )
                existing = await cur.fetchone()
                if existing:
                    if existing["identity_fingerprint"] != payload["identity_fingerprint"]:
                        raise HistoricalCandidatePrecommitBlocked("precommit_already_frozen")
                    return dict(existing)
                await cur.execute(
                    """
                    insert into public.historical_research_candidate_precommits (
                      hypothesis_id, source_experiment_id,
                      source_hypothesis_fingerprint,
                      version, identity_fingerprint,
                      lineage, symbol, strategy_type,
                      parameter, direction, parent_value, child_value,
                      parent_genome, child_genome,
                      parent_genome_fingerprint, child_genome_fingerprint,
                      candidate_authority
                    ) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,false)
                    returning *
                    """,
                    (
                        payload["hypothesis_id"],
                        payload["source_experiment_id"],
                        payload["source_hypothesis_fingerprint"],
                        payload["version"], payload["identity_fingerprint"],
                        payload["lineage"], payload["symbol"],
                        payload["strategy_type"], payload["parameter"],
                        payload["direction"], payload["parent_value"],
                        payload["child_value"], Jsonb(payload["parent_genome"]),
                        Jsonb(payload["child_genome"]),
                        payload["parent_genome_fingerprint"],
                        payload["child_genome_fingerprint"],
                    ),
                )
                row = await cur.fetchone()
                if row is None:
                    raise RuntimeError("candidate_precommit_not_persisted")
                return dict(row)
