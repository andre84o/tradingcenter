from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.config import Settings
from app.services.post_trade_experiment_policy import (
    BENCHMARK_INTERVAL_MINUTES,
    BENCHMARK_SMA_LOOKBACK,
    STRUCTURE_CACHE_MODE,
    fingerprint_payload,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)


ADAPTER_VERSION = "profit-protection-historical-adapter-v1"
EXIT_POLICY_VERSION = "profit-protection-trailing-v1"
SOURCE_RESEARCH_TYPE = "profit_protection_research_v1"
SELECTED_VARIANT_KEY = (
    "activation_1.0000pct__trail_0.5000pct"
)
SELECTED_ACTIVATION_PCT = Decimal("0.0100")
SELECTED_TRAIL_PCT = Decimal("0.0050")
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
SOURCE_MARKET_DATA_PROVIDER = "kraken"


class ProfitProtectionHistoricalAdapterError(RuntimeError):
    pass


def _decimal(value: Any, name: str) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ProfitProtectionHistoricalAdapterError(
            f"{name} must be a finite number"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ProfitProtectionHistoricalAdapterError(
            f"{name} must be a finite number"
        ) from exc
    if not parsed.is_finite():
        raise ProfitProtectionHistoricalAdapterError(
            f"{name} must be a finite number"
        )
    return parsed


def _number_string(value: Any) -> str:
    parsed = _decimal(value, "number")
    if parsed == 0:
        return "0"
    rendered = format(parsed.normalize(), "f")
    if "." in rendered:
        rendered = rendered.rstrip("0").rstrip(".")
    return rendered or "0"


def _utc_iso(value: Any) -> str:
    if isinstance(value, datetime):
        parsed = value
    else:
        raw = str(value).strip()
        try:
            if len(raw) == 10:
                parsed = datetime.combine(
                    datetime.fromisoformat(raw).date(),
                    time.min,
                    tzinfo=timezone.utc,
                )
            else:
                parsed = datetime.fromisoformat(
                    raw.replace("Z", "+00:00")
                )
        except ValueError as exc:
            raise ProfitProtectionHistoricalAdapterError(
                f"Invalid timestamp: {value!r}"
            ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(
        timespec="seconds"
    )


def _normalize_symbol(value: Any) -> str:
    symbol = str(value or "").strip().upper()
    if not symbol or "/" not in symbol:
        raise ProfitProtectionHistoricalAdapterError(
            "Historical validation symbol must use BASE/QUOTE"
        )
    base, quote = symbol.split("/", 1)
    if not base or not quote:
        raise ProfitProtectionHistoricalAdapterError(
            "Historical validation symbol must use BASE/QUOTE"
        )
    return f"{base}/{quote}"


def _validation_protocol(
    *,
    settings: Settings,
    symbol: str,
) -> dict[str, Any]:
    return {
        "symbol": _normalize_symbol(symbol),
        "evaluation_start": _utc_iso(
            settings.research_validation_start_date
        ),
        "evaluation_end": _utc_iso(
            settings.research_validation_end_date
        ),
        "train_days": int(
            settings.research_walk_forward_train_days
        ),
        "test_days": int(
            settings.research_walk_forward_test_days
        ),
        "purge_minutes": int(
            settings.research_walk_forward_purge_minutes
        ),
        "embargo_days": int(
            settings.research_walk_forward_embargo_days
        ),
        "benchmark_interval_minutes": BENCHMARK_INTERVAL_MINUTES,
        "benchmark_sma_lookback": BENCHMARK_SMA_LOOKBACK,
        "structure_cache_mode": STRUCTURE_CACHE_MODE,
    }


def _source_lineage(
    source_result: dict[str, Any],
) -> str:
    population = source_result.get("population")
    lineages = (
        population.get("lineages")
        if isinstance(population, dict)
        else None
    )
    if not isinstance(lineages, list) or len(lineages) != 1:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research must contain exactly one lineage"
        )
    lineage = str(lineages[0] or "").strip()
    if not lineage:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research lineage is missing"
        )
    return lineage


