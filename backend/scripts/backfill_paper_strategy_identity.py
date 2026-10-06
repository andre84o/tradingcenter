from __future__ import annotations

import argparse
import asyncio
import json
from typing import Any
from uuid import UUID

from psycopg import AsyncConnection
from psycopg.rows import dict_row

from app.config import get_settings
from app.services.knowledge_bank import canonical_fingerprint


def _mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _uuid_text(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return str(UUID(text))


async def run(*, dry_run: bool) -> dict[str, Any]:
    settings = get_settings()
    conn = await AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    )
    try:
        async with conn.cursor() as cur:
            await cur.execute(
                """
                select
                  d.id,
                  d.strategy_version_id,
                  d.genome_fingerprint,
                  d.strategy_snapshot,
                  a.strategy_version_id as history_strategy_version_id
                from public.agent_decisions d
                left join public.paper_feature_history_audits a
                  on a.decision_id = d.id
                where d.strategy_version_id is null
                   or d.genome_fingerprint is null
                order by d.created_at asc, d.id asc
                """
            )
            decisions = [
                dict(row)
                for row in await cur.fetchall()
            ]

            activation_ids: set[int] = set()
            for row in decisions:
                snapshot = _mapping(row.get("strategy_snapshot"))
                activation = _mapping(
                    snapshot.get("paper_activation")
                )
                raw_activation_id = activation.get("activation_id")
                try:
                    if raw_activation_id is not None:
                        activation_ids.add(int(raw_activation_id))
                except (TypeError, ValueError):
                    continue

            activation_versions: dict[int, str] = {}
            if activation_ids:
                await cur.execute(
                    """
                    select id, strategy_version_id
                    from public.paper_strategy_activations
                    where id = any(%s::bigint[])
                    """,
                    (sorted(activation_ids),),
                )
                activation_versions = {
                    int(row["id"]): str(row["strategy_version_id"])
                    for row in await cur.fetchall()
                }

            decision_updates: list[
                tuple[str | None, str | None, UUID]
            ] = []
            for row in decisions:
                snapshot = _mapping(row.get("strategy_snapshot"))
                genome = _mapping(snapshot.get("agent_genome"))
                fingerprint = (
                    str(row["genome_fingerprint"])
                    if row.get("genome_fingerprint")
                    else (
                        canonical_fingerprint(genome)
                        if genome
                        else None
                    )
                )

                strategy_version_id = _uuid_text(
                    row.get("strategy_version_id")
                )
                if strategy_version_id is None:
                    strategy_version_id = _uuid_text(
                        row.get("history_strategy_version_id")
                    )
                if strategy_version_id is None:
                    activation = _mapping(
                        snapshot.get("paper_activation")
                    )
                    try:
                        activation_id = int(
                            activation.get("activation_id")
                        )
                    except (TypeError, ValueError):
                        activation_id = None
                    if activation_id is not None:
                        strategy_version_id = activation_versions.get(
                            activation_id
                        )

                if (
                    strategy_version_id
                    != _uuid_text(row.get("strategy_version_id"))
                    or fingerprint
                    != (
                        str(row["genome_fingerprint"])
                        if row.get("genome_fingerprint")
                        else None
                    )
                ):
                    decision_updates.append(
                        (
                            strategy_version_id,
                            fingerprint,
                            UUID(str(row["id"])),
                        )
                    )

            if decision_updates and not dry_run:
                await cur.executemany(
                    """
                    update public.agent_decisions
                    set strategy_version_id = %s,
                        genome_fingerprint = %s
                    where id = %s
                    """,
                    decision_updates,
                )

            await cur.execute(
                """
                select
                  id,
                  strategy_version_id,
                  genome_fingerprint
                from public.agent_decisions
                """
            )
            decision_identity = {
                str(row["id"]): {
                    "strategy_version_id": _uuid_text(
                        row.get("strategy_version_id")
                    ),
                    "genome_fingerprint": (
                        str(row["genome_fingerprint"])
                        if row.get("genome_fingerprint")
                        else None
                    ),
                }
                for row in await cur.fetchall()
            }
            if dry_run:
                for strategy_version_id, fingerprint, decision_id in (
                    decision_updates
                ):
                    decision_identity[str(decision_id)] = {
                        "strategy_version_id": strategy_version_id,
                        "genome_fingerprint": fingerprint,
                    }

            await cur.execute(
                """
                select
                  id,
                  entry_decision_ids,
                  entry_genome,
                  entry_strategy_version_id,
                  entry_genome_fingerprint
                from public.trade_learning_outcomes
                where entry_strategy_version_id is null
                   or entry_genome_fingerprint is null
                order by opened_at asc, id asc
                """
            )
            outcomes = [
                dict(row)
                for row in await cur.fetchall()
            ]

            outcome_updates: list[
                tuple[str | None, str | None, UUID]
            ] = []
            conflicts: list[str] = []
            for row in outcomes:
                identities = [
                    decision_identity.get(str(decision_id), {})
                    for decision_id in (
                        row.get("entry_decision_ids") or []
                    )
                ]
                strategy_versions = {
                    str(identity["strategy_version_id"])
                    for identity in identities
                    if identity.get("strategy_version_id")
                }
                fingerprints = {
                    str(identity["genome_fingerprint"])
                    for identity in identities
                    if identity.get("genome_fingerprint")
                }
                if len(strategy_versions) > 1 or len(fingerprints) > 1:
                    conflicts.append(str(row["id"]))
                    continue

                strategy_version_id = _uuid_text(
                    row.get("entry_strategy_version_id")
                )
                if strategy_version_id is None and strategy_versions:
                    strategy_version_id = next(iter(strategy_versions))

                fingerprint = (
                    str(row["entry_genome_fingerprint"])
                    if row.get("entry_genome_fingerprint")
                    else None
                )
                if fingerprint is None and fingerprints:
                    fingerprint = next(iter(fingerprints))
                if fingerprint is None:
                    genome = _mapping(row.get("entry_genome"))
                    if genome:
                        fingerprint = canonical_fingerprint(genome)

                if (
                    strategy_version_id
                    != _uuid_text(row.get("entry_strategy_version_id"))
                    or fingerprint
                    != (
                        str(row["entry_genome_fingerprint"])
                        if row.get("entry_genome_fingerprint")
                        else None
                    )
                ):
                    outcome_updates.append(
                        (
                            strategy_version_id,
                            fingerprint,
                            UUID(str(row["id"])),
                        )
                    )

            if outcome_updates and not dry_run:
                await cur.executemany(
                    """
                    update public.trade_learning_outcomes
                    set entry_strategy_version_id = %s,
                        entry_genome_fingerprint = %s,
                        updated_at = now()
                    where id = %s
                    """,
                    outcome_updates,
                )

        if dry_run:
            await conn.rollback()
        else:
            await conn.commit()

        return {
            "dry_run": dry_run,
            "decision_candidates": len(decisions),
            "decision_updates": len(decision_updates),
            "trade_outcome_candidates": len(outcomes),
            "trade_outcome_updates": len(outcome_updates),
            "conflict_count": len(conflicts),
            "conflict_outcome_ids": conflicts,
        }
    except Exception:
        await conn.rollback()
        raise
    finally:
        await conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Backfill immutable PAPER strategy identity on decisions and "
            "trade-learning outcomes."
        )
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist changes. Without this flag the script is dry-run only.",
    )
    args = parser.parse_args()
    result = asyncio.run(run(dry_run=not args.apply))
    print(
        json.dumps(
            result,
            indent=2,
            sort_keys=True,
            default=str,
        )
    )


if __name__ == "__main__":
    main()
