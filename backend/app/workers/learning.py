from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timedelta, timezone

from app.config import get_settings
from app.services.learning import (
    build_trade_learning_outcome,
    compute_ai_shadow_outcome,
    compute_forward_outcome,
    reconstruct_closed_trade_episodes,
)
from app.services.learning_repository import (
    LearningRepositoryError,
    PostgresLearningRepository,
)
from app.services.lifecycle_metrics import (
    compute_lifecycle_r_evidence,
)


async def run_learning_cycle() -> dict[str, int]:
    settings = get_settings()
    if not settings.learning_enabled:
        return {
            "forward_labels": 0,
            "ai_shadow_outcomes": 0,
            "trade_outcomes": 0,
            "lifecycle_r_outcomes": 0,
        }

    repository = PostgresLearningRepository(
        database_url=settings.database_url
    )
    now = datetime.now(timezone.utc)
    forward_labels = 0
    ai_shadow_outcomes = 0

    for horizon in settings.learning_horizon_list:
        pending = await repository.get_pending_decisions(
            horizon_minutes=horizon,
            now=now,
            limit=settings.learning_decision_batch_size,
        )
        for decision in pending:
            decision_at = decision["created_at"]
            horizon_at = decision_at + timedelta(
                minutes=horizon
            )
            market_snapshot = (
                decision.get("market_snapshot") or {}
            )
            exchange = str(
                market_snapshot.get("source")
                or settings.market_data_provider
            ).lower()

            candles = await repository.get_market_candles(
                exchange=exchange,
                symbol=str(decision["symbol"]),
                start=decision_at,
                end=horizon_at,
                interval_minutes=1,
            )
            outcome = compute_forward_outcome(
                decision=decision,
                candles=candles,
                horizon_minutes=horizon,
            )
            if outcome is None:
                continue
            await repository.save_forward_outcome(
                outcome
            )
            forward_labels += 1

        ai_outputs = await repository.get_pending_ai_outputs(
            horizon_minutes=horizon,
            now=now,
            limit=settings.learning_decision_batch_size,
        )
        for output_row in ai_outputs:
            prediction_at = output_row["run_started_at"]
            horizon_at = prediction_at + timedelta(
                minutes=horizon
            )
            for symbol in output_row.get("symbols") or []:
                candles = await repository.get_market_candles(
                    exchange=str(
                        output_row.get("exchange")
                        or settings.market_data_provider
                    ).lower(),
                    symbol=str(symbol),
                    start=prediction_at,
                    end=horizon_at,
                    interval_minutes=1,
                )
                shadow_outcome = compute_ai_shadow_outcome(
                    output_row=output_row,
                    symbol=str(symbol),
                    candles=candles,
                    horizon_minutes=horizon,
                )
                if shadow_outcome is None:
                    continue
                await repository.save_ai_shadow_outcome(
                    shadow_outcome
                )
                ai_shadow_outcomes += 1

    trades = await repository.get_all_paper_trades()
    episodes = reconstruct_closed_trade_episodes(
        trades
    )
    existing = (
        await repository.get_existing_closing_trade_ids()
    )
    trade_outcomes = 0

    for episode in episodes:
        if episode["closing_trade_id"] in existing:
            continue

        decision_ids = list(
            dict.fromkeys(
                [
                    *episode["entry_decision_ids"],
                    *episode["exit_decision_ids"],
                ]
            )
        )
        decisions = await repository.get_decisions(
            decision_ids
        )
        path_candles = (
            await repository.get_market_candles(
                exchange=settings.market_data_provider,
                symbol=episode["symbol"],
                start=datetime.fromisoformat(
                    episode["opened_at"]
                ),
                end=datetime.fromisoformat(
                    episode["closed_at"]
                )
                + timedelta(minutes=1),
                interval_minutes=1,
            )
        )
        entry_ai_cost = (
            await repository.get_entry_ai_cost(
                agent_id=episode["agent_id"],
                entry_decision_ids=episode[
                    "entry_decision_ids"
                ],
            )
        )
        outcome = build_trade_learning_outcome(
            episode=episode,
            decisions=decisions,
            path_candles=path_candles,
            entry_ai_cost_usd=entry_ai_cost,
        )
        await repository.save_trade_learning_outcome(
            outcome
        )
        trade_outcomes += 1

    lifecycle_r_outcomes = 0
    pending_lifecycle = (
        await repository.get_pending_lifecycle_evidence()
    )
    for lifecycle_outcome in pending_lifecycle:
        tranches = await repository.get_lifecycle_entry_tranches(
            list(lifecycle_outcome.get("entry_trade_ids") or [])
        )
        evidence = compute_lifecycle_r_evidence(
            outcome=lifecycle_outcome,
            entry_tranches=tranches,
        )
        await repository.save_lifecycle_r_evidence(
            outcome_id=lifecycle_outcome["id"],
            evidence=evidence,
        )
        lifecycle_r_outcomes += 1

    return {
        "forward_labels": forward_labels,
        "ai_shadow_outcomes": ai_shadow_outcomes,
        "trade_outcomes": trade_outcomes,
        "lifecycle_r_outcomes": lifecycle_r_outcomes,
    }


async def run_forever() -> None:
    settings = get_settings()
    print(
        "[learning] started "
        f"enabled={settings.learning_enabled} "
        f"horizons={settings.learning_horizon_list} "
        f"poll_seconds={settings.learning_poll_seconds}",
        flush=True,
    )

    while True:
        try:
            result = await run_learning_cycle()
            if settings.learning_enabled:
                print(
                    "[learning] cycle "
                    f"forward_labels={result['forward_labels']} "
                    "ai_shadow_outcomes="
                    f"{result['ai_shadow_outcomes']} "
                    f"trade_outcomes={result['trade_outcomes']} "
                    "lifecycle_r_outcomes="
                    f"{result['lifecycle_r_outcomes']}",
                    flush=True,
                )
        except LearningRepositoryError as exc:
            print(
                f"[learning] repository_error={exc}",
                flush=True,
            )
        except Exception as exc:
            print(
                f"[learning] unexpected_error={exc}",
                flush=True,
            )

        await asyncio.sleep(
            settings.learning_poll_seconds
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run one learning cycle and exit",
    )
    args = parser.parse_args()

    if args.once:
        result = asyncio.run(run_learning_cycle())
        print(
            "[learning] once "
            f"forward_labels={result['forward_labels']} "
            "ai_shadow_outcomes="
            f"{result['ai_shadow_outcomes']} "
            f"trade_outcomes={result['trade_outcomes']} "
            "lifecycle_r_outcomes="
            f"{result['lifecycle_r_outcomes']}",
            flush=True,
        )
        return

    asyncio.run(run_forever())


if __name__ == "__main__":
    main()
