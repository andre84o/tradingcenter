from __future__ import annotations

import argparse
import asyncio
import socket

from app.config import get_settings
from app.services.autonomous_challenger_bridge import (
    process_autonomous_challenger_bridge_once,
)
from app.services.autonomous_trader_repository import (
    PostgresAutonomousTraderRepository,
)
from app.services.autonomous_trader_validation import (
    process_autonomous_trader_validation_once,
)
from app.services.closed_learning_evolution import (
    process_closed_learning_evolution_once,
)
from app.services.closed_learning_evolution_repository import (
    PostgresClosedLearningEvolutionRepository,
)
from app.services.research_repository import PostgresResearchRepository
from app.workers.research import _process_candidate_validation

TASK_CANDIDATE_VALIDATION = "candidate-validation"
SUPPORTED_TASKS = (TASK_CANDIDATE_VALIDATION,)


async def run_task_once(task: str) -> int:
    settings = get_settings()
    if not settings.research_learning_enabled:
        return 0
    if not settings.research_isolated_runner_enabled:
        return 0
    if task != TASK_CANDIDATE_VALIDATION:
        raise ValueError(f"Unsupported isolated research task: {task}")

    repository = PostgresResearchRepository(
        database_url=settings.database_url
    )
    worker_id = f"{socket.gethostname()}-research-runner"
    processed = await _process_candidate_validation(
        repository=repository,
        settings=settings,
        worker_id=worker_id,
    )
    if processed > 0:
        return processed

    processed = await process_closed_learning_evolution_once(
        settings=settings,
        worker_id=worker_id,
    )
    if processed > 0:
        return processed

    # Agent #1 autonomous-trader children (AGENT1_AUTONOMOUS_VALIDATION_ENABLED,
    # default off): only when validation and evolution are idle. Research
    # only; activation stays an operator command.
    processed = await process_autonomous_trader_validation_once(
        settings=settings,
        worker_id=worker_id,
    )
    if processed > 0:
        return processed

    # Candidate validation and evolution have priority. When idle, turn any
    # fully gated research SUCCESS into a canonical eligible Challenger
    # (RESEARCH_AUTO_CHALLENGER_ENABLED, default off). Never PAPER/LIVE.
    bridge = await process_autonomous_challenger_bridge_once(
        settings=settings
    )
    return int(bridge.get("created") or 0)


async def run_forever(task: str) -> None:
    settings = get_settings()
    worker_id = f"{socket.gethostname()}-research-runner"
    recovered_on_start = 0
    if (
        settings.research_learning_enabled
        and settings.research_isolated_runner_enabled
    ):
        repository = PostgresResearchRepository(
            database_url=settings.database_url
        )
        recovered_on_start = (
            await repository.release_worker_leases(
                worker_id=worker_id
            )
        )
        evolution_repository = (
            PostgresClosedLearningEvolutionRepository(
                database_url=settings.database_url
            )
        )
        recovered_on_start += (
            await evolution_repository.release_worker_leases(
                worker_id=worker_id
            )
        )
        if settings.agent1_autonomous_validation_enabled:
            recovered_on_start += await PostgresAutonomousTraderRepository(
                database_url=settings.database_url
            ).release_worker_leases(worker_id=worker_id)

    print(
        "[research-runner] started "
        f"enabled={settings.research_isolated_runner_enabled} "
        f"task={task} "
        f"poll_seconds={settings.research_runner_poll_seconds} "
        f"walk_forward_workers={settings.research_walk_forward_workers} "
        "auto_parameter_evolution="
        f"{settings.research_auto_parameter_evolution_enabled} "
        f"auto_challenger={settings.research_auto_challenger_enabled} "
        "agent1_autonomous_validation="
        f"{settings.agent1_autonomous_validation_enabled} "
        f"restart_recovered={recovered_on_start} "
        "execution_authority=false",
        flush=True,
    )
    while True:
        try:
            processed = await run_task_once(task)
            if settings.research_isolated_runner_enabled:
                print(
                    "[research-runner] cycle "
                    f"task={task} processed={processed} "
                    "execution_authority=false",
                    flush=True,
                )
        except Exception as exc:
            print(
                "[research-runner] unexpected_error="
                f"{type(exc).__name__}: {exc}",
                flush=True,
            )
        await asyncio.sleep(
            settings.research_runner_poll_seconds
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--task",
        choices=SUPPORTED_TASKS,
        default=TASK_CANDIDATE_VALIDATION,
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one isolated research task cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        processed = asyncio.run(run_task_once(args.task))
        print(
            "[research-runner] once "
            f"task={args.task} processed={processed} "
            "execution_authority=false",
            flush=True,
        )
        return

    asyncio.run(run_forever(args.task))


if __name__ == "__main__":
    main()
