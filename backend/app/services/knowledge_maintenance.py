from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.closed_learning_loop import (
    build_trigger_hypothesis_synthesis,
)
from app.services.hypothesis_history import prior_hypothesis_record
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_update import (
    process_knowledge_item_update,
)


KNOWLEDGE_MAINTENANCE_VERSION = "knowledge-maintenance-v1"
DAILY_RUN_KIND = "daily_consolidation"
WEEKLY_RUN_KIND = "weekly_reevaluation"
MAX_MAINTENANCE_ITEMS = 5000
# Upper bounds of one item's candidate scan (read in pages of
# knowledge_retrieval.RETRIEVAL_PAGE_SIZE). A scan that reaches its bound is
# incomplete and the run fails closed. 500 broke on 2026-10-25: one day of
# Research Hub results made ~1000 items match on BTC/USD alone.
DAILY_CANDIDATE_LIMIT = 10000
WEEKLY_CANDIDATE_LIMIT = 20000


class KnowledgeMaintenanceError(RuntimeError):
    pass


def _authority() -> dict[str, bool]:
    return {
        "candidate_creation": False,
        "automatic_test_start": False,
        "paper": False,
        "risk_guard": False,
        "promotion": False,
        "live": False,
    }


def _run_key(
    *,
    run_kind: str,
    window_start: datetime | None,
    window_end: datetime,
) -> str:
    return canonical_fingerprint(
        {
            "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
            "run_kind": run_kind,
            "window_start": (
                window_start.isoformat()
                if window_start is not None
                else None
            ),
            "window_end": window_end.isoformat(),
        }
    )


async def _process_items(
    *,
    repository: Any,
    items: list[dict[str, Any]],
    candidate_limit: int,
) -> dict[str, Any]:
    relation_count = 0
    relation_persisted_count = 0
    relation_reused_count = 0
    trigger_count = 0
    trigger_persisted_count = 0
    trigger_reused_count = 0
    selected_hypothesis_count = 0
    relation_type_counts: dict[str, int] = {}
    prior_hypotheses: list[dict[str, Any]] = []
    database_url = str(
        getattr(repository, "database_url", "") or ""
    ).strip()
    if database_url:
        from app.services.closed_learning_evolution_repository import (
            PostgresClosedLearningEvolutionRepository,
        )

        history_repository = PostgresClosedLearningEvolutionRepository(
            database_url=database_url
        )
        prior_hypotheses = (
            await history_repository.get_prior_hypotheses()
        )

    def synthesis_builder(**kwargs: Any) -> dict[str, Any]:
        return build_trigger_hypothesis_synthesis(
            **kwargs,
            prior_hypotheses=prior_hypotheses,
        )

    for item in items:
        update = await process_knowledge_item_update(
            repository=repository,
            anchor_item=item,
            candidate_limit=candidate_limit,
            persist=True,
            hypothesis_synthesis_builder=synthesis_builder,
        )
        relations = dict(update.get("relations") or {})
        reevaluation = dict(update.get("reevaluation") or {})

        if relations.get("scan_complete") is not True:
            raise KnowledgeMaintenanceError(
                "relation inference retrieval was incomplete"
            )
        if reevaluation.get("scan_complete") is not True:
            raise KnowledgeMaintenanceError(
                "re-evaluation retrieval was incomplete"
            )

        relation_count += int(
            relations.get("relation_count") or 0
        )
        relation_persisted_count += int(
            relations.get("persisted_count") or 0
        )
        relation_reused_count += int(
            relations.get("reused_count") or 0
        )
        trigger_count += int(
            reevaluation.get("trigger_count") or 0
        )
        trigger_persisted_count += int(
            reevaluation.get("persisted_count") or 0
        )
        trigger_reused_count += int(
            reevaluation.get("reused_count") or 0
        )

        for relation_type, count in (
            relations.get("relation_type_counts") or {}
        ).items():
            relation_type_counts[str(relation_type)] = (
                relation_type_counts.get(
                    str(relation_type),
                    0,
                )
                + int(count or 0)
            )

        for evaluation in reevaluation.get("evaluations") or []:
            if not isinstance(evaluation, dict):
                continue
            synthesis = evaluation.get("hypothesis_synthesis")
            if (
                isinstance(synthesis, dict)
                and synthesis.get("selected_hypothesis")
                is not None
            ):
                selected_hypothesis_count += 1
                gate = synthesis.get("hypothesis_history_gate") or {}
                if (
                    isinstance(gate, dict)
                    and gate.get("allow_evolution") is True
                ):
                    prior_hypotheses.append(
                        prior_hypothesis_record(
                            selected_hypothesis=synthesis[
                                "selected_hypothesis"
                            ],
                            trigger_fingerprint=str(
                                evaluation.get(
                                    "trigger_fingerprint"
                                )
                                or ""
                            )
                            or None,
                            synthesis_fingerprint=str(
                                synthesis.get(
                                    "synthesis_fingerprint"
                                )
                                or ""
                            )
                            or None,
                        )
                    )

    return {
        "item_count": len(items),
        "relation_count": relation_count,
        "relation_persisted_count": relation_persisted_count,
        "relation_reused_count": relation_reused_count,
        "relation_type_counts": dict(
            sorted(relation_type_counts.items())
        ),
        "trigger_count": trigger_count,
        "trigger_persisted_count": trigger_persisted_count,
        "trigger_reused_count": trigger_reused_count,
        "selected_hypothesis_count": selected_hypothesis_count,
    }


