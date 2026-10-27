"""Agent #1 autonomous-trader learning step (learning worker only).

Runs in ``tradingcenter-learning.service`` when
``AGENT1_AUTONOMOUS_LEARNING_ENABLED=true``. One cycle:

1. reads her closed PAPER outcomes and HOLD near misses on her *active*
   genome, plus Knowledge Bank validations, the latest PAPER Learning
   Analyzer runs of her lineage and her open Strategy Advisor issues;
2. appends references to that evidence to her memory (unique per source,
   so the same evidence is never stored or counted twice);
3. derives deterministic hypotheses (``autonomous_trader.diagnose``) and,
   within a persisted budget of one open validation run and at most one new
   run per 24 hours, queues the first untested one as single-parameter
   children for the isolated research runner.

No backtest runs here, no AI provider is called, no genome is activated and
nothing outside her own rows is written.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.services.backtest_fees import paper_spot_fee_bps
from app.services.autonomous_trader import (
    build_children,
    diagnose,
    hypothesis_fingerprint,
    outcome_statistics,
)
from app.services.knowledge_bank import canonical_fingerprint

LEARNING_VERSION = "agent1-autonomous-learning-v1"
VALIDATION_INTERVAL = timedelta(hours=24)
HOLD_REVIEW_WINDOW = timedelta(days=7)


def _text(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    return value


def build_learning_digest(
    *,
    outcomes: list[dict[str, Any]],
    hold_review: dict[str, Any],
) -> dict[str, Any]:
    stats = outcome_statistics(outcomes)
    exits: dict[str, int] = {}
    for item in outcomes:
        reason = str(item.get("exit_reason") or "unknown")
        exits[reason] = exits.get(reason, 0) + 1
    loser_mfe = [
        Decimal(str(item["mfe_pct"]))
        for item in outcomes
        if item.get("outcome") == "loss" and item.get("mfe_pct") is not None
    ]
    return {
        **{key: _text(value) for key, value in stats.items()},
        "exit_reasons": exits,
        "mean_mfe_losers_pct": (
            str(sum(loser_mfe, Decimal("0")) / len(loser_mfe))
            if loser_mfe
            else None
        ),
        "entries_last_7d": int(hold_review.get("entries") or 0),
        "near_miss_holds": int(hold_review.get("near_miss_holds") or 0),
        "near_miss_positive_forward": int(
            hold_review.get("near_miss_positive_forward") or 0
        ),
        "near_miss_mean_forward_return_pct": _text(
            hold_review.get("mean_forward_return_pct")
        ),
    }


async def run_autonomous_trader_learning_once(
    *,
    settings: Any,
    repository: Any,
    knowledge_reader: Any | None,
    now: datetime | None = None,
) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    agent_id = UUID(str(settings.agent1_autonomous_trader_agent_id).strip())
    active = await repository.get_active_version(agent_id=agent_id)
    if active is None:
        # The colony bootstraps G0 on her first autonomous cycle.
        return {"status": "no_active_genome", "queued": 0}
    version_id = active["id"]
    genome = active["genome"]
    memory_written = 0

    outcomes = await repository.get_closed_outcomes(
        agent_id=agent_id,
        genome_fingerprint=active["genome_fingerprint"],
        limit=200,
    )
    hold_review = await repository.get_hold_review(
        agent_id=agent_id,
        version_id=version_id,
        exchange=str(settings.market_data_provider).lower(),
        since=now - HOLD_REVIEW_WINDOW,
        entry_threshold=float(genome["entry_threshold"]),
    )
    digest = build_learning_digest(outcomes=outcomes, hold_review=hold_review)
    outcome_ids = [str(item["id"]) for item in outcomes]
    if outcome_ids:
        memory_written += await repository.add_memory(
            agent_id=agent_id,
            memory_kind="outcome_digest",
            source_kind="trade_learning_outcomes",
            source_ref=canonical_fingerprint(
                {"version": str(version_id), "outcomes": outcome_ids}
            ),
            genome_version_id=version_id,
            content={"outcome_ids": outcome_ids, "digest": digest},
        )
    if hold_review.get("decision_ids"):
        memory_written += await repository.add_memory(
            agent_id=agent_id,
            memory_kind="hold_review",
            source_kind="agent_decisions",
            source_ref=canonical_fingerprint(
                {
                    "version": str(version_id),
                    "decisions": hold_review["decision_ids"],
                }
            ),
            genome_version_id=version_id,
            content={
                "decision_ids": hold_review["decision_ids"],
                "near_miss_holds": digest["near_miss_holds"],
                "near_miss_positive_forward": digest[
                    "near_miss_positive_forward"
                ],
                "mean_forward_return_pct": digest[
                    "near_miss_mean_forward_return_pct"
                ],
            },
        )

    for reference in await repository.get_learning_references(
        agent_id=agent_id,
        lineage=str(genome.get("lineage") or ""),
    ):
        memory_written += await repository.add_memory(
            agent_id=agent_id,
            memory_kind="knowledge_reference",
            source_kind=reference["source_kind"],
            source_ref=reference["source_ref"],
            genome_version_id=version_id,
            content={key: _text(value) for key, value in reference.items()},
        )

    knowledge_evidence: list[dict[str, Any]] | None = None
    if knowledge_reader is not None:
        try:
            knowledge_evidence = await knowledge_reader.latest_strategy_evidence()
        except Exception as exc:  # noqa: BLE001 - optional evidence
            print(
                "[learning] autonomous_trader knowledge unavailable "
                f"error={type(exc).__name__}: {exc}",
                flush=True,
            )

    budget = await repository.validation_budget(agent_id=agent_id)
    last = budget.get("last_created_at")
    if int(budget.get("open_runs") or 0) > 0:
        return {
            "status": "validation_open",
            "queued": 0,
            "memory_written": memory_written,
        }
    if last is not None and now - last < VALIDATION_INTERVAL:
        return {
            "status": "daily_budget_used",
            "queued": 0,
            "memory_written": memory_written,
        }

    fee = paper_spot_fee_bps(settings)
    slippage = Decimal(str(settings.paper_slippage_bps))
    hypotheses = diagnose(
        genome=genome,
        digest=digest,
        knowledge_evidence=knowledge_evidence,
        round_trip_cost_pct=(fee + slippage) * 2 / 100,
    )
    tested = {
        str(row["source_ref"])
        for row in await repository.list_memory(
            agent_id=agent_id, memory_kinds=("lesson",), limit=500
        )
    }
    for hypothesis in hypotheses:
        fingerprint = hypothesis_fingerprint(
            parent_fingerprint=active["genome_fingerprint"],
            hypothesis=hypothesis,
        )
        if fingerprint in tested:
            continue
        children = build_children(parent=genome, hypothesis=hypothesis)
        if not children:
            continue
        run = await repository.create_candidates_and_queue(
            agent_id=agent_id,
            parent_version_id=version_id,
            hypothesis=hypothesis,
            hypothesis_fingerprint=fingerprint,
            children=children,
        )
        if run is None:
            continue
        memory_written += await repository.add_memory(
            agent_id=agent_id,
            memory_kind="hypothesis",
            source_kind="autonomous_trader_validation_run",
            source_ref=str(run["id"]),
            genome_version_id=version_id,
            content={
                "hypothesis": hypothesis,
                "hypothesis_fingerprint": fingerprint,
                "children": [
                    {
                        "parameter": child["parameter"],
                        "direction": child["direction"],
                        "parent_value": child["parent_value"],
                        "value": child["value"],
                        "genome_fingerprint": child["genome_fingerprint"],
                    }
                    for child in children
                ],
                "digest": digest,
            },
        )
        knowledge_item = (hypothesis.get("evidence") or {}).get(
            "knowledge_item_id"
        )
        if knowledge_item:
            memory_written += await repository.add_memory(
                agent_id=agent_id,
                memory_kind="knowledge_reference",
                source_kind="knowledge_item",
                source_ref=str(knowledge_item),
                genome_version_id=version_id,
                content=hypothesis["evidence"],
            )
        return {
            "status": "queued",
            "queued": 1,
            "validation_run_id": str(run["id"]),
            "hypothesis": hypothesis["kind"],
            "memory_written": memory_written,
        }
    return {
        "status": "no_new_hypothesis",
        "queued": 0,
        "memory_written": memory_written,
    }


__all__ = [
    "LEARNING_VERSION",
    "build_learning_digest",
    "run_autonomous_trader_learning_once",
]
