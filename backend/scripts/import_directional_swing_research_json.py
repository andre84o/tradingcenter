from __future__ import annotations

import argparse
import asyncio
import json
from calendar import monthrange
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from uuid import UUID

from app.config import get_settings
from app.services.directional_swing_experiment import (
    build_directional_swing_experiment_plan,
    directional_swing_summary,
)
from app.services.repository_factory import (
    create_research_results_repository,
)


TIMEFRAMES = (1, 5, 15, 60, 240, 1440)
HISTORY_CANDLES = 240
WARMUP_REQUIRED = 200


def _month_window(value: str) -> tuple[datetime, datetime]:
    year_text, month_text = value.split("-", 1)
    year = int(year_text)
    month = int(month_text)
    monthrange(year, month)
    start = datetime(
        year,
        month,
        1,
        tzinfo=timezone.utc,
    )
    end = (
        datetime(
            year + 1,
            1,
            1,
            tzinfo=timezone.utc,
        )
        if month == 12
        else datetime(
            year,
            month + 1,
            1,
            tzinfo=timezone.utc,
        )
    )
    return start, end


async def _import_file(
    *,
    path: Path,
    exchange: str,
) -> list[dict[str, str | bool]]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    profile = payload.get("profile")
    if not isinstance(profile, dict):
        raise ValueError(
            f"{path}: profile object is required"
        )
    friction = payload.get("friction")
    if not isinstance(friction, dict):
        raise ValueError(
            f"{path}: friction object is required"
        )
    windows = payload.get("windows")
    if not isinstance(windows, list) or not windows:
        raise ValueError(
            f"{path}: at least one window is required"
        )

    settings = get_settings()
    repository = create_research_results_repository(
        settings
    )
    imported: list[dict[str, str | bool]] = []

    for result in windows:
        if not isinstance(result, dict):
            raise ValueError(
                f"{path}: window must be an object"
            )
        symbol = str(result.get("symbol") or "").strip()
        month = str(result.get("month") or "").strip()
        lineage = str(result.get("lineage") or "").strip()
        if not symbol or not month or not lineage:
            raise ValueError(
                f"{path}: symbol/month/lineage are required"
            )

        start, entry_end = _month_window(month)
        exit_tail_end = entry_end + timedelta(
            days=8,
            minutes=2,
        )
        initial_capital = Decimal(
            str(result["initial_capital_usd"])
        )
        fee_bps = Decimal(str(friction["fee_bps"]))
        slippage_bps = Decimal(
            str(friction["slippage_bps"])
        )

        plan = build_directional_swing_experiment_plan(
            exchange=exchange,
            symbol=symbol,
            lineage=lineage,
            profile=profile,
            initial_capital_usd=initial_capital,
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            evaluation_start=start,
            entry_window_end=entry_end,
            exit_tail_end=exit_tail_end,
            base_interval_minutes=1,
            evaluation_interval_minutes=15,
            history_candles=HISTORY_CANDLES,
            warmup_required=WARMUP_REQUIRED,
            timeframes=TIMEFRAMES,
        )
        experiment, created = (
            await repository.create_idempotent_experiment(
                plan=plan
            )
        )
        experiment_id = UUID(str(experiment["id"]))
        frozen_result = {
            **result,
            "research_experiment_id": str(
                experiment_id
            ),
            "backfilled_from_json": str(path),
        }

        await repository.upsert_directional_swing_window(
            experiment_id=experiment_id,
            result=frozen_result,
            evaluation_start=start,
            entry_window_end=entry_end,
            exit_tail_end=exit_tail_end,
        )
        await repository.mark_experiment_status(
            experiment_id=experiment_id,
            status="completed",
            summary={
                **directional_swing_summary(
                    frozen_result
                ),
                "backfilled_from_json": str(path),
            },
            error_metadata={},
        )
        imported.append(
            {
                "symbol": symbol,
                "month": month,
                "experiment_id": str(experiment_id),
                "created": created,
                "policy_version": str(
                    profile.get("policy_version")
                    or ""
                ),
            }
        )

    return imported


async def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill directional swing JSON research "
            "artifacts into canonical PostgreSQL research results."
        )
    )
    parser.add_argument(
        "--input",
        action="append",
        required=True,
        help=(
            "JSON output path. Repeat --input for "
            "multiple artifacts."
        ),
    )
    parser.add_argument(
        "--exchange",
        default="kraken",
    )
    args = parser.parse_args()

    all_imported: list[dict[str, str | bool]] = []
    for raw_path in args.input:
        path = Path(raw_path)
        if not path.is_file():
            raise SystemExit(
                f"Directional swing JSON not found: {path}"
            )
        rows = await _import_file(
            path=path,
            exchange=args.exchange,
        )
        all_imported.extend(rows)

    print(
        json.dumps(
            {
                "database_persisted": True,
                "imported": all_imported,
            },
            indent=2,
            sort_keys=True,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
