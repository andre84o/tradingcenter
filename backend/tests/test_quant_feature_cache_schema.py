"""A prepared quant cache never serves snapshots without today's features.

2026-10-28: the SMA200 v4 Research Hub test took 0 trades on ETH/USD (and
BTC/USD block 1) because those windows reused prepared cache files built
before #517, whose snapshots had no ``sma_200``; the rule never fired. The
cache fingerprint and stored version now carry the snapshot's key set
(``backtest_cache.quant_snapshot_schema``), and checkpoints of a genome that
reads SMA200 or Smart Money Concepts features are recomputed
(``research_validation_checkpoint.QUANT_FEATURE_SET_VERSION``).
"""
import gzip
import importlib.util
import pickle
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path

from app.config import Settings
from app.services import backtest_cache
from app.services import research_validation_checkpoint as rvc
from app.services.backtest import PreparedMultitimeframeBacktest
from app.services.price_action import SMC_FEATURE_KEYS

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location(
    "run_trend_following_candidates", ROOT / "scripts/run_trend_following_candidates.py"
)
trend = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(trend)

CANDLES = {1440: [{
    "open_time": "2024-01-01T00:00:00+00:00", "open": "100", "high": "101", "low": "99",
    "close": "100.5", "vwap": "100.2", "volume_base": "10", "trade_count": 2,
}]}
START = datetime(2024, 1, 1, tzinfo=timezone.utc)
END = datetime(2024, 3, 1, tzinfo=timezone.utc)


def fingerprint():
    return backtest_cache.prepared_backtest_fingerprint(
        symbol="ETH/USD", candle_sets=CANDLES, base_interval_minutes=1440,
        evaluation_interval_minutes=1440, history_candles=240, min_candles=40,
        evaluation_start=START, evaluation_end=END,
    )


def prepared():
    return PreparedMultitimeframeBacktest(
        symbol="ETH/USD", base_interval_minutes=1440, evaluation_interval_minutes=1440,
        history_candles=240, min_candles=40, ordered_sets=CANDLES, evaluation_points=[],
        quant_snapshot_computations=0, vwap_estimated=False, evaluation_start=START,
        evaluation_end=END,
    )


def test_the_snapshot_schema_is_derived_from_the_code_and_stable():
    first = backtest_cache.quant_snapshot_schema()
    backtest_cache.quant_snapshot_schema.cache_clear()
    assert backtest_cache.quant_snapshot_schema() == first and len(first) == 16


def test_a_cache_file_written_before_the_schema_is_never_reused(tmp_path):
    """The production failure: a file stored as plain prepared-quant-v1
    (no schema) was a hit. It is now refused."""
    fp = fingerprint()
    path = backtest_cache.prepared_cache_path(cache_dir=tmp_path, symbol="ETH/USD", fingerprint=fp)
    backtest_cache.save_prepared_backtest_cache(path=path, fingerprint=fp, prepared=prepared())
    assert backtest_cache.load_prepared_backtest_cache(path=path, fingerprint=fp, ordered_sets=CANDLES)
    with gzip.open(path, "rb") as handle:
        payload = pickle.load(handle)
    payload["version"] = backtest_cache.CACHE_VERSION  # what pre-fix files carry
    with gzip.open(path, "wb") as handle:
        pickle.dump(payload, handle)
    assert backtest_cache.load_prepared_backtest_cache(path=path, fingerprint=fp, ordered_sets=CANDLES) is None


def test_a_new_snapshot_feature_changes_the_fingerprint_and_refuses_old_files(tmp_path, monkeypatch):
    fp = fingerprint()
    path = backtest_cache.prepared_cache_path(cache_dir=tmp_path, symbol="ETH/USD", fingerprint=fp)
    backtest_cache.save_prepared_backtest_cache(path=path, fingerprint=fp, prepared=prepared())
    monkeypatch.setattr(backtest_cache, "quant_snapshot_schema", lambda: "a-feature-was-added")
    assert fingerprint() != fp
    assert backtest_cache.load_prepared_backtest_cache(path=path, fingerprint=fp, ordered_sets=CANDLES) is None


def candidate(genome):
    return {"id": "22222222-2222-2222-2222-222222222222", "lineage": genome.get("lineage"),
            "strategy_type": "research_rule_spec_v1", "genome": genome}


def genome_of(spec):
    built = trend.build_candidates(spec)
    return built[0]["genome"]


def test_only_genomes_reading_sma200_or_smc_features_get_new_checkpoints(monkeypatch):
    v3 = genome_of("trend-following-candidates-v3")
    v4 = genome_of("trend-following-candidates-v4")
    settings = Settings()
    v3_fp = rvc.validation_checkpoint_fingerprint(candidate=candidate(v3), settings=settings)
    v4_fp = rvc.validation_checkpoint_fingerprint(candidate=candidate(v4), settings=settings)
    monkeypatch.setattr(rvc, "LATE_QUANT_FEATURES", frozenset())
    assert rvc.validation_checkpoint_fingerprint(candidate=candidate(v3), settings=settings) == v3_fp, \
        "an EMA200 genome keeps its checkpoints byte-identical"
    assert rvc.validation_checkpoint_fingerprint(candidate=candidate(v4), settings=settings) != v4_fp, \
        "the SMA200 genome's checkpoints (computed on stale caches) are recomputed"


def test_every_way_a_genome_reads_a_late_feature_is_seen():
    names = rvc.LATE_QUANT_FEATURES
    assert {"sma_200", "sma_200_distance_pct", "sma_200_warmup_complete"} | set(SMC_FEATURE_KEYS) == set(names)
    rule = {"timeframe_minutes": 1440, "feature": "rsi_14", "operator": "gt", "value": 50}
    base = {"entry_rules": [rule], "exit_rules": [], "feature_adapters": {}}
    assert not rvc._genome_reads_any(base, names)
    for change in (
        {"entry_rules": [{**rule, "feature": "in_discount"}]},
        {"exit_rules": [{**rule, "feature": "Break_Of_Structure"}]},
        {"entry_rules": [{**rule, "compare_to": "sma_200"}]},
        {"entry_rules": [{**rule, "feature": "lab_close_price_gt_sma_200"}]},
        {"feature_adapters": {"x": {"primitive_features": ["higher_low", "price_in_bullish_fvg"]}}},
        {"feature_adapters": {"x": {"expression": {"op": "eq", "args": [{"field": "change_of_character"},
                                                                          {"const": "bullish"}]}}}},
    ):
        assert rvc._genome_reads_any({**deepcopy(base), **change}, names), change
