from __future__ import annotations

from typing import Any
from uuid import UUID

from app.config import Settings
from app.services.post_trade_experiment_policy import (
    build_post_trade_experiment_plans,
    fingerprint_payload,
)
from app.services.research_results_repository import (
    PostgresResearchResultsRepository,
    ResearchResultsRepositoryError,
)
from app.services.strategy_candidate_repository import (
    PostgresStrategyCandidateRepository,
)
from app.services.walk_forward_runner import (
    WalkForwardExecutionInterrupted,
    execute_walk_forward,
)


class PostTradeExperimentRunnerError(RuntimeError):
    pass


class ExperimentIdentityMismatch(PostTradeExperimentRunnerError):
    pass


def verify_experiment_identity(
    *,
    experiment: dict[str, Any],
    plan: dict[str, Any],
) -> None:
    config = (
        dict(experiment.get("config_snapshot"))
        if isinstance(experiment.get("config_snapshot"), dict)
        else {}
    )
    identity = (
        dict(config.get("experiment_identity"))
        if isinstance(config.get("experiment_identity"), dict)
        else {}
    )
    stored = str(
        config.get("experiment_fingerprint") or ""
    ).strip()
    planned = str(
        plan.get("experiment_fingerprint") or ""
    ).strip()

    if not identity or not stored or not planned:
        raise ExperimentIdentityMismatch(
            "Experiment identity or fingerprint is missing"
        )
    recomputed = fingerprint_payload(identity)
    if stored != planned or recomputed != stored:
        raise ExperimentIdentityMismatch(
            "Experiment fingerprint does not match frozen identity"
        )

    source_candidate_id = str(
        config.get("source_candidate_id") or ""
    )
    if source_candidate_id != str(plan["candidate_id"]):
        raise ExperimentIdentityMismatch(
            "Experiment candidate provenance does not match plan"
        )

    genome = config.get("genome")
    if not isinstance(genome, dict):
        raise ExperimentIdentityMismatch(
            "Experiment frozen genome is missing"
        )
    genome_fingerprint = str(
        config.get("variant_genome_fingerprint") or ""
    )
    if (
        not genome_fingerprint
        or fingerprint_payload(genome) != genome_fingerprint
    ):
        raise ExperimentIdentityMismatch(
            "Experiment frozen genome fingerprint does not match"
        )

    validation_protocol = config.get("validation_protocol")
    execution_protocol = config.get("execution_protocol")
    if not isinstance(validation_protocol, dict):
        raise ExperimentIdentityMismatch(
            "Experiment validation protocol is missing"
        )
    if not isinstance(execution_protocol, dict):
        raise ExperimentIdentityMismatch(
            "Experiment execution protocol is missing"
        )


