from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from typing import Any, Mapping

from app.config import Settings
from app.services.research_feature_engine import (
    FEATURE_ENGINE_VERSION,
    genome_uses_history_engine,
)
from app.services.research_timeframe_synthesis import (
    TIMEFRAME_SYNTHESIS_VERSION,
    is_synthetic_timeframe,
)
from app.services.backtest import REPLAY_SEMANTICS_LIVE_ALIGNED
from app.services.price_action import SMC_FEATURE_KEYS
from app.services.backtest_fees import FEE_MODEL_LEGACY, backtest_fee_bps, fee_model
from app.services.backtest_analysis import (
    _PRIOR_HIGH_REFERENCES,
    PRIOR_HIGH_REFERENCE_VERSION,
)
from app.services.strategy_registry import (
    WEIGHTED_SIGNAL_V1,
    get_strategy_definition,
    required_timeframes_for_genome,
    research_evaluation_interval_for_genome,
    research_history_candles_for_genome,
)

CHECKPOINT_VERSION = "research-validation-checkpoint-v2"

# Quant snapshot features added after prepared caches existed (SMA200,
# #517; Smart Money Concepts, #521). Until the cache fingerprint carried the
# snapshot schema (backtest_cache.quant_snapshot_schema), a window could
# reuse a cache file without them and a rule reading them never fired
# (2026-10-28: SMA200 v4 took 0 trades on ETH). A genome that reads one of
# them gets this conditional key, so those checkpoints are recomputed and
# every other checkpoint stays byte-identical.
QUANT_FEATURE_SET_VERSION = "quant-feature-set-2026-10-28"
LATE_QUANT_FEATURES = frozenset({
    "sma_200",
    "sma_200_distance_pct",
    "sma_200_warmup_complete",
    *SMC_FEATURE_KEYS,
})


def _genome_reads_any(genome: Any, names: frozenset[str]) -> bool:
    """Whether a genome's rules or adapters read one of ``names`` (a
    compiled Strategy Lab comparison ``lab_<a>_<op>_<b>`` included)."""
    if isinstance(genome, dict):
        for key, value in genome.items():
            if key in {"feature", "field", "compare_to"} and isinstance(value, str):
                text = value.strip().lower()
                if text in names or (
                    text.startswith("lab_") and any(name in text for name in names)
                ):
                    return True
            elif key == "primitive_features" and isinstance(value, list):
                if any(str(item).strip().lower() in names for item in value):
                    return True
            elif _genome_reads_any(value, names):
                return True
    elif isinstance(genome, list):
        return any(_genome_reads_any(item, names) for item in genome)
    return False

_NON_EXECUTION_RULE_SPEC_KEYS = {
    "feature_builder_version",
    "feature_registry_version",
}


def _execution_genome_for_checkpoint(
    candidate: dict[str, Any],
) -> dict[str, Any]:
    genome = candidate.get("genome")
    if not isinstance(genome, dict):
        return {}

    normalized = deepcopy(genome)
    rule_spec = normalized.get("rule_spec")
    if isinstance(rule_spec, dict):
        normalized["rule_spec"] = {
            key: value
            for key, value in rule_spec.items()
            if key not in _NON_EXECUTION_RULE_SPEC_KEYS
        }
    return normalized


KRAKEN_SPOT_HISTORY = {"venue": "kraken", "market_type": "SPOT"}


def _history_source_key(
    history_source: Mapping[str, Any] | None,
) -> dict[str, str] | None:
    """The conditional checkpoint key for a non-Kraken history (P7)."""
    if history_source is None:
        return None
    venue = str(history_source.get("venue") or "").strip().lower()
    market_type = str(history_source.get("market_type") or "").strip().upper()
    if not venue or market_type not in {"SPOT", "FUTURES"}:
        raise ValueError("history_source needs a venue and SPOT or FUTURES")
    if venue == "kraken" and market_type == "SPOT":
        return None
    key = {"venue": venue, "market_type": market_type}
    for optional in ("price_kind", "table", "version"):
        if history_source.get(optional):
            key[optional] = str(history_source[optional])
    return key


