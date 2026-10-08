from __future__ import annotations

from copy import deepcopy
from typing import Any, Awaitable, Callable
from uuid import UUID

from app.config import Settings
from app.services.challenger_repository import (
    PostgresChallengerRepository,
)
from app.services.closed_learning_evolution_repository import (
    EVOLUTION_TRACK_PARAMETER,
    EVOLUTION_TRACK_RULE,
    PostgresClosedLearningEvolutionRepository,
)
from app.services.historical_parent_child_comparison import (
    HistoricalParentChildComparisonError,
    compare_historical_parent_child,
)
from app.services.hypothesis_test_plan import (
    HypothesisTestPlanError,
    build_hypothesis_test_plan,
)
from app.services.immutable_child_candidate import (
    ImmutableChildCandidateError,
    build_immutable_child_candidate,
)
from app.services.knowledge_bank import canonical_fingerprint
from app.services.knowledge_evolution_comparison import (
    project_evolution_comparison_knowledge,
)
from app.services.knowledge_repository import (
    PostgresKnowledgeRepository,
)
from app.services.parent_strategy_selection import (
    ParentStrategySelectionError,
    select_parent_strategy,
)
from app.services.research_child_execution import (
    ResearchChildExecutionError,
    build_research_execution_contract,
    execute_research_pair,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
    ResearchResultsRepositoryError,
)
from app.services.strategy_registry import strategy_type_for_genome
from app.services.walk_forward_runner import (
    WalkForwardExecutionInterrupted,
    execute_walk_forward,
)


class ClosedLearningEvolutionError(RuntimeError):
    pass


class ClosedLearningEvolutionBlocked(ClosedLearningEvolutionError):
    pass


def _synthesis(run: dict[str, Any]) -> dict[str, Any]:
    basis = (
        run.get("trigger_basis")
        if isinstance(run.get("trigger_basis"), dict)
        else {}
    )
    synthesis = (
        basis.get("hypothesis_synthesis")
        if isinstance(basis.get("hypothesis_synthesis"), dict)
        else {}
    )
    if not synthesis:
        raise ClosedLearningEvolutionBlocked(
            "C4 trigger has no persisted F4 hypothesis synthesis"
        )
    if (
        str(synthesis.get("synthesis_fingerprint") or "")
        != str(run.get("synthesis_fingerprint") or "")
    ):
        raise ClosedLearningEvolutionBlocked(
            "Persisted F4 synthesis fingerprint does not match queued run"
        )

    selected = (
        synthesis.get("selected_hypothesis")
        if isinstance(synthesis.get("selected_hypothesis"), dict)
        else {}
    )
    seed = (
        selected.get("hypothesis_seed")
        if isinstance(selected.get("hypothesis_seed"), dict)
        else {}
    )
    if (
        str(seed.get("hypothesis_identity_fingerprint") or "")
        != str(run.get("hypothesis_identity_fingerprint") or "")
    ):
        raise ClosedLearningEvolutionBlocked(
            "Persisted hypothesis identity does not match queued run"
        )
    ranking = synthesis.get("ranking")
    if not isinstance(ranking, dict):
        raise ClosedLearningEvolutionBlocked(
            "Persisted F4 synthesis has no D3 ranking"
        )
    return synthesis


