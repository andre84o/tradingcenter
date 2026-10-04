from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from app.services.agent_strategy import SEED_AGENT_GENOMES
from app.services.strategy_registry import (
    RESEARCH_STRATEGY_GENOMES,
    get_strategy_definition,
)


@dataclass(frozen=True)
class StrategyBaseline:
    lineage: str
    source: str
    strategy_type: str
    genome: dict[str, Any]


def get_strategy_baseline(
    lineage: str,
) -> StrategyBaseline | None:
    normalized = str(lineage or "").strip().lower()
    if not normalized:
        return None

    matches: list[tuple[str, dict[str, Any]]] = []
    for source, genomes in (
        ("seed", SEED_AGENT_GENOMES),
        ("research", RESEARCH_STRATEGY_GENOMES),
    ):
        for genome in genomes:
            if (
                str(genome.get("lineage") or "")
                .strip()
                .lower()
                == normalized
            ):
                matches.append((source, genome))

    if not matches:
        return None
    if len(matches) > 1:
        sources = ",".join(source for source, _ in matches)
        raise ValueError(
            f"Ambiguous strategy baseline lineage={lineage} "
            f"sources={sources}"
        )

    source, genome = matches[0]
    snapshot = deepcopy(genome)
    definition = get_strategy_definition(snapshot)
    return StrategyBaseline(
        lineage=str(snapshot.get("lineage") or lineage),
        source=source,
        strategy_type=definition.strategy_type,
        genome=snapshot,
    )


def get_strategy_baseline_genome(
    lineage: str,
) -> dict[str, Any] | None:
    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        return None
    return deepcopy(baseline.genome)
