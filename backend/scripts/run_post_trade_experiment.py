import argparse
import asyncio
import json
from uuid import UUID

from app.config import get_settings
from app.services.post_trade_experiment_runner import (
    run_post_trade_candidate_experiments,
)


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Run deterministic historical experiment variants for "
            "one post-trade strategy candidate. Research-only."
        )
    )
    parser.add_argument("--candidate-id", required=True)
    parser.add_argument("--symbol")
    parser.add_argument(
        "--prepared-cache-dir",
        default="/tmp/tradingcenter-prepared-cache",
    )
    parser.add_argument(
        "--rebuild-prepared-cache",
        action="store_true",
    )
    args = parser.parse_args()

    result = await run_post_trade_candidate_experiments(
        candidate_id=UUID(args.candidate_id),
        settings=get_settings(),
        symbol=args.symbol,
        prepared_cache_dir=args.prepared_cache_dir,
        rebuild_prepared_cache=args.rebuild_prepared_cache,
    )
    print("=== POST-TRADE EXPERIMENT RUNNER ===")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