def _selected_source_variant(
    source_result: dict[str, Any],
) -> dict[str, Any]:
    counterfactual = source_result.get("counterfactual")
    variants = (
        counterfactual.get("variants")
        if isinstance(counterfactual, dict)
        else None
    )
    if not isinstance(variants, dict):
        raise ProfitProtectionHistoricalAdapterError(
            "Source research has no counterfactual variants"
        )
    selected = variants.get(SELECTED_VARIANT_KEY)
    if not isinstance(selected, dict):
        raise ProfitProtectionHistoricalAdapterError(
            "Source research is missing the frozen 1.0/0.5 variant"
        )

    activation = _decimal(
        selected.get("activation_pct"),
        "selected activation_pct",
    )
    trail = _decimal(
        selected.get("trail_pct"),
        "selected trail_pct",
    )
    if (
        activation != SELECTED_ACTIVATION_PCT
        or trail != SELECTED_TRAIL_PCT
    ):
        raise ProfitProtectionHistoricalAdapterError(
            "Frozen source variant parameters do not match 1.0/0.5"
        )

    summary = selected.get("summary")
    if not isinstance(summary, dict):
        raise ProfitProtectionHistoricalAdapterError(
            "Frozen source variant summary is missing"
        )
    if int(summary.get("triggered") or 0) <= 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Frozen source variant has no triggered PAPER episodes"
        )
    if int(summary.get("improved") or 0) <= 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Frozen source variant has no improved PAPER episodes"
        )
    if int(summary.get("worsened") or 0) != 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Frozen source variant worsened PAPER episodes"
        )
    return selected


def _validate_source_result(
    source_result: dict[str, Any],
) -> None:
    if source_result.get("research_type") != SOURCE_RESEARCH_TYPE:
        raise ProfitProtectionHistoricalAdapterError(
            "Historical adapter requires Profit Protection Research v1"
        )
    if source_result.get("read_only") is not True:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research is not marked read-only"
        )
    if int(source_result.get("database_writes") or 0) != 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research reports database writes"
        )
    if int(source_result.get("ai_provider_calls") or 0) != 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research reports AI provider calls"
        )
    if source_result.get("paper_behavior_changed") is not False:
        raise ProfitProtectionHistoricalAdapterError(
            "Source research does not prove PAPER stayed unchanged"
        )
    evidence = source_result.get("evidence_policy")
    if (
        not isinstance(evidence, dict)
        or evidence.get("promotion_evidence") is not False
    ):
        raise ProfitProtectionHistoricalAdapterError(
            "Source research evidence policy is not research-only"
        )