async def _record_failure(
    *,
    repository: Any,
    run_key: str,
    run_kind: str,
    window_start: datetime | None,
    window_end: datetime,
    item_count: int,
    error: Exception,
) -> None:
    await repository.record_maintenance_run(
        run_key=run_key,
        run_kind=run_kind,
        window_start=window_start,
        window_end=window_end,
        status="failed",
        item_count=item_count,
        relation_count=0,
        trigger_count=0,
        summary={
            "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
            "authority": _authority(),
        },
        error=f"{type(error).__name__}: {error}",
    )


async def run_daily_consolidation(
    *,
    repository: Any,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    window_end = as_of or datetime.now(timezone.utc)
    last = await repository.get_last_completed_maintenance_run(
        run_kind=DAILY_RUN_KIND
    )
    window_start = (
        last.get("window_end")
        if isinstance(last, dict)
        else None
    )
    run_key = _run_key(
        run_kind=DAILY_RUN_KIND,
        window_start=window_start,
        window_end=window_end,
    )

    items = await repository.list_items(
        created_after=window_start,
        created_before=window_end,
        limit=MAX_MAINTENANCE_ITEMS + 1,
        include_superseded=False,
    )
    if len(items) > MAX_MAINTENANCE_ITEMS:
        error = KnowledgeMaintenanceError(
            "daily consolidation item window exceeded safety limit"
        )
        await _record_failure(
            repository=repository,
            run_key=run_key,
            run_kind=DAILY_RUN_KIND,
            window_start=window_start,
            window_end=window_end,
            item_count=len(items),
            error=error,
        )
        raise error

    try:
        summary = await _process_items(
            repository=repository,
            items=items,
            candidate_limit=DAILY_CANDIDATE_LIMIT,
        )
    except Exception as exc:
        await _record_failure(
            repository=repository,
            run_key=run_key,
            run_kind=DAILY_RUN_KIND,
            window_start=window_start,
            window_end=window_end,
            item_count=len(items),
            error=exc,
        )
        raise

    persistence = await repository.record_maintenance_run(
        run_key=run_key,
        run_kind=DAILY_RUN_KIND,
        window_start=window_start,
        window_end=window_end,
        status="completed",
        item_count=summary["item_count"],
        relation_count=summary["relation_count"],
        trigger_count=summary["trigger_count"],
        summary={
            "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
            "candidate_limit": DAILY_CANDIDATE_LIMIT,
            **summary,
            "authority": _authority(),
        },
    )
    return {
        "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
        "run_kind": DAILY_RUN_KIND,
        "run_key": run_key,
        "window_start": window_start,
        "window_end": window_end,
        **summary,
        "checkpoint_reused": bool(
            persistence.get("reused")
        ),
        "authority": _authority(),
    }


async def run_weekly_reevaluation(
    *,
    repository: Any,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    window_end = as_of or datetime.now(timezone.utc)
    last = await repository.get_last_completed_maintenance_run(
        run_kind=WEEKLY_RUN_KIND
    )
    window_start = (
        last.get("window_end")
        if isinstance(last, dict)
        else None
    )
    run_key = _run_key(
        run_kind=WEEKLY_RUN_KIND,
        window_start=window_start,
        window_end=window_end,
    )

    items = await repository.list_items(
        created_before=window_end,
        limit=MAX_MAINTENANCE_ITEMS + 1,
        include_superseded=False,
    )
    if len(items) > MAX_MAINTENANCE_ITEMS:
        error = KnowledgeMaintenanceError(
            "weekly re-evaluation item set exceeded safety limit"
        )
        await _record_failure(
            repository=repository,
            run_key=run_key,
            run_kind=WEEKLY_RUN_KIND,
            window_start=window_start,
            window_end=window_end,
            item_count=len(items),
            error=error,
        )
        raise error

    try:
        summary = await _process_items(
            repository=repository,
            items=items,
            candidate_limit=WEEKLY_CANDIDATE_LIMIT,
        )
    except Exception as exc:
        await _record_failure(
            repository=repository,
            run_key=run_key,
            run_kind=WEEKLY_RUN_KIND,
            window_start=window_start,
            window_end=window_end,
            item_count=len(items),
            error=exc,
        )
        raise

    persistence = await repository.record_maintenance_run(
        run_key=run_key,
        run_kind=WEEKLY_RUN_KIND,
        window_start=window_start,
        window_end=window_end,
        status="completed",
        item_count=summary["item_count"],
        relation_count=summary["relation_count"],
        trigger_count=summary["trigger_count"],
        summary={
            "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
            "candidate_limit": WEEKLY_CANDIDATE_LIMIT,
            "broad_current_memory_scan": True,
            **summary,
            "authority": _authority(),
        },
    )
    return {
        "maintenance_version": KNOWLEDGE_MAINTENANCE_VERSION,
        "run_kind": WEEKLY_RUN_KIND,
        "run_key": run_key,
        "window_start": window_start,
        "window_end": window_end,
        **summary,
        "checkpoint_reused": bool(
            persistence.get("reused")
        ),
        "authority": _authority(),
    }


__all__ = [
    "KNOWLEDGE_MAINTENANCE_VERSION",
    "DAILY_RUN_KIND",
    "WEEKLY_RUN_KIND",
    "run_daily_consolidation",
    "run_weekly_reevaluation",
]
