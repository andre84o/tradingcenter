"""Seed genomes as they were when each golden baseline was frozen."""

import copy

from app.services.agent_strategy import SEED_AGENT_GENOMES

# V4_BASELINE (and every earlier baseline) was frozen before step 5, when
# balanced-day, news-reactive-day and conservative-day weighted 1m and no seed
# had a primary timeframe or a News entry filter.
STEP5_KEYS = (
    "primary_timeframe",
    "confirmation_timeframes",
    "news_entry_filter",
)
PRE_STEP5_SEED_OVERRIDES = {
    "balanced-day": {
        "timeframe_weights": {"1": 0.25, "5": 0.30, "15": 0.30, "60": 0.15},
    },
    "news-reactive-day": {
        "timeframe_weights": {"1": 0.35, "5": 0.30, "15": 0.25, "60": 0.10},
    },
    "conservative-day": {
        "timeframe_weights": {"1": 0.15, "5": 0.25, "15": 0.35, "60": 0.25},
    },
}

# LEGACY_BASELINE, V2_BASELINE and V3_BASELINE were frozen before step 4,
# when macro-swing used macro weight 1.7 and entry threshold 0.30.
PRE_STEP4_SEED_OVERRIDES = {
    "macro-swing": {
        "weights": {"quant": 0.6, "news": 0.8, "macro": 1.7, "chief": 0.9},
        "entry_threshold": 0.30,
    },
}


def _with_overrides(genomes: list[dict], overrides: dict) -> list[dict]:
    genomes = copy.deepcopy(genomes)
    for genome in genomes:
        genome.update(copy.deepcopy(overrides.get(genome["lineage"], {})))
    return genomes


def pre_step5_seed_genomes() -> list[dict]:
    genomes = copy.deepcopy(SEED_AGENT_GENOMES)
    for genome in genomes:
        for key in STEP5_KEYS:
            genome.pop(key, None)
    return _with_overrides(genomes, PRE_STEP5_SEED_OVERRIDES)


def pre_step4_seed_genomes() -> list[dict]:
    return _with_overrides(pre_step5_seed_genomes(), PRE_STEP4_SEED_OVERRIDES)
