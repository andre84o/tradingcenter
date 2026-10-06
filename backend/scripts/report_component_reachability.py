from __future__ import annotations

import asyncio
import json

from app.config import get_settings
from app.services.component_reachability_audit import (
    build_component_reachability_audit,
)
from app.services.repository_factory import (
    create_intelligence_repository,
)


async def run() -> dict:
    settings = get_settings()
    repository = create_intelligence_repository(settings)
    intelligence_run = await repository.get_latest_completed_run()
    return build_component_reachability_audit(
        settings=settings,
        intelligence_run=intelligence_run,
    )


def main() -> None:
    result = asyncio.run(run())
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    main()