async def run_post_trade_candidate_experiments(
    *,
    candidate_id: UUID,
    settings: Settings,
    symbol: str | None = None,
    prepared_cache_dir: str = (
        "/tmp/tradingcenter-prepared-cache"
    ),
    rebuild_prepared_cache: bool = False,
) -> dict[str, Any]:
    if (
        settings.database_backend.strip().lower()
        != "postgres"
        or not settings.database_url.strip()
    ):
        raise PostTradeExperimentRunnerError(
            "Post-trade experiment execution requires PostgreSQL"
        )

    candidate_repository = PostgresStrategyCandidateRepository(
        database_url=settings.database_url
    )
    research_repository = PostgresResearchResultsRepository(
        database_url=settings.database_url
    )
    candidate = await candidate_repository.get_candidate(
        candidate_id=candidate_id
    )
    if candidate is None:
        raise PostTradeExperimentRunnerError(
            f"Strategy candidate not found: {candidate_id}"
        )

    plans = build_post_trade_experiment_plans(
        candidate=candidate,
        settings=settings,
        symbol=symbol,
    )
    outcomes: list[dict[str, Any]] = []

    for plan in plans:
        fingerprint = str(plan["experiment_fingerprint"])
        async with research_repository.experiment_execution_lock(
            fingerprint=fingerprint
        ) as lease:
            if not lease.acquired:
                print(
                    "post_trade_experiment_runner "
                    "action=skip reason=active_execution "
                    f"candidate_id={candidate_id} "
                    f"fingerprint={fingerprint}",
                    flush=True,
                )
                outcomes.append(
                    {
                        "variant_value": plan["variant_value"],
                        "status": "skipped_active_execution",
                        "experiment_fingerprint": fingerprint,
                    }
                )
                continue

            experiment, created = (
                await research_repository
                .create_idempotent_experiment_locked(
                    lease=lease,
                    plan=plan,
                )
            )
            experiment_id = UUID(str(experiment["id"]))
            status = str(experiment.get("status") or "")

            if not created:
                if status == "completed":
                    reason = "completed"
                elif status == "running":
                    reason = "stale_running"
                elif status == "failed":
                    reason = "failed_requires_explicit_retry"
                elif status == "interrupted":
                    reason = "interrupted_requires_explicit_resume"
                else:
                    reason = f"unsupported_status_{status or 'unknown'}"

                print(
                    "post_trade_experiment_runner "
                    f"action=skip reason={reason} "
                    f"experiment_id={experiment_id} "
                    f"candidate_id={candidate_id} "
                    f"fingerprint={fingerprint}",
                    flush=True,
                )
                outcomes.append(
                    {
                        "variant_value": plan["variant_value"],
                        "status": f"skipped_{reason}",
                        "experiment_id": str(experiment_id),
                        "experiment_fingerprint": fingerprint,
                    }
                )
                continue

            try:
                verify_experiment_identity(
                    experiment=experiment,
                    plan=plan,
                )
            except ExperimentIdentityMismatch as exc:
                await research_repository.mark_experiment_status(
                    experiment_id=experiment_id,
                    status="failed",
                    error_metadata={
                        "reason": "experiment_identity_mismatch",
                        "type": type(exc).__name__,
                        "message": str(exc)[:2000],
                    },
                )
                print(
                    "post_trade_experiment_runner "
                    "action=failed "
                    "reason=experiment_identity_mismatch "
                    f"experiment_id={experiment_id}",
                    flush=True,
                )
                raise

            config = dict(experiment["config_snapshot"])
            validation_protocol = dict(
                config["validation_protocol"]
            )
            execution_protocol = dict(
                config["execution_protocol"]
            )
            frozen_genome = dict(config["genome"])

            async def ownership_check() -> None:
                try:
                    await (
                        research_repository
                        .assert_execution_lease_alive(
                            lease=lease
                        )
                    )
                except ResearchResultsRepositoryError as exc:
                    raise WalkForwardExecutionInterrupted(
                        "Execution ownership connection was lost"
                    ) from exc

            print(
                "post_trade_experiment_runner "
                "action=start "
                f"experiment_id={experiment_id} "
                f"candidate_id={candidate_id} "
                f"variant={plan['variant_value']} "
                f"fingerprint={fingerprint}",
                flush=True,
            )

            report = await execute_walk_forward(
                settings=settings,
                symbol=str(validation_protocol["symbol"]),
                lineage=str(experiment["lineage"]),
                genome=frozen_genome,
                evaluation_start=validation_protocol[
                    "evaluation_start"
                ],
                evaluation_end=validation_protocol[
                    "evaluation_end"
                ],
                train_days=int(
                    validation_protocol["train_days"]
                ),
                test_days=int(
                    validation_protocol["test_days"]
                ),
                purge_minutes=int(
                    validation_protocol["purge_minutes"]
                ),
                embargo_days=int(
                    validation_protocol["embargo_days"]
                ),
                benchmark_interval_minutes=int(
                    validation_protocol[
                        "benchmark_interval_minutes"
                    ]
                ),
                benchmark_sma_lookback=int(
                    validation_protocol[
                        "benchmark_sma_lookback"
                    ]
                ),
                structure_cache_mode=str(
                    validation_protocol[
                        "structure_cache_mode"
                    ]
                ),
                execution_protocol=execution_protocol,
                backtest_mode=str(experiment["mode"]),
                workers=1,
                prepared_cache_dir=prepared_cache_dir,
                rebuild_prepared_cache=rebuild_prepared_cache,
                research_repository=research_repository,
                research_experiment_id=experiment_id,
                strict_persistence=True,
                ownership_check=ownership_check,
                selection_trial_count=max(1, len(plans)),
            )
            outcomes.append(
                {
                    "variant_value": plan["variant_value"],
                    "status": "completed",
                    "experiment_id": str(experiment_id),
                    "experiment_fingerprint": fingerprint,
                    "window_count": report["summary"][
                        "window_count"
                    ],
                }
            )

    return {
        "candidate_id": str(candidate_id),
        "plan_count": len(plans),
        "outcomes": outcomes,
        "historical_validation_started": False,
        "evidence_policy_started": False,
        "strategy_version_created": False,
    }
