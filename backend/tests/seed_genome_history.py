"""Seed genomes as they were when each golden baseline was frozen."""

import copy

from app.services.agent_strategy import SEED_AGENT_GENOMES

# LEGACY_BASELINE, V2_BASELINE and V3_BASELINE were frozen before step 4,
# when macro-swing used macro weight 1.7 and entry threshold 0.30.
PRE_STEP4_SEED_OVERRIDES = {
    "macro-swing": {
        "weights": {"quant": 0.6, "news": 0.8, "macro": 1.7, "chief": 0.9},
        "entry_threshold": 0.30,
    },
}


def pre_step4_seed_genomes() -> list[dict]:
    genomes = copy.deepcopy(SEED_AGENT_GENOMES)
    for genome in genomes:
        genome.update(
            copy.deepcopy(
                PRE_STEP4_SEED_OVERRIDES.get(genome["lineage"], {})
            )
        )
    return genomes