def _experiment_plan(
    *,
    evolution_run: dict[str, Any],
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
    role: str,
    kwargs: dict[str, Any],
) -> dict[str, Any]:
    symbol = str(kwargs["symbol"])
    genome = deepcopy(kwargs["genome"])
    gate_spec = (
        deepcopy(kwargs.get("research_entry_gate_spec"))
        if isinstance(kwargs.get("research_entry_gate_spec"), dict)
        else None
    )
    mode_value = getattr(
        kwargs.get("backtest_mode"),
        "value",
        kwargs.get("backtest_mode"),
    )
    validation_protocol = {
        "symbol": symbol,
        "evaluation_start": kwargs["evaluation_start"],
        "evaluation_end": kwargs["evaluation_end"],
        "train_days": int(kwargs["train_days"]),
        "test_days": int(kwargs["test_days"]),
        "purge_minutes": int(kwargs["purge_minutes"]),
        "embargo_days": int(kwargs["embargo_days"]),
        "benchmark_interval_minutes": int(
            kwargs["benchmark_interval_minutes"]
        ),
        "benchmark_sma_lookback": int(
            kwargs["benchmark_sma_lookback"]
        ),
        "structure_cache_mode": str(
            kwargs["structure_cache_mode"]
        ),
    }
    execution_protocol = deepcopy(
        kwargs["execution_protocol"]
    )
    identity = {
        "identity_version": "closed-learning-evolution-experiment-v1",
        "closed_learning_evolution_run_id": str(
            evolution_run["id"]
        ),
        "trigger_fingerprint": evolution_run[
            "trigger_fingerprint"
        ],
        "role": role,
        "symbol": symbol,
        "plan_fingerprint": test_plan["plan_fingerprint"],
        "parent_binding_fingerprint": parent_binding[
            "parent_binding_fingerprint"
        ],
        "child_candidate_fingerprint": child_candidate[
            "child_candidate_fingerprint"
        ],
        "genome_fingerprint": canonical_fingerprint(genome),
        "research_entry_gate_spec_fingerprint": (
            gate_spec.get("spec_fingerprint")
            if isinstance(gate_spec, dict)
            else None
        ),
        "validation_protocol": validation_protocol,
        "execution_protocol": execution_protocol,
    }
    fingerprint = canonical_fingerprint(identity)
    parent = parent_binding["parent"]
    config_snapshot = {
        "experiment_identity": identity,
        "experiment_fingerprint": fingerprint,
        "closed_learning_evolution_run_id": str(
            evolution_run["id"]
        ),
        "trigger_fingerprint": evolution_run[
            "trigger_fingerprint"
        ],
        "role": role,
        "genome": genome,
        "genome_fingerprint": identity["genome_fingerprint"],
        "validation_protocol": validation_protocol,
        "execution_protocol": execution_protocol,
        "research_entry_gate_spec": gate_spec,
        "source_plan_fingerprint": test_plan[
            "plan_fingerprint"
        ],
        "source_parent_binding_fingerprint": parent_binding[
            "parent_binding_fingerprint"
        ],
        "source_child_candidate_fingerprint": child_candidate[
            "child_candidate_fingerprint"
        ],
        "project_knowledge_on_completion": False,
    }
    return {
        "candidate_id": None,
        "name": (
            "Closed Learning "
            f"{str(evolution_run['trigger_fingerprint'])[:12]} "
            f"{role} {symbol}"
        ),
        "experiment_type": "closed_learning_evolution",
        "symbol": symbol,
        "lineage": str(kwargs["lineage"]),
        "strategy_type": strategy_type_for_genome(genome),
        "mode": str(mode_value),
        "evaluation_start": kwargs["evaluation_start"],
        "evaluation_end": kwargs["evaluation_end"],
        "train_days": validation_protocol["train_days"],
        "test_days": validation_protocol["test_days"],
        "purge_minutes": validation_protocol["purge_minutes"],
        "embargo_days": validation_protocol["embargo_days"],
        "benchmark_interval_minutes": validation_protocol[
            "benchmark_interval_minutes"
        ],
        "benchmark_sma_lookback": validation_protocol[
            "benchmark_sma_lookback"
        ],
        "structure_cache_mode": validation_protocol[
            "structure_cache_mode"
        ],
        "strategy_version": (
            str(parent.get("strategy_version") or "")
            if role == "parent"
            else None
        ),
        "config_snapshot": config_snapshot,
        "experiment_fingerprint": fingerprint,
    }


