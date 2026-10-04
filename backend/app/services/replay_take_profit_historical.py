from __future__ import annotations

from copy import deepcopy
from datetime import datetime, time, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Iterable
from uuid import UUID

from app.config import Settings
from app.services.fixed_entry_replay import (
    REPLAY_VERSION,
    fingerprint_source_result,
    validate_frozen_friction,
)
from app.services.post_trade_experiment_policy import (
    BENCHMARK_INTERVAL_MINUTES,
    BENCHMARK_SMA_LOOKBACK,
    STRUCTURE_CACHE_MODE,
    fingerprint_payload,
)
from app.services.post_trade_parameter_policy import (
    decimal_parameter_value,
)
from app.services.strategy_baseline import get_strategy_baseline
from app.services.walk_forward_runner import (
    build_walk_forward_execution_protocol,
)


ADAPTER_VERSION = "replay-take-profit-historical-adapter-v1"
FORMULA_VERSION = "fill-target-to-market-rr-v1"
SELECTED_REPLAY_VARIANT_ID = "take_profit:t1.50"
GENERATION_MODE = "deterministic"
DEFAULT_SYMBOLS = ("BTC/USD", "ETH/USD")
BPS = Decimal("10000")
ONE = Decimal("1")
ONE_HUNDRED = Decimal("100")


class ReplayTakeProfitAdapterError(RuntimeError):
    pass