def validation_checkpoint_fingerprint(
    *,
    candidate: dict[str, Any],
    settings: Settings,
    benchmark_interval: int = 240,
    history_source: Mapping[str, Any] | None = None,
) -> str:
    """Execution-semantic identity of one candidate validation.

    ``history_source`` names the history a validation reads (P7). Kraken
    SPOT history (``historical_candles``), the default, adds nothing, so
    every Kraken checkpoint stays byte-identical; any other venue or market
    type adds ``market.history_source`` and can never match a Kraken
    checkpoint.
    """
    payload = {
        "checkpoint_version": CHECKPOINT_VERSION,
        "validation_version": "research-validation-v1",
        "candidate": {
            "id": str(candidate.get("id") or ""),
            "lineage": candidate.get("lineage"),
            "strategy_type": candidate.get("strategy_type"),
            "genome": _execution_genome_for_checkpoint(
                candidate
            ),
        },
        "market": {
            "provider": settings.market_data_provider.lower(),
            "symbols": settings.market_data_symbol_list,
            "benchmark_interval": benchmark_interval,
        },
        "validation": {
            "start": settings.research_validation_start_date,
            "end": settings.research_validation_end_date,
            "backtest_days": settings.research_backtest_days,
            "walk_forward_train_days": (
                settings.research_walk_forward_train_days
            ),
            "walk_forward_test_days": (
                settings.research_walk_forward_test_days
            ),
            "walk_forward_purge_minutes": (
                settings.research_walk_forward_purge_minutes
            ),
            "walk_forward_embargo_days": (
                settings.research_walk_forward_embargo_days
            ),
        },
        "execution": {
            # The fee owner is app.services.backtest_fees (P8b; with
            # FEE_MODEL=okx-fees-v1 the OKX fee of the market type).
            "fee_bps": str(
                backtest_fee_bps(
                    settings,
                    venue=(history_source or KRAKEN_SPOT_HISTORY).get("venue"),
                    market_type=(history_source or KRAKEN_SPOT_HISTORY).get(
                        "market_type"
                    ),
                )
            ),
            "slippage_bps": str(settings.paper_slippage_bps),
            "max_volume_participation_pct": str(
                settings.research_max_volume_participation_pct
            ),
            "evaluation_interval_minutes": (
                research_evaluation_interval_for_genome(
                    candidate.get("genome") or {},
                    default=max(1, settings.intelligence_poll_seconds // 60),
                )
            ),
            "quant_history_candles": research_history_candles_for_genome(
                candidate.get("genome") or {},
                default=settings.quant_history_candles,
            ),
            "quant_min_candles": settings.quant_min_candles,
        },
    }
    source = _history_source_key(history_source)
    if source is not None:
        payload["market"]["history_source"] = source
    if fee_model(settings) != FEE_MODEL_LEGACY:
        # okx-fees-v1: an OKX fee of the same size as an old Kraken
        # PAPER_FEE_BPS never reuses that checkpoint (the legacy payload
        # stays unchanged).
        payload["execution"]["fee_model"] = fee_model(settings)
    anchor = getattr(settings, "research_walk_forward_anchor", "train")
    if anchor != "train":
        # Different window placement: checkpoints of the default placement
        # never match (the default payload stays unchanged).
        payload["validation"]["walk_forward_anchor"] = anchor
    genome = candidate.get("genome") or {}
    if isinstance(genome, dict):
        required_timeframes = required_timeframes_for_genome(
            genome
        )
        if any(
            is_synthetic_timeframe(interval)
            for interval in required_timeframes
        ):
            payload["execution"][
                "timeframe_synthesis_version"
            ] = TIMEFRAME_SYNTHESIS_VERSION
    if (
        isinstance(genome, dict)
        and get_strategy_definition(genome).strategy_type
        == WEIGHTED_SIGNAL_V1.strategy_type
    ):
        # Only weighted genomes change decisions under live-aligned replay,
        # so only their checkpoints are invalidated by the new semantics.
        payload["execution"][
            "replay_decision_semantics"
        ] = REPLAY_SEMANTICS_LIVE_ALIGNED
    if isinstance(genome, dict) and _genome_reads_any(
        genome.get("rule_spec"), LATE_QUANT_FEATURES
    ):
        payload["execution"][
            "quant_feature_set_version"
        ] = QUANT_FEATURE_SET_VERSION
    if (
        isinstance(genome, dict)
        and genome_uses_history_engine(genome)
    ):
        payload["execution"][
            "feature_engine_version"
        ] = FEATURE_ENGINE_VERSION

    entry_risk = (
        genome.get("research_entry_risk") if isinstance(genome, dict) else None
    )
    if (
        isinstance(entry_risk, dict)
        and entry_risk.get("reference") in _PRIOR_HIGH_REFERENCES
    ):
        # Windows replayed before the prior-high fix rejected every entry.
        payload["execution"][
            "prior_high_reference_version"
        ] = PRIOR_HIGH_REFERENCE_VERSION

    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def index_validation_checkpoints(
    rows: list[dict[str, Any]],
) -> dict[tuple[str, str, int], dict[str, Any]]:
    indexed: dict[
        tuple[str, str, int],
        dict[str, Any],
    ] = {}
    for row in rows:
        payload = row.get("payload")
        if not isinstance(payload, dict):
            continue
        key = (
            str(row.get("symbol") or ""),
            str(row.get("checkpoint_kind") or ""),
            int(row.get("window_index") or 0),
        )
        indexed[key] = payload
    return indexed


def preflight_checkpoint_matches(
    payload: dict[str, Any] | None,
    *,
    history_start: str,
    history_end: str,
    preflight_start: str,
) -> bool:
    if not isinstance(payload, dict):
        return False
    return (
        payload.get("checkpoint_version")
        == CHECKPOINT_VERSION
        and payload.get("history_start") == history_start
        and payload.get("history_end") == history_end
        and payload.get("preflight_start") == preflight_start
        and isinstance(payload.get("result"), dict)
        and bool(payload.get("backtest_id"))
    )


def walk_forward_checkpoint_matches(
    payload: dict[str, Any] | None,
    *,
    window: dict[str, Any],
) -> bool:
    if not isinstance(payload, dict):
        return False
    return (
        payload.get("checkpoint_version")
        == CHECKPOINT_VERSION
        and payload.get("window") == window
        and isinstance(payload.get("result"), dict)
    )