def _verify_experiment_identity(
    *,
    experiment: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    config = (
        experiment.get("config_snapshot")
        if isinstance(experiment.get("config_snapshot"), dict)
        else {}
    )
    if (
        str(config.get("experiment_fingerprint") or "")
        != str(plan.get("experiment_fingerprint") or "")
    ):
        raise ClosedLearningEvolutionBlocked(
            "Persisted evolution experiment fingerprint mismatch"
        )
    identity = (
        config.get("experiment_identity")
        if isinstance(config.get("experiment_identity"), dict)
        else {}
    )
    if canonical_fingerprint(identity) != str(
        plan.get("experiment_fingerprint") or ""
    ):
        raise ClosedLearningEvolutionBlocked(
            "Persisted evolution experiment identity is not reproducible"
        )


async def execute_persisted_experiment_plan(
    *,
    plan: dict[str, Any],
    research_results_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]],
    execution_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Run one fingerprinted research experiment exactly once.

    Shared by the rule-knowledge (E3) and parameter-genome tracks. A matching
    completed experiment is reused instead of re-running history; a matching
    experiment in any other state requires explicit recovery; a new one runs
    under a session-level advisory lease with strict persistence.
    """

    fingerprint = str(plan["experiment_fingerprint"])
    async with research_results_repository.experiment_execution_lock(
        fingerprint=fingerprint
    ) as lease:
        if not lease.acquired:
            raise ClosedLearningEvolutionBlocked(
                "A matching historical evolution experiment is active"
            )

        experiment, created = await (
            research_results_repository
            .create_idempotent_experiment_locked(
                lease=lease,
                plan=plan,
            )
        )
        _verify_experiment_identity(
            experiment=experiment,
            plan=plan,
        )
        experiment_id = UUID(str(experiment["id"]))
        status = str(experiment.get("status") or "").strip()
        persisted = {
            "experiment_id": str(experiment_id),
            "experiment_fingerprint": fingerprint,
            "reused": not created,
        }

        if not created:
            if status == "completed":
                summary = experiment.get("summary")
                if not isinstance(summary, dict) or not summary:
                    raise ClosedLearningEvolutionBlocked(
                        "Completed evolution experiment has no summary"
                    )
                return {
                    "summary": deepcopy(summary),
                    "persisted_experiment": persisted,
                }
            raise ClosedLearningEvolutionBlocked(
                "Existing evolution experiment requires explicit "
                f"recovery: status={status or 'unknown'}"
            )

        async def ownership_check() -> None:
            try:
                await (
                    research_results_repository
                    .assert_execution_lease_alive(
                        lease=lease
                    )
                )
            except ResearchResultsRepositoryError as exc:
                raise WalkForwardExecutionInterrupted(
                    "Closed learning experiment ownership was lost"
                ) from exc

        kwargs = dict(execution_kwargs)
        kwargs.update(
            {
                "research_repository": research_results_repository,
                "research_experiment_id": experiment_id,
                "strict_persistence": True,
                "ownership_check": ownership_check,
                "project_knowledge_on_completion": False,
            }
        )
        report = await executor(**kwargs)
        if isinstance(report, dict):
            report = dict(report)
            report["persisted_experiment"] = persisted
        return report


def _build_persisted_executor(
    *,
    evolution_run: dict[str, Any],
    test_plan: dict[str, Any],
    parent_binding: dict[str, Any],
    child_candidate: dict[str, Any],
    research_results_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]],
) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def persisted_executor(**kwargs: Any) -> dict[str, Any]:
        role = (
            "child"
            if isinstance(
                kwargs.get("research_entry_gate_spec"),
                dict,
            )
            else "parent"
        )
        plan = _experiment_plan(
            evolution_run=evolution_run,
            test_plan=test_plan,
            parent_binding=parent_binding,
            child_candidate=child_candidate,
            role=role,
            kwargs=kwargs,
        )
        return await execute_persisted_experiment_plan(
            plan=plan,
            research_results_repository=research_results_repository,
            executor=executor,
            execution_kwargs=kwargs,
        )

    return persisted_executor


async def run_closed_learning_evolution(
    *,
    evolution_run: dict[str, Any],
    settings: Settings,
    worker_id: str,
    evolution_repository: Any,
    knowledge_repository: Any,
    challenger_repository: Any,
    research_results_repository: Any,
    executor: Callable[..., Awaitable[dict[str, Any]]] = (
        execute_walk_forward
    ),
) -> dict[str, Any]:
    run_id = UUID(str(evolution_run["id"]))
    lease_minutes = int(settings.research_worker_lease_minutes)
    synthesis = _synthesis(evolution_run)

    try:
        test_plan = build_hypothesis_test_plan(
            ranking=deepcopy(synthesis["ranking"]),
            settings=settings,
        )
    except HypothesisTestPlanError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"D4 blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="d4_test_plan",
        artifact_key="d4_test_plan",
        artifact=test_plan,
        lease_minutes=lease_minutes,
    )

    scope = test_plan["historical_test"]["scope"]
    lineage = str(scope.get("lineage") or "").strip() or None
    strategy_version = (
        str(scope.get("strategy_version") or "").strip()
        or None
    )
    strategy_versions = await challenger_repository.list_strategy_versions(
        lineage=lineage,
        version=strategy_version,
        limit=500,
    )
    champion_history = await challenger_repository.list_champion_history(
        limit=500
    )
    try:
        parent_binding = select_parent_strategy(
            test_plan=test_plan,
            strategy_versions=strategy_versions,
            champion_history=champion_history,
        )
    except ParentStrategySelectionError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"E1 blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="e1_parent_binding",
        artifact_key="e1_parent_binding",
        artifact=parent_binding,
        lease_minutes=lease_minutes,
    )

    rule_ids = list(
        test_plan["mutation_contract"].get(
            "rule_knowledge_item_ids"
        )
        or []
    )
    knowledge_items = await knowledge_repository.get_items_by_ids(
        item_ids=rule_ids
    )
    try:
        child_candidate = build_immutable_child_candidate(
            test_plan=test_plan,
            parent_binding=parent_binding,
            knowledge_items=knowledge_items,
        )
    except ImmutableChildCandidateError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"E2 blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="e2_child_candidate",
        artifact_key="e2_child_candidate",
        artifact=child_candidate,
        lease_minutes=lease_minutes,
    )

    try:
        execution_contract = build_research_execution_contract(
            test_plan=test_plan,
            parent_binding=parent_binding,
            child_candidate=child_candidate,
            workers=max(
                1,
                min(
                    int(settings.research_walk_forward_workers),
                    3,
                ),
            ),
        )
    except ResearchChildExecutionError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"E3 contract blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="e3_execution_contract",
        artifact_key="e3_execution_contract",
        artifact=execution_contract,
        lease_minutes=lease_minutes,
    )

    persisted_executor = _build_persisted_executor(
        evolution_run=evolution_run,
        test_plan=test_plan,
        parent_binding=parent_binding,
        child_candidate=child_candidate,
        research_results_repository=research_results_repository,
        executor=executor,
    )
    try:
        execution_report = await execute_research_pair(
            contract=execution_contract,
            settings=settings,
            executor=persisted_executor,
        )
    except ResearchChildExecutionError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"E3 execution blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="e3_execution_report",
        artifact_key="e3_execution_report",
        artifact=execution_report,
        lease_minutes=lease_minutes,
    )

    try:
        comparison = compare_historical_parent_child(
            test_plan=test_plan,
            child_candidate=child_candidate,
            execution_report=execution_report,
        )
    except HistoricalParentChildComparisonError as exc:
        raise ClosedLearningEvolutionBlocked(
            f"E4 blocked: {exc}"
        ) from exc
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="e4_comparison",
        artifact_key="e4_comparison",
        artifact=comparison,
        lease_minutes=lease_minutes,
    )

    projection = await project_evolution_comparison_knowledge(
        knowledge_repository=knowledge_repository,
        evolution_run=evolution_run,
        test_plan=test_plan,
        parent_binding=parent_binding,
        child_candidate=child_candidate,
        execution_report=execution_report,
        comparison=comparison,
    )
    await evolution_repository.save_artifact(
        run_id=run_id,
        worker_id=worker_id,
        stage="knowledge_projection",
        artifact_key="knowledge_projection",
        artifact=projection,
        lease_minutes=lease_minutes,
    )
    await evolution_repository.complete(
        run_id=run_id,
        worker_id=worker_id,
        projection_run_id=str(
            projection["projection_run_id"]
        ),
    )
    return {
        "evolution_run_id": str(run_id),
        "comparison": comparison,
        "knowledge_projection": projection,
        "authority": {
            "candidate_creation": False,
            "challenger_creation": False,
            "paper": False,
            "risk_guard": False,
            "promotion": False,
            "live": False,
        },
        # SUCCESS is never PAPER authority. A later, separately gated bridge
        # (autonomous_challenger_bridge) may turn a fully validated SUCCESS
        # into a canonical Strategy Version + Challenger.
        "challenger_bridge": "autonomous_challenger_bridge_v1",
    }


async def process_closed_learning_evolution_once(
    *,
    settings: Settings,
    worker_id: str,
    evolution_repository: Any | None = None,
    knowledge_repository: Any | None = None,
    challenger_repository: Any | None = None,
    research_results_repository: Any | None = None,
    executor: Callable[..., Awaitable[dict[str, Any]]] = (
        execute_walk_forward
    ),
    candidate_repository: Any | None = None,
    learning_repository: Any | None = None,
    evidence_repository: Any | None = None,
) -> int:
    if not str(settings.database_url or "").strip():
        return 0

    evolution_repository = (
        evolution_repository
        or PostgresClosedLearningEvolutionRepository(
            database_url=settings.database_url
        )
    )
    knowledge_repository = (
        knowledge_repository
        or PostgresKnowledgeRepository(
            database_url=settings.database_url
        )
    )
    challenger_repository = (
        challenger_repository
        or PostgresChallengerRepository(
            database_url=settings.database_url
        )
    )
    research_results_repository = (
        research_results_repository
        or PostgresResearchResultsRepository(
            database_url=settings.database_url
        )
    )

    parameter_track_enabled = bool(
        getattr(settings, "research_auto_parameter_evolution_enabled", False)
    )
    if parameter_track_enabled:
        evolution_run = await evolution_repository.claim_next(
            worker_id=worker_id,
            lease_minutes=int(settings.research_worker_lease_minutes),
            tracks=(EVOLUTION_TRACK_RULE, EVOLUTION_TRACK_PARAMETER),
        )
    else:
        # Parameter-genome runs stay queued (never claimed) until
        # RESEARCH_AUTO_PARAMETER_EVOLUTION_ENABLED=true.
        evolution_run = await evolution_repository.claim_next(
            worker_id=worker_id,
            lease_minutes=int(settings.research_worker_lease_minutes),
        )
    if evolution_run is None:
        return 0

    run_id = UUID(str(evolution_run["id"]))
    track = str(
        evolution_run.get("evolution_track") or EVOLUTION_TRACK_RULE
    )
    try:
        if track == EVOLUTION_TRACK_PARAMETER:
            if not parameter_track_enabled:
                raise ClosedLearningEvolutionBlocked(
                    "Parameter evolution track is disabled"
                )
            from app.services.autonomous_parameter_evolution import (
                run_parameter_evolution,
            )
            from app.services.evidence_policy_repository import (
                PostgresEvidencePolicyRepository,
            )
            from app.services.learning_analysis_repository import (
                PostgresLearningAnalysisRepository,
            )
            from app.services.strategy_candidate_repository import (
                PostgresStrategyCandidateRepository,
            )

            candidate_repository = (
                candidate_repository
                or PostgresStrategyCandidateRepository(
                    database_url=settings.database_url
                )
            )
            outcome = await run_parameter_evolution(
                evolution_run=evolution_run,
                settings=settings,
                worker_id=worker_id,
                evolution_repository=evolution_repository,
                candidate_repository=candidate_repository,
                research_results_repository=research_results_repository,
                learning_repository=(
                    learning_repository
                    or PostgresLearningAnalysisRepository(
                        database_url=settings.database_url
                    )
                ),
                evidence_repository=(
                    evidence_repository
                    or PostgresEvidencePolicyRepository(
                        database_url=settings.database_url
                    )
                ),
                executor=executor,
            )
            print(
                "[research-runner] parameter_evolution "
                f"run_id={run_id} status=completed "
                f"classification={outcome['classification']} "
                "paper_authority=false live_authority=false",
                flush=True,
            )
        else:
            await run_closed_learning_evolution(
                evolution_run=evolution_run,
                settings=settings,
                worker_id=worker_id,
                evolution_repository=evolution_repository,
                knowledge_repository=knowledge_repository,
                challenger_repository=challenger_repository,
                research_results_repository=research_results_repository,
                executor=executor,
            )
            print(
                "[research-runner] closed_learning_evolution "
                f"run_id={run_id} status=completed "
                "paper_authority=false live_authority=false",
                flush=True,
            )
    except ClosedLearningEvolutionBlocked as exc:
        from app.services.autonomous_parameter_evolution import (
            AutonomousParameterEvolutionBlocked,
        )

        # Only a policy block rejects the candidate. Recovery states such as
        # an orphaned in-progress experiment after a restart leave the
        # candidate untouched so an operator can recover the run.
        if (
            track == EVOLUTION_TRACK_PARAMETER
            and isinstance(exc, AutonomousParameterEvolutionBlocked)
            and evolution_run.get("source_candidate_id")
            and candidate_repository is not None
        ):
            try:
                await candidate_repository.update_candidate_status(
                    candidate_id=UUID(
                        str(evolution_run["source_candidate_id"])
                    ),
                    status="rejected",
                    validation_summary={
                        "final_status": "blocked",
                        "reason": str(exc)[:2000],
                        "evolution_run_id": str(run_id),
                        "paper_promotion_allowed": False,
                    },
                )
            except Exception as status_exc:
                print(
                    "[research-runner] parameter_evolution "
                    f"run_id={run_id} candidate_status_update_error="
                    f"{type(status_exc).__name__}: {status_exc}",
                    flush=True,
                )
        await evolution_repository.mark_terminal(
            run_id=run_id,
            worker_id=worker_id,
            status="blocked",
            stage="research_review",
            error_metadata={
                "type": type(exc).__name__,
                "message": str(exc)[:2000],
            },
        )
        print(
            "[research-runner] closed_learning_evolution "
            f"run_id={run_id} status=blocked "
            f"reason={exc} execution_authority=false",
            flush=True,
        )
    except Exception as exc:
        await evolution_repository.mark_terminal(
            run_id=run_id,
            worker_id=worker_id,
            status="failed",
            stage="failed",
            error_metadata={
                "type": type(exc).__name__,
                "message": str(exc)[:2000],
            },
        )
        print(
            "[research-runner] closed_learning_evolution "
            f"run_id={run_id} status=failed "
            f"error={type(exc).__name__}: {exc} "
            "execution_authority=false",
            flush=True,
        )
    return 1


__all__ = [
    "ClosedLearningEvolutionBlocked",
    "ClosedLearningEvolutionError",
    "process_closed_learning_evolution_once",
    "run_closed_learning_evolution",
]
