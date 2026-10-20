"""breakout-trend-v2: 1h breakout from compressed volatility in a 4h uptrend.

A new research hypothesis (operator proposal 2026-10-20, from an external
ChatGPT/Grok suggestion), not a seed-profile gate. Two frozen candidates on
the same exits, A without and B with the ADX filter:

- compression: Bollinger Band width (20, 2.0) on 1h made a new 20-bar low
  (``lte``) at least once within the last 6 closed candles (history
  ``recent_low``; not a nested rolling minimum, see docs/architecture.md);
- 4h trend: EMA200 warm, 4h close above EMA200, and EMA50 rising over three
  closed 4h candles (EMA50 now > lag 1 > lag 2, from ``ema_50`` history);
- breakout: 1h close above the highest high of the 20 closed candles before
  it (history rolling max with offset 1);
- volume: ``volume_ratio_20 >= 1.3`` on 1h (last candle volume over the mean
  of the 20 before it);
- B only: ADX(14) on 1h above 20 and higher than on the previous candle.

Stop: ``structure-20-atr-research-v1`` with reference ``prior_high_20``:
the breakout level minus 0.5 x ATR(14) on 1h, and the entry is skipped
unless the stop is 1.0 to 2.5 ATR below the entry. A stop at least 1.0 ATR
away needs the close at least 0.5 ATR above the breakout level, so the
specification's "close > prior high + 0.1 x ATR" always holds for an
accepted entry and is not a separate rule (the history engine has no ATR).

Exit: ``research-exit-policy-v2`` ATR trail, 3 x ATR(14) on 1h from the
highest price, active once the high is +1R above the entry. No fixed
target, no partial exit, no rule exit, 30-day research maximum hold.
Sizing as trend-following v3: 1 % risk per trade, cash and position caps
50 % (research only), so the results compare per unit of risk.

Every subcommand reuses the step 5b implementation in
run_breakout_trend_candidates.py (validate with PostgreSQL checkpoints,
persist, report) unchanged; ``diagnose`` adds per-rule pass rates on the
full multi-timeframe, history-aware replay state.

Spec v2 (``--spec v2``, the default since 2026-10-20) loosens three
thresholds after v1 gave 0 trades on BTC/USD windows 10-14, with the same
entry principles: the breakout is above the prior 10-bar high (was 20),
``volume_ratio_20 >= 1.0`` (was 1.3), and the structure stop references the
same prior 10-bar high (``prior_high_10``) with at most 3.5 ATR (was 2.5).
v1 is rebuilt with ``--spec v1`` and keeps its candidate ids.

Zero PAPER/LIVE authority: PAPER activation rejects the system_hypothesis
history adapters and the structure stop.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib.util
import json
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from app.services.knowledge_bank import canonical_fingerprint

_BREAKOUT_PATH = Path(__file__).with_name("run_breakout_trend_candidates.py")
_SPEC = importlib.util.spec_from_file_location(
    "run_breakout_trend_candidates", _BREAKOUT_PATH
)
step5b = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(step5b)

# Frozen per-version thresholds. v1 must keep producing byte-identical
# genomes (its candidate ids are recorded in docs/architecture.md; they are
# the ids validated on the VPS, without research_evaluation_interval_minutes).
SPEC_VERSIONS: dict[str, dict[str, Any]] = {
    "breakout-trend-v2-candidates-v1": {
        "breakout_lookback": 20,
        "volume_ratio_min": 1.3,
        "stop_reference": "prior_high_20",
        "max_distance_atr": 2.5,
    },
    "breakout-trend-v2-candidates-v2": {
        "breakout_lookback": 10,
        "volume_ratio_min": 1.0,
        "stop_reference": "prior_high_10",
        "max_distance_atr": 3.5,
    },
}
SPEC_VERSION = "breakout-trend-v2-candidates-v2"
STRATEGY_FAMILY = "breakout_trend"
RISK_LINEAGE = "macro-swing"
SIGNAL_INTERVAL = 60
TREND_INTERVAL = 240
HYPOTHESIS_ID = "breakout-trend-v2-2026-10-20"
COMPRESSION_FEATURE = "bbw_new_20_low_within_6_60"
BREAKOUT_FEATURE = "close_above_prior_20_high_60"  # v1


def breakout_feature(lookback: int) -> str:
    return f"close_above_prior_{lookback}_high_60"
EMA50_FEATURE = "ema50_rising_3_closed_240"
ADX_RISING_FEATURE = "adx_14_rising_60"
# History windows long enough for the EWM-based EMA50 and Wilder ADX on the
# history window to match the snapshot values (start weight below e^-7).
SIGNAL_HISTORY_BARS = 120
TREND_HISTORY_BARS = 200

ENTRY_RISK: dict[str, Any] = {
    "policy_version": "structure-20-atr-research-v1",
    "atr_timeframe_minutes": SIGNAL_INTERVAL,
    "reference": "prior_high_20",
    "buffer_atr_multiple": 0.5,
    "min_distance_atr": 1.0,
    "max_distance_atr": 2.5,
    "take_profit_rr": None,
}
EXIT_POLICY: dict[str, Any] = {
    "policy_version": "research-exit-policy-v2",
    "atr_trail": {
        "atr_multiple": 3.0,
        "atr_timeframe": SIGNAL_INTERVAL,
        "activation_r": 1.0,
    },
}
MAX_HOLD_MINUTES = 30 * 24 * 60
RISK_OVERRIDES = {
    "risk_per_trade_pct": 0.01,
    "entry_cash_pct": 0.5,
    "max_position_pct": 0.5,
}
VARIANTS = {"A": False, "B": True}  # label -> ADX filter


def _history_adapter(
    feature_key: str,
    *,
    expression: dict[str, Any],
    lookback_bars: int,
    primitives: list[str],
    rationale: str,
) -> dict[str, Any]:
    return {
        "feature_key": feature_key,
        "mode": "contextual_boundary",
        "value_type": "boolean",
        "primitive_features": primitives,
        "history_spec": {
            "lookback_bars": lookback_bars,
            "research_only": True,
            "parameter_provenance": {
                "source": "system_hypothesis",
                "hypothesis_id": HYPOTHESIS_ID,
                "rationale": rationale,
                "execution_authority": False,
            },
            "expression": expression,
        },
    }


def _ema50(bars: int | None = None) -> dict[str, Any]:
    if bars is None:
        return {"feature": "ema_50"}
    return {"lag": {"feature": "ema_50", "bars": bars}}


def feature_adapters(
    adx_filter: bool, breakout_lookback: int = 20
) -> dict[str, Any]:
    breakout = breakout_feature(breakout_lookback)
    adapters = {
        COMPRESSION_FEATURE: _history_adapter(
            COMPRESSION_FEATURE,
            expression={
                "recent_low": {
                    "feature": "bollinger_bandwidth_pct",
                    "reference_lookback": 20,
                    "within": 6,
                    "op": "lte",
                }
            },
            lookback_bars=SIGNAL_HISTORY_BARS,
            primitives=["bollinger_bandwidth_pct"],
            rationale=(
                "Breakouts from compressed volatility follow through more "
                "often: BBW(20,2) at a 20-bar low within 6 closed 1h candles"
            ),
        ),
        breakout: _history_adapter(
            breakout,
            expression={
                "op": "gt",
                "args": [
                    {"field": "close"},
                    {
                        "rolling": {
                            "op": "max",
                            "field": "high",
                            "lookback": breakout_lookback,
                            "offset": 1,
                        }
                    },
                ],
            },
            lookback_bars=SIGNAL_HISTORY_BARS,
            primitives=["candle_close", "candle_high"],
            rationale=(
                "Breakout: the closed 1h close is above the highest high of "
                f"the {breakout_lookback} closed candles before it"
            ),
        ),
        EMA50_FEATURE: _history_adapter(
            EMA50_FEATURE,
            expression={
                "op": "and",
                "args": [
                    {"op": "gt", "args": [_ema50(), _ema50(1)]},
                    {"op": "gt", "args": [_ema50(1), _ema50(2)]},
                ],
            },
            lookback_bars=TREND_HISTORY_BARS,
            primitives=["ema_50"],
            rationale=(
                "Higher-timeframe trend: 4h EMA50 rising over three closed "
                "4h candles (strictly, now > lag 1 > lag 2)"
            ),
        ),
    }
    if adx_filter:
        adapters[ADX_RISING_FEATURE] = _history_adapter(
            ADX_RISING_FEATURE,
            expression={
                "op": "gt",
                "args": [
                    {"feature": "adx_14"},
                    {"lag": {"feature": "adx_14", "bars": 1}},
                ],
            },
            lookback_bars=SIGNAL_HISTORY_BARS,
            primitives=["adx_14"],
            rationale=(
                "Optional trend-strength filter: 1h ADX(14) higher than on "
                "the previous closed candle"
            ),
        )
    return adapters


def _rule(
    interval: int, feature: str, operator: str, value: Any
) -> dict[str, Any]:
    return {
        "timeframe_minutes": interval,
        "feature": feature,
        "operator": operator,
        "value": value,
    }


def entry_rules(
    adx_filter: bool,
    breakout_lookback: int = 20,
    volume_ratio_min: float = 1.3,
) -> list[dict[str, Any]]:
    # The signal timeframe comes first: the step 5b trade diagnosis reads
    # the first rule's timeframe as the candidate's interval.
    rules = [
        _rule(SIGNAL_INTERVAL, breakout_feature(breakout_lookback), "eq", True),
        _rule(SIGNAL_INTERVAL, COMPRESSION_FEATURE, "eq", True),
        _rule(SIGNAL_INTERVAL, "volume_ratio_20", "gte", volume_ratio_min),
        _rule(TREND_INTERVAL, "ema_200_warmup_complete", "eq", True),
        _rule(TREND_INTERVAL, "ema_200_distance_pct", "gt", 0),
        _rule(TREND_INTERVAL, EMA50_FEATURE, "eq", True),
    ]
    if adx_filter:
        rules += [
            _rule(SIGNAL_INTERVAL, "adx_14", "gt", 20),
            _rule(SIGNAL_INTERVAL, ADX_RISING_FEATURE, "eq", True),
        ]
    return rules


def build_candidates(spec_version: str | None = None) -> list[dict[str, Any]]:
    spec_version = spec_version or SPEC_VERSION
    params = SPEC_VERSIONS[spec_version]
    lookback = int(params["breakout_lookback"])
    volume_min = params["volume_ratio_min"]
    max_distance = params["max_distance_atr"]
    entry_risk = {
        **ENTRY_RISK,
        "reference": params["stop_reference"],
        "max_distance_atr": max_distance,
    }
    seed = step5b._seed_genome(RISK_LINEAGE)
    risk = {key: seed[key] for key in step5b.SEED_RISK_KEYS if key in seed}
    risk.update(RISK_OVERRIDES)
    candidates = []
    for label, adx_filter in VARIANTS.items():
        lineage = "breakout-trend-v2-1h" + ("-adx" if adx_filter else "")
        genome = {
            "lineage": lineage,
            "strategy_type": "research_rule_spec_v1",
            "research_only": True,
            "trading_style": "swing",
            "research_history_candles": step5b.RESEARCH_HISTORY_CANDLES,
            # No research_evaluation_interval_minutes: it may only lower the
            # 15-minute runtime cadence, never raise it to 60 (a genome with
            # 60 is rejected as invalid_research_evaluation_interval before
            # any window). Decisions run every 15 minutes on the latest
            # closed 1h and 4h candles.
            "research_entry_risk": entry_risk,
            "research_exit_policy": deepcopy(EXIT_POLICY),
            "research_max_hold_minutes": MAX_HOLD_MINUTES,
            **risk,
            "rule_spec": {
                "version": "research_rule_spec_v1",
                "direction": "long",
                "trading_style": "swing",
                "entry_logic": "all",
                "exit_logic": "any",
                "entry_rules": entry_rules(adx_filter, lookback, volume_min),
                "exit_rules": [],
                "risk_rules": {},
                "required_features": [],
                "unresolved_rules": {"entry_rules": [], "exit_rules": []},
                "feature_specs": [],
                "feature_adapters": feature_adapters(adx_filter, lookback),
            },
        }
        provenance = {
            "origin": "system_hypothesis",
            "spec_version": spec_version,
            "strategy_family": STRATEGY_FAMILY,
            "hypothesis_id": HYPOTHESIS_ID,
            "hypothesis_source": (
                "operator proposal 2026-10-20 (external ChatGPT/Grok "
                "suggestion) after BREAKOUT_TREND_NO_EDGE: 1h instead of "
                "5m/15m, compression, 4h trend, structural stop, ATR trail"
            ),
            "gate": None,
            "variant": {"label": label, "adx_filter": adx_filter},
            "known_simplifications": {
                "breakout_offset": (
                    f"close > prior {lookback}-bar high + 0.1 x ATR is implied by the "
                    "structure stop's 1.0 ATR minimum (needs >= 0.5 ATR "
                    "above the level); not a separate rule"
                ),
                "compression": (
                    "BBW new 20-bar low within 6 closed candles via "
                    "recent_low, not rolling_min(bbw, 30)"
                ),
                "ema50_rising": (
                    "ema_50 now > lag 1 > lag 2 on 4h (actual EMA50, not "
                    "ema_50_distance_pct)"
                ),
                "stop_model": (
                    f"prior {lookback}-bar high - 0.5 x ATR(14) on 1h at entry, "
                    f"entry skipped outside 1.0-{max_distance} ATR"
                ),
                "target": "none",
                "trailing": (
                    "3 x ATR(14) on 1h from the highest price, active from "
                    "+1R (research-exit-policy-v2 atr_trail)"
                ),
                "partial_exit": "none",
                "max_hold": f"{MAX_HOLD_MINUTES} minutes (research cap)",
                "order_book_imbalance": "0 in replay (unused by the rules)",
                "direction": "long only (research_rule_spec_v1)",
                "sizing": (
                    "1 % risk per trade on the structure stop; cash and "
                    "position caps 50 % (research only), as trend-following v3"
                ),
            },
            "risk_source": f"seed genome {RISK_LINEAGE} (sizing only)",
            "risk_overrides": dict(RISK_OVERRIDES),
        }
        fingerprint = canonical_fingerprint(
            {"spec_version": spec_version, "genome": genome,
             "provenance": provenance}
        )
        candidates.append(
            {
                "label": label,
                "id": uuid5(
                    NAMESPACE_URL,
                    "tradingcenter:breakout-trend-v2-candidate:" + fingerprint,
                ),
                "fingerprint": fingerprint,
                "title": (
                    f"breakout-trend-v2 {label}: 1h breakout from BBW "
                    "compression in a 4h EMA200/EMA50 uptrend"
                    + (", ADX > 20 rising" if adx_filter else "")
                    + "; structure stop, 3 x ATR trail from +1R"
                    + (
                        ""
                        if spec_version == "breakout-trend-v2-candidates-v1"
                        else (
                            f" ({spec_version.rsplit('-', 1)[-1]}: "
                            f"{lookback}-bar breakout, volume >= {volume_min}, "
                            f"stop <= {max_distance} ATR)"
                        )
                    )
                ),
                "strategy_type": "research_rule_spec_v1",
                "lineage": lineage,
                "hypothesis": {
                    "statement": (
                        f"On 1h, a close above the prior {lookback}-bar high with "
                        "volume, shortly after a Bollinger-width low and "
                        "inside a 4h uptrend, follows through often enough "
                        "that a stop under the breakout level and an ATR "
                        "trail without a fixed target leave a positive "
                        "result after 0.30 % round-trip costs"
                    ),
                    "direction": "long",
                    "trading_style": "swing",
                    "uncertainties": [
                        "unproven external suggestion",
                        "structure stop needs >= 0.5 ATR breakout; may "
                        "leave few trades",
                        "BTC and ETH are strongly correlated",
                    ],
                },
                "evidence": {
                    "origin": "system_hypothesis",
                    "provenance": provenance,
                    "manual_design_fingerprint": fingerprint,
                    "design_version": spec_version,
                },
                "genome": genome,
            }
        )
    return candidates


async def cmd_diagnose(args, candidates) -> dict[str, Any]:
    """Trade diagnosis (step 5b) plus per-rule pass rates on full state.

    The step 5b rule pass rates evaluate each rule on its first timeframe's
    snapshot alone; this candidate needs 4h snapshots and feature history,
    so its rates come from the same replay state validation uses.
    """
    from app.domain.models import BacktestMode
    from app.services.backtest import (
        _replay_strategy_state_at_time,
        prepare_multitimeframe_backtest,
    )
    from app.services.research_validation import _load_candle_sets
    from app.services.walk_forward_runner import parse_utc_datetime

    settings = step5b.get_settings()
    research_repository, backtest_repository, _ = await step5b._repositories(
        settings
    )
    histories = await step5b._candidate_history(research_repository, candidates)
    trades = []
    for spec in candidates:
        candidate = await step5b._load_candidate(research_repository, spec)
        for symbol in sorted(histories):
            if args.symbol and symbol != args.symbol:
                continue
            item = {
                "label": spec["label"],
                "symbol": symbol,
                **await step5b._trade_diagnosis_for(
                    research_repository=research_repository,
                    backtest_repository=backtest_repository,
                    settings=settings,
                    candidate=candidate,
                    symbol=symbol,
                    interval=SIGNAL_INTERVAL,
                ),
            }
            trades.append(item)
            print(json.dumps(item, default=str), flush=True)
    rates = []
    for spec in candidates:
        genome = spec["genome"]
        rules = genome["rule_spec"]["entry_rules"]
        timeframes = sorted({rule["timeframe_minutes"] for rule in rules})
        for symbol, history in sorted(histories.items()):
            if args.symbol and symbol != args.symbol:
                continue
            if not history.get("history_end"):
                continue
            end = parse_utc_datetime(history["history_end"])
            start = end - timedelta(days=args.days)
            candle_sets = await _load_candle_sets(
                repository=backtest_repository,
                exchange=settings.market_data_provider.lower(),
                symbol=symbol,
                timeframes=set(timeframes),
                start=start,
                end=end,
                settings=settings,
                history_candles=step5b.RESEARCH_HISTORY_CANDLES,
            )
            prepared = prepare_multitimeframe_backtest(
                candle_sets=candle_sets,
                symbol=symbol,
                base_interval_minutes=SIGNAL_INTERVAL,
                evaluation_interval_minutes=SIGNAL_INTERVAL,
                history_candles=step5b.RESEARCH_HISTORY_CANDLES,
                min_candles=settings.quant_min_candles,
                evaluation_start=start,
                evaluation_end=end,
            )
            labels = [f"{r['timeframe_minutes']}m:{r['feature']}" for r in rules]
            counts = {label: 0 for label in labels}
            joint = 0
            total = 0
            for _, now, snapshots in prepared.evaluation_points:
                state = _replay_strategy_state_at_time(
                    prepared=prepared,
                    genome=genome,
                    context_timeframes=timeframes,
                    weighted_timeframes=timeframes,
                    as_of=now,
                    current_price=Decimal(
                        str(snapshots[SIGNAL_INTERVAL]["close_price"])
                    ),
                    mode=BacktestMode.FAITHFUL,
                )
                results = state["strategy_snapshot"].get("entry_rules") or []
                total += 1
                passed = [bool(item.get("passed")) for item in results]
                for label, ok in zip(labels, passed):
                    counts[label] += int(ok)
                joint += int(bool(passed) and all(passed))
            item = {
                "label": spec["label"],
                "symbol": symbol,
                "window_start": start.isoformat(),
                "window_end": end.isoformat(),
                "evaluation_points": total,
                "rule_pass_rate": {
                    label: (count / total if total else None)
                    for label, count in counts.items()
                },
                "all_rules_pass_count": joint,
            }
            rates.append(item)
            print(json.dumps(item, default=str), flush=True)
    return {"trade_diagnosis": trades, "rule_pass_rates": rates}


COMMANDS = {
    **{
        name: step5b.COMMANDS[name]
        for name in ("plan", "create", "validate", "persist", "report")
    },
    "diagnose": cmd_diagnose,
}


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "breakout-trend-v2 through the step 5b chain. Research-only; "
            "zero PAPER/LIVE authority."
        )
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--only", help="Candidate labels: A, B or A,B.")
    parser.add_argument("--candidate", help="diagnose: one candidate label.")
    parser.add_argument("--symbol", help="diagnose: one symbol, e.g. BTC/USD.")
    parser.add_argument("--previous-candidate-id")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument(
        "--output-dir", default="/var/lib/tradingcenter/breakout-trend-v2"
    )
    parser.add_argument("--output", help="Write the command result as JSON.")
    parser.add_argument(
        "--diagnosis-file",
        help="persist: store this `diagnose --output` file in the summaries.",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=60,
        help="diagnose: trailing days for per-rule pass rates.",
    )
    parser.add_argument(
        "--spec",
        choices=sorted(name.rsplit("-", 1)[-1] for name in SPEC_VERSIONS),
        default=SPEC_VERSION.rsplit("-", 1)[-1],
        help="Frozen candidate spec version (default: latest).",
    )
    args = parser.parse_args()
    spec_version = f"breakout-trend-v2-candidates-{args.spec}"

    step5b.SPEC_VERSION = spec_version
    step5b.RUN_SUMMARY_KEY = "breakout_trend_v2_run_v1"
    candidates = step5b._selected(
        build_candidates(spec_version), args.candidate or args.only
    )
    payload = asyncio.run(COMMANDS[args.command](args, candidates))
    text = json.dumps(payload, indent=2, sort_keys=True, default=str)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
        print(f"output={args.output}")
    if args.command in {"plan", "report"}:
        print(text)


if __name__ == "__main__":
    main()