def _decimal(value: Any, name: str) -> Decimal:
    if value is None or isinstance(value, bool):
        raise ReplayTakeProfitAdapterError(
            f"{name} must be a finite number"
        )
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ReplayTakeProfitAdapterError(
            f"{name} must be a finite number"
        ) from exc
    if not parsed.is_finite():
        raise ReplayTakeProfitAdapterError(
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
            raise ReplayTakeProfitAdapterError(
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
        raise ReplayTakeProfitAdapterError(
            "Historical validation symbol must use BASE/QUOTE"
        )
    base, quote = symbol.split("/", 1)
    if not base or not quote:
        raise ReplayTakeProfitAdapterError(
            "Historical validation symbol must use BASE/QUOTE"
        )
    return f"{base}/{quote}"


def derive_take_profit_rr(
    *,
    replay_target_return_pct: Decimal,
    frozen_slippage_bps: Decimal,
    baseline_stop_loss_pct: Decimal,
) -> dict[str, Decimal]:
    if replay_target_return_pct <= 0:
        raise ReplayTakeProfitAdapterError(
            "Replay target return must be positive"
        )
    if frozen_slippage_bps < 0 or frozen_slippage_bps >= BPS:
        raise ReplayTakeProfitAdapterError(
            "Frozen slippage_bps is outside valid range"
        )
    if baseline_stop_loss_pct <= 0:
        raise ReplayTakeProfitAdapterError(
            "Baseline stop_loss_pct must be positive"
        )

    slippage_ratio = frozen_slippage_bps / BPS
    replay_target_ratio = (
        replay_target_return_pct / ONE_HUNDRED
    )
    market_target_ratio = (
        (ONE + slippage_ratio)
        * (ONE + replay_target_ratio)
        - ONE
    )
    derived_rr = market_target_ratio / baseline_stop_loss_pct

    return {
        "entry_slippage_ratio": slippage_ratio,
        "replay_target_return_pct": replay_target_return_pct,
        "derived_market_target_return_pct": (
            market_target_ratio * ONE_HUNDRED
        ),
        "derived_take_profit_rr": derived_rr,
    }


def _selected_variant(
    replay_result: dict[str, Any],
) -> dict[str, Any]:
    rows = replay_result.get("variant_recovery_ranking")
    if not isinstance(rows, list):
        raise ReplayTakeProfitAdapterError(
            "Replay result has no variant recovery ranking"
        )

    selected = next(
        (
            dict(row)
            for row in rows
            if (
                isinstance(row, dict)
                and str(row.get("variant_id") or "")
                == SELECTED_REPLAY_VARIANT_ID
            )
        ),
        None,
    )
    if selected is None:
        raise ReplayTakeProfitAdapterError(
            "Replay result is missing selected take-profit variant"
        )
    if selected.get("family") != "take_profit_sensitivity":
        raise ReplayTakeProfitAdapterError(
            "Selected replay variant is not take_profit_sensitivity"
        )
    if int(selected.get("intrabar_ambiguous_count") or 0) != 0:
        raise ReplayTakeProfitAdapterError(
            "Selected replay take-profit variant is intrabar ambiguous"
        )
    if int(selected.get("trades_worsened") or 0) != 0:
        raise ReplayTakeProfitAdapterError(
            "Selected replay take-profit variant worsened source trades"
        )
    if int(selected.get("became_profitable") or 0) <= 0:
        raise ReplayTakeProfitAdapterError(
            "Selected replay take-profit variant has no profitable recoveries"
        )

    parameters = selected.get("parameters")
    if not isinstance(parameters, dict):
        raise ReplayTakeProfitAdapterError(
            "Selected replay variant parameters are missing"
        )
    target = _decimal(
        parameters.get("target_return_pct"),
        "replay target_return_pct",
    )
    if target <= 0:
        raise ReplayTakeProfitAdapterError(
            "Selected replay target_return_pct must be positive"
        )
    return selected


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


def build_replay_take_profit_historical_plans(
    *,
    replay_run_id: UUID | str,
    replay_result: dict[str, Any],
    settings: Settings,
    symbols: Iterable[str] = DEFAULT_SYMBOLS,
) -> list[dict[str, Any]]:
    if replay_result.get("analyzer_version") != REPLAY_VERSION:
        raise ReplayTakeProfitAdapterError(
            "Adapter requires Fixed-Entry Counterfactual Replay v1"
        )
    if replay_result.get("ranking_scope") != (
        "loss_only_hypothesis_recovery_not_strategy_selection"
    ):
        raise ReplayTakeProfitAdapterError(
            "Replay ranking scope is not loss-only recovery"
        )

    selected = _selected_variant(replay_result)
    frozen = replay_result.get("frozen_friction")
    if not isinstance(frozen, dict):
        raise ReplayTakeProfitAdapterError(
            "Replay frozen friction snapshot is missing"
        )
    fee_bps = _decimal(
        frozen.get("fee_bps"),
        "frozen fee_bps",
    )
    slippage_bps = _decimal(
        frozen.get("slippage_bps"),
        "frozen slippage_bps",
    )
    break_even = _decimal(
        frozen.get("break_even_mfe_pct"),
        "frozen break_even_mfe_pct",
    )
    try:
        validate_frozen_friction(
            fee_bps=fee_bps,
            slippage_bps=slippage_bps,
            stored_break_even_mfe_pct=break_even,
        )
    except ValueError as exc:
        raise ReplayTakeProfitAdapterError(str(exc)) from exc

    lineage = str(replay_result.get("lineage") or "").strip()
    baseline = get_strategy_baseline(lineage)
    if baseline is None:
        raise ReplayTakeProfitAdapterError(
            f"No baseline genome for replay lineage={lineage}"
        )
    if baseline.source != "seed":
        raise ReplayTakeProfitAdapterError(
            "Replay historical adapter v1 requires a PAPER seed lineage"
        )

    baseline_genome = deepcopy(baseline.genome)
    stop_loss = decimal_parameter_value(
        baseline_genome,
        "stop_loss_pct",
    )
    baseline_rr = decimal_parameter_value(
        baseline_genome,
        "take_profit_rr",
    )
    if stop_loss is None or stop_loss <= 0:
        raise ReplayTakeProfitAdapterError(
            "Baseline genome has no positive stop_loss_pct"
        )
    if baseline_rr is None or baseline_rr <= 0:
        raise ReplayTakeProfitAdapterError(
            "Baseline genome has no positive take_profit_rr"
        )

    parameters = dict(selected["parameters"])
    target_return = _decimal(
        parameters["target_return_pct"],
        "selected target_return_pct",
    )
    calculation = derive_take_profit_rr(
        replay_target_return_pct=target_return,
        frozen_slippage_bps=slippage_bps,
        baseline_stop_loss_pct=stop_loss,
    )
    derived_rr = calculation["derived_take_profit_rr"]

    replay_fingerprint = fingerprint_source_result(replay_result)
    baseline_genome_fingerprint = fingerprint_payload(
        baseline_genome
    )
    derived_genome = deepcopy(baseline_genome)
    derived_genome["take_profit_rr"] = _number_string(derived_rr)
    derived_genome_fingerprint = fingerprint_payload(
        derived_genome
    )

    adapter_calculation = {
        "formula_version": FORMULA_VERSION,
        "formula": (
            "RR=(((1+slippage_bps/10000)"
            "*(1+replay_target_return_pct/100))-1)"
            "/baseline_stop_loss_pct"
        ),
        "replay_target_return_pct": _number_string(
            calculation["replay_target_return_pct"]
        ),
        "frozen_fee_bps": _number_string(fee_bps),
        "frozen_slippage_bps": _number_string(slippage_bps),
        "frozen_break_even_mfe_pct": _number_string(
            break_even
        ),
        "entry_slippage_ratio": _number_string(
            calculation["entry_slippage_ratio"]
        ),
        "derived_market_target_return_pct": _number_string(
            calculation["derived_market_target_return_pct"]
        ),
        "baseline_stop_loss_pct": _number_string(stop_loss),
        "baseline_take_profit_rr": _number_string(baseline_rr),
        "derived_take_profit_rr": _number_string(derived_rr),
    }

    execution_protocol = (
        build_walk_forward_execution_protocol(settings)
    )
    execution_protocol["market_data_provider"] = str(
        replay_result.get("market_data_provider") or ""
    ).strip().lower()
    if not execution_protocol["market_data_provider"]:
        raise ReplayTakeProfitAdapterError(
            "Replay result is missing frozen market_data_provider"
        )
    execution_protocol["fee_bps"] = _number_string(fee_bps)
    execution_protocol["slippage_bps"] = _number_string(
        slippage_bps
    )

    replay_run_id_string = str(UUID(str(replay_run_id)))
    source_loss_path_run_id = str(
        replay_result.get("source_analysis_run_id") or ""
    ).strip()
    if not source_loss_path_run_id:
        raise ReplayTakeProfitAdapterError(
            "Replay result is missing source loss-path run id"
        )

    normalized_symbols = []
    for value in symbols:
        symbol = _normalize_symbol(value)
        if symbol not in normalized_symbols:
            normalized_symbols.append(symbol)
    if not normalized_symbols:
        raise ReplayTakeProfitAdapterError(
            "At least one historical validation symbol is required"
        )

    plans: list[dict[str, Any]] = []
    variants = (
        (
            "baseline",
            baseline_genome,
            baseline_genome_fingerprint,
            baseline_rr,
        ),
        (
            "derived_take_profit",
            derived_genome,
            derived_genome_fingerprint,
            derived_rr,
        ),
    )

    for symbol in normalized_symbols:
        validation_protocol = _validation_protocol(
            settings=settings,
            symbol=symbol,
        )
        for (
            role,
            genome,
            genome_fingerprint,
            rr_value,
        ) in variants:
            identity = {
                "adapter_version": ADAPTER_VERSION,
                "formula_version": FORMULA_VERSION,
                "source_replay_run_id": replay_run_id_string,
                "source_replay_result_fingerprint": replay_fingerprint,
                "source_loss_path_run_id": source_loss_path_run_id,
                "selected_replay_variant_id": (
                    SELECTED_REPLAY_VARIANT_ID
                ),
                "variant_role": role,
                "parameter": "take_profit_rr",
                "variant_take_profit_rr": _number_string(rr_value),
                "baseline_genome_fingerprint": (
                    baseline_genome_fingerprint
                ),
                "variant_genome_fingerprint": genome_fingerprint,
                "backtest_mode": "faithful",
                "adapter_calculation": adapter_calculation,
                "validation_protocol": validation_protocol,
                "execution_protocol": execution_protocol,
            }
            experiment_fingerprint = fingerprint_payload(identity)
            config_snapshot = {
                "adapter_version": ADAPTER_VERSION,
                "generation_mode": GENERATION_MODE,
                "source_replay_run_id": replay_run_id_string,
                "source_replay_result_fingerprint": replay_fingerprint,
                "source_loss_path_run_id": source_loss_path_run_id,
                "selected_replay_variant": deepcopy(selected),
                "parameter": "take_profit_rr",
                "variant_role": role,
                "baseline_source": {
                    "lineage": baseline.lineage,
                    "source": baseline.source,
                    "strategy_type": baseline.strategy_type,
                    "genome_fingerprint": (
                        baseline_genome_fingerprint
                    ),
                },
                "baseline_genome_snapshot": deepcopy(
                    baseline_genome
                ),
                "variant_genome_fingerprint": genome_fingerprint,
                "genome": deepcopy(genome),
                "adapter_calculation": deepcopy(
                    adapter_calculation
                ),
                "validation_protocol": deepcopy(
                    validation_protocol
                ),
                "execution_protocol": deepcopy(
                    execution_protocol
                ),
                "backtest_mode": "faithful",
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
                        f"{lineage} replay TP {role} {symbol}"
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
                    "train_days": validation_protocol["train_days"],
                    "test_days": validation_protocol["test_days"],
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
                    "variant_value": _number_string(rr_value),
                }
            )

    return plans