def build_profit_protection_historical_plans(
    *,
    source_result: dict[str, Any],
    settings: Settings,
    symbols: Iterable[str] = DEFAULT_SYMBOLS,
) -> list[dict[str, Any]]:
    _validate_source_result(source_result)
    selected = _selected_source_variant(source_result)
    lineage = _source_lineage(source_result)

    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        raise ProfitProtectionHistoricalAdapterError(
            f"No baseline genome for lineage={lineage}"
        )
    if baseline.source != "seed":
        raise ProfitProtectionHistoricalAdapterError(
            "Profit-protection historical adapter v1 "
            "requires a PAPER seed lineage"
        )

    cost = source_result.get("cost_assumptions")
    if not isinstance(cost, dict):
        raise ProfitProtectionHistoricalAdapterError(
            "Source research cost assumptions are missing"
        )
    fee_bps = _decimal(
        cost.get("paper_fee_bps"),
        "source paper_fee_bps",
    )
    slippage_bps = _decimal(
        cost.get("paper_slippage_bps"),
        "source paper_slippage_bps",
    )
    if fee_bps < 0 or slippage_bps < 0:
        raise ProfitProtectionHistoricalAdapterError(
            "Source fee/slippage cannot be negative"
        )

    baseline_genome = deepcopy(baseline.genome)
    baseline_genome_fingerprint = fingerprint_payload(
        baseline_genome
    )
    source_fingerprint = fingerprint_payload(source_result)

    selected_summary = deepcopy(selected["summary"])
    research_exit_policy = {
        "policy_version": EXIT_POLICY_VERSION,
        "activation_pct": _number_string(
            SELECTED_ACTIVATION_PCT
        ),
        "trail_pct": _number_string(
            SELECTED_TRAIL_PCT
        ),
        "entry_reference": "entry_fill_price",
        "high_water_source": (
            "prior_closed_base_candles_only"
        ),
        "same_candle_activation_and_stop": False,
        "gap_fill_rule": "worse_of_stop_or_candle_open",
        "exit_reason": "research_trailing_stop_exit",
    }

    execution_protocol = (
        build_walk_forward_execution_protocol(settings)
    )
    execution_protocol["market_data_provider"] = (
        SOURCE_MARKET_DATA_PROVIDER
    )
    execution_protocol["fee_bps"] = _number_string(fee_bps)
    execution_protocol["slippage_bps"] = _number_string(
        slippage_bps
    )

    normalized_symbols: list[str] = []
    for value in symbols:
        symbol = _normalize_symbol(value)
        if symbol not in normalized_symbols:
            normalized_symbols.append(symbol)
    if not normalized_symbols:
        raise ProfitProtectionHistoricalAdapterError(
            "At least one historical validation symbol is required"
        )

    variants = (
        ("baseline", None, "0"),
        (
            "derived_profit_protection",
            research_exit_policy,
            "1",
        ),
    )

    plans: list[dict[str, Any]] = []
    for symbol in normalized_symbols:
        validation_protocol = _validation_protocol(
            settings=settings,
            symbol=symbol,
        )
        for role, exit_policy, variant_value in variants:
            identity = {
                "adapter_version": ADAPTER_VERSION,
                "source_research_type": SOURCE_RESEARCH_TYPE,
                "source_result_fingerprint": source_fingerprint,
                "selected_variant_key": SELECTED_VARIANT_KEY,
                "selected_activation_pct": _number_string(
                    SELECTED_ACTIVATION_PCT
                ),
                "selected_trail_pct": _number_string(
                    SELECTED_TRAIL_PCT
                ),
                "variant_role": role,
                "research_exit_policy": deepcopy(exit_policy),
                "baseline_genome_fingerprint": (
                    baseline_genome_fingerprint
                ),
                "backtest_mode": "faithful",
                "validation_protocol": validation_protocol,
                "execution_protocol": execution_protocol,
            }
            experiment_fingerprint = fingerprint_payload(
                identity
            )
            config_snapshot = {
                "adapter_version": ADAPTER_VERSION,
                "generation_mode": "deterministic",
                "source_research_type": SOURCE_RESEARCH_TYPE,
                "source_generated_at": source_result.get(
                    "generated_at"
                ),
                "source_result_fingerprint": source_fingerprint,
                "selected_variant_key": SELECTED_VARIANT_KEY,
                "selected_source_summary": selected_summary,
                "variant_role": role,
                "variant_value": variant_value,
                "baseline_source": {
                    "lineage": baseline.lineage,
                    "source": baseline.source,
                    "strategy_type": baseline.strategy_type,
                    "genome_fingerprint": (
                        baseline_genome_fingerprint
                    ),
                },
                "genome": deepcopy(baseline_genome),
                "variant_genome_fingerprint": (
                    baseline_genome_fingerprint
                ),
                "research_exit_policy": deepcopy(exit_policy),
                "validation_protocol": deepcopy(
                    validation_protocol
                ),
                "execution_protocol": deepcopy(
                    execution_protocol
                ),
                "backtest_mode": "faithful",
                "source_market_data_provider": {
                    "provider": SOURCE_MARKET_DATA_PROVIDER,
                    "provenance": (
                        "Profit Protection Research v1 "
                        "hard-coded market_candles exchange"
                    ),
                },
                "authority": {
                    "execution_authority": False,
                    "paper_mutation_allowed": False,
                    "candidate_creation_allowed": False,
                    "automatic_downstream_validation_allowed": False,
                    "promotion_allowed": False,
                },
                "experiment_identity": identity,
                "experiment_fingerprint": experiment_fingerprint,
            }
            plans.append(
                {
                    "candidate_id": None,
                    "name": (
                        f"{lineage} profit protection "
                        f"{role} {symbol}"
                    ),
                    "experiment_type": "walk_forward",
                    "symbol": symbol,
                    "lineage": lineage,
                    "strategy_type": baseline.strategy_type,
                    "mode": "faithful",
                    "evaluation_start": datetime.fromisoformat(
                        validation_protocol["evaluation_start"]
                    ),
                    "evaluation_end": datetime.fromisoformat(
                        validation_protocol["evaluation_end"]
                    ),
                    "train_days": validation_protocol[
                        "train_days"
                    ],
                    "test_days": validation_protocol[
                        "test_days"
                    ],
                    "purge_minutes": validation_protocol[
                        "purge_minutes"
                    ],
                    "embargo_days": validation_protocol[
                        "embargo_days"
                    ],
                    "benchmark_interval_minutes": (
                        validation_protocol[
                            "benchmark_interval_minutes"
                        ]
                    ),
                    "benchmark_sma_lookback": (
                        validation_protocol[
                            "benchmark_sma_lookback"
                        ]
                    ),
                    "structure_cache_mode": (
                        validation_protocol[
                            "structure_cache_mode"
                        ]
                    ),
                    "strategy_version": lineage,
                    "config_snapshot": config_snapshot,
                    "experiment_fingerprint": (
                        experiment_fingerprint
                    ),
                    "variant_role": role,
                    "variant_value": variant_value,
                }
            )

    return plans


__all__ = [
    "ADAPTER_VERSION",
    "DEFAULT_SYMBOLS",
    "EXIT_POLICY_VERSION",
    "ProfitProtectionHistoricalAdapterError",
    "SELECTED_ACTIVATION_PCT",
    "SELECTED_TRAIL_PCT",
    "SELECTED_VARIANT_KEY",
    "build_profit_protection_historical_plans",
]
