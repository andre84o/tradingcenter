"""Hand-written SHORT futures strategies (B2), owner's specification 2026-10-25.

docs/multi-venue-inventory.md, "Handskrivna SHORT-strategier (B2)". The owner
wrote two SHORT strategies for OKX FUTURES: "Bearish Trend Short v1" (4h)
and "Overbought Fade Short" (1h). This module freezes the parts the futures
research path can run today as ``research_rule_spec_v1`` genomes, labelled
``v1-approx``; every rule of the owner's text that cannot run yet is listed
in ``approximations`` with what replaced it, so a result is never read as a
test of the full specification:

* the structural stop above the swing-high (long-only today) becomes an
  ATR stop of the same order (2x ATR, 1.5x ATR);
* the partial scale-out, breakeven and ATR trail (no futures exit policy
  yet) become one take-profit for the whole position at the scale-out R;
* "close above EMA20 two bars in a row" becomes one bar;
* risk-percent sizing becomes the engine's fixed share of cash;
* the 1d regime filter needs 1d OKX history (imported separately) and 200
  daily candles for EMA200.

Since the futures engine v2 (``futures_risk``, ``futures-backtest-v2``) the
``variant="full"`` genomes run the owner's rules as written: the swing stop
with its ATR band, the partial scale-out, the locked stop, the ATR trail,
"two bars in a row" and risk-percent sizing; what is left are the choices
in ``FULL_INTERPRETATIONS`` (a range or an ambiguous sign in the text).
Fade also runs on 15m in the full variant.

Comparisons of two values (EMA20 < EMA50, -DI > +DI, the support distance
in ATR) are boolean ``derived_expression`` feature adapters, the same
mechanism Strategy Lab compiles ``compare_to`` rules into. A missing input
makes the adapter unknown and the entry fails closed.

Nothing here touches PAPER, Risk Guard, permissions or LIVE; the candidates
are research-only and P8a refuses a futures Champion.
"""
from __future__ import annotations

from copy import deepcopy
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from app.services.futures_research_validation import (
    FuturesValidationRefused,
    futures_strategy_plan,
)
from app.services.knowledge_bank import canonical_fingerprint

STRATEGY_VERSION = "futures-short-strategies-v1-approx"
RESEARCH_HISTORY_CANDLES = 260  # covers EMA200 on the signal timeframe


def _field(name: str) -> dict[str, str]:
    return {"field": name}


def _compare(key: str, op: str, left: Any, right: Any, primitives: list[str]) -> dict[str, Any]:
    return {
        "feature_key": key,
        "mode": "derived_expression",
        "value_type": "boolean",
        "expression": {"op": op, "args": [left, right]},
        "primitive_features": primitives,
    }


SUPPORT_DISTANCE_ATR = "short_support_distance_atr"


def _support_distance_atr() -> dict[str, Any]:
    # (close - nearest support) / ATR(14), a number the entry rule compares
    # with the owner's minimum. The minimum stays in the rule: an adapter
    # with a numeric constant is not auto-implementable and would make the
    # rule unknown on every candle (no entry ever; the 2026-10-25 runs).
    # No support level or no ATR -> unknown, never an entry.
    return {
        "feature_key": SUPPORT_DISTANCE_ATR,
        "mode": "derived_expression",
        "value_type": "number",
        "expression": {"op": "div", "args": [
            {"op": "sub", "args": [_field("close_price"), _field("nearest_support")]},
            _field("atr_14"),
        ]},
        "primitive_features": ["close_price", "nearest_support", "atr_14"],
    }


def _rule(tf: int, feature: str, operator: str, value: Any) -> dict[str, Any]:
    return {"timeframe_minutes": tf, "feature": feature, "operator": operator, "value": value}


def _genome(
    *,
    lineage: str,
    timeframe: int,
    entry: list[dict[str, Any]],
    exits: list[dict[str, Any]],
    adapters: dict[str, Any],
    atr_multiple: str,
    take_profit_rr: str,
    max_hold_bars: int,
) -> dict[str, Any]:
    return {
        "lineage": lineage,
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "research_history_candles": RESEARCH_HISTORY_CANDLES,
        "research_max_hold_minutes": max_hold_bars * timeframe,
        "cooldown_minutes": timeframe,
        "research_entry_risk": {
            "policy_version": "atr-entry-risk-v1",
            "atr_timeframe_minutes": timeframe,
            "atr_multiple": atr_multiple,
            "take_profit_rr": take_profit_rr,
        },
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "short",
            "trading_style": "swing",
            "entry_logic": "all",
            "exit_logic": "any",
            "entry_rules": entry,
            "exit_rules": exits,
            "risk_rules": {},
            "required_features": [],
            "unresolved_rules": {"entry_rules": [], "exit_rules": []},
            "feature_adapters": adapters,
        },
    }


def _full_risk(**values: Any) -> dict[str, Any]:
    return {"policy_version": "futures-risk-v1", **values}


# Choices where the owner's text gives a range or an ambiguous sign; stored
# with every v2-full candidate.
FULL_INTERPRETATIONS = [
    "swing lookback: 20 bars (owner: 12-20 or 10-20)",
    "breakeven+: the stop moves to entry + 0.2R / 0.1R of profit after the scale-out "
    "(owner wrote -0.2R and +0.1R, both called breakeven+)",
    "trail: distance fixed at entry with that bar's ATR(14), from the best mark since entry",
    "risk per trade: 0.9 % / 0.7 % (owner: 0.8-1.0 % / 0.6-0.8 %), capped by the margin budget",
    "leverage: chosen per validation run (1-3x), not in the strategy",
]


RSI_BAND_ORIGINAL = (30, 60)
# Owner's bands for v3 + 1d regime (2026-10-26).
RSI_BAND_NORMAL = (30, 70)
RSI_BAND_AGGRESSIVE = (20, 80)


def bearish_trend_short(
    *, regime_1d: bool = True, variant: str = "approx", stop_cap: bool = False,
    rsi: tuple[int, int] = RSI_BAND_ORIGINAL,
) -> dict[str, Any]:
    """Bearish Trend Short v1 on 4h (owner's strategy 1).

    ``stop_cap`` (full variant only, the owner's choice of 2026-10-25 after
    the first Research Hub test, where ~95 % of the entries were refused
    because the 20-bar swing high lay more than 2.3 ATR away): "cap 2.3"
    read as a ceiling, so a farther swing stop is placed at 2.3 ATR and only
    a stop closer than 1.1 ATR refuses the entry. A new frozen version; the
    uncapped v2-full stays as it was.

    ``regime_1d`` with the full variant and the cap is v3 + 1d regime (the
    owner's choice of 2026-10-26): v3 unchanged plus the original text's
    "1d close < 1d EMA200", read from Kraken's own 1d history in the
    Research Hub. Its own key, so v3 (``regime_1d=False``) keeps its key,
    fingerprint and candidate; so does v2-full with the regime.

    ``rsi`` (that version only): the owner's RSI(14) band, normal 30-70 or
    aggressive 20-80, instead of the original 30-60, which every earlier
    version keeps."""
    if stop_cap and variant != "full":
        raise ValueError("stop_cap applies to the full variant only")
    if tuple(rsi) != RSI_BAND_ORIGINAL and not (variant == "full" and stop_cap and regime_1d):
        raise ValueError("a changed RSI band applies to v3 + 1d regime only")
    tf = 240
    adapters = {
        "short_ema20_below_ema50": _compare(
            "short_ema20_below_ema50", "lt", _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
        "short_close_below_ema20": _compare(
            "short_close_below_ema20", "lt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
        "short_minus_di_above_plus_di": _compare(
            "short_minus_di_above_plus_di", "gt", _field("minus_di_14"),
            _field("plus_di_14"), ["minus_di_14", "plus_di_14"]),
        SUPPORT_DISTANCE_ATR: _support_distance_atr(),
        "short_close_above_ema20": _compare(
            "short_close_above_ema20", "gt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
    }
    entry = [
        _rule(tf, "short_ema20_below_ema50", "eq", True),
        _rule(tf, "short_close_below_ema20", "eq", True),
        _rule(tf, "adx_14", "gt", 18),
        _rule(tf, "short_minus_di_above_plus_di", "eq", True),
        _rule(tf, "rsi_14", "between", list(rsi)),
        _rule(tf, SUPPORT_DISTANCE_ATR, "gte", 1.5),
    ]
    approximations = [
        "stop: 2.0x ATR(14) instead of swing-high (12-20 bars) + 0.35x ATR with 1.1-2.3x ATR bounds",
        "exit: whole position at 1.4R instead of 45 % scale-out, breakeven -0.2R and 2.0x ATR trail",
        "exit: close above EMA20 on one bar instead of two bars in a row",
        "sizing: engine's fixed share of cash instead of 0.8-1.0 % risk per trade",
    ]
    if regime_1d:
        adapters["short_regime_1d_close_below_ema200"] = _compare(
            "short_regime_1d_close_below_ema200", "lt", _field("close_price"),
            _field("ema_200"), ["close_price", "ema_200"])
        entry += [
            _rule(1440, "short_regime_1d_close_below_ema200", "eq", True),
            _rule(1440, "ema_200_warmup_complete", "eq", True),
        ]
    else:
        approximations.append("regime: 1d close < 1d EMA200 left out")
    exits = [_rule(tf, "short_close_above_ema20", "eq", True)]
    genome = _genome(
        lineage="futures-short-bearish-trend", timeframe=tf, entry=entry,
        exits=exits, adapters=adapters, atr_multiple="2.0",
        take_profit_rr="1.4", max_hold_bars=30,
    )
    if variant == "full":
        genome.pop("research_entry_risk")
        genome["futures_risk"] = _full_risk(
            stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
                  "min_atr": "1.1", "max_atr": "2.3",
                  **({"over_max": "cap"} if stop_cap else {})},
            partial_exit={"at_r": "1.4", "fraction": "0.45"},
            lock_r="0.2",
            trail={"atr_multiple": "2.0", "activation_r": "1.4"},
            risk_per_trade_pct="0.9",
            exit_confirm_bars=2,
            exit_signal_action="close",
        )
        cap_note = (
            ["stop: a swing stop farther than 2.3 ATR is placed at 2.3 ATR (owner: \"cap 2.3\"); "
             "only a stop closer than 1.1 ATR refuses the entry"] if stop_cap else []
        )
        key = "bearish-trend-short-v3-full-cap" if stop_cap else "bearish-trend-short-v2-full"
        title = (
            "Bearish Trend Short v1 (4h, v3 stop cap)" if stop_cap
            else "Bearish Trend Short v1 (4h, v2-full)"
        )
        regime_note = [] if regime_1d else ["regime: 1d close < 1d EMA200 left out"]
        if regime_1d and stop_cap:
            # New in 2026-10-26; v2-full with the regime (the B2 scripts'
            # default) keeps its key, so a stored draft keeps its id.
            low, high = rsi
            key += f"-regime-1d-rsi{low}-{high}"
            title = title[:-1] + f" + 1d regime, RSI {low}-{high})"
            regime_note = [
                "regime (owner's choice 2026-10-26): the last closed 1d candle's close < "
                "1d EMA200, only once EMA200 has 200 closed daily candles",
                f"RSI(14) {low}-{high} (owner's choice 2026-10-26: 30-70 normal, 20-80 "
                "aggressive) instead of v3's 30-60; otherwise the strategy is v3 unchanged",
            ]
        return {
            "key": key,
            "title": title,
            "genome": genome,
            "approximations": FULL_INTERPRETATIONS + cap_note + regime_note,
        }
    return {
        "key": "bearish-trend-short-v1-approx",
        "title": "Bearish Trend Short v1 (4h, v1-approx)",
        "genome": genome,
        "approximations": approximations,
    }


def bearish_trend_short_loosened(*, structure: bool = True) -> dict[str, Any]:
    """Bearish Trend Short v1.1 (4h): the owner's loosened entry of
    2026-10-25, after v3 still traded about once on BTC/USD blocks 1-4 (goal:
    8-15 trades). Only the entry filters change; stop (20-bar swing high +
    0.35 ATR, capped at 2.3 ATR, refused under 1.1 ATR), exits (45 % at
    +1.4R, 0.2R locked, 2.0x entry-ATR trail from the lowest low once +1.4R,
    close above EMA20 two bars in a row, 30 bars), 0.9 % risk and no 1d
    regime are v3's.

    - ADX(14) > 15 instead of > 18; the -DI > +DI requirement is removed.
    - RSI(14) 25-65 instead of 30-60.
    - Support distance >= 1.2 ATR instead of >= 1.5 ATR (no level -> no
      entry); ``structure=False`` drops it, the owner's next step if v1.1
      still trades too little.

    A new frozen version each; v3 stays as it was."""
    base = bearish_trend_short(variant="full", regime_1d=False, stop_cap=True)
    genome = deepcopy(base["genome"])
    spec = genome["rule_spec"]
    spec["feature_adapters"].pop("short_minus_di_above_plus_di")
    if not structure:
        spec["feature_adapters"].pop(SUPPORT_DISTANCE_ATR)
    loosened = {
        "adx_14": ("gt", 15),
        "rsi_14": ("between", [25, 65]),
        SUPPORT_DISTANCE_ATR: ("gte", 1.2),
    }
    entry = []
    for rule in spec["entry_rules"]:
        feature = rule["feature"]
        if feature == "short_minus_di_above_plus_di":
            continue
        if feature == SUPPORT_DISTANCE_ATR and not structure:
            continue
        if feature in loosened:
            rule = {**rule, "operator": loosened[feature][0], "value": loosened[feature][1]}
        entry.append(rule)
    spec["entry_rules"] = entry
    changes = [
        "v1.1 entry (owner 2026-10-25): ADX(14) > 15 (v3: > 18), -DI > +DI removed, "
        "RSI(14) 25-65 (v3: 30-60), "
        + ("support distance >= 1.2 ATR (v3: >= 1.5)" if structure
           else "support-distance requirement removed (v3: >= 1.5 ATR)"),
    ]
    return {
        "key": "bearish-trend-short-v1.1" + ("" if structure else "-no-structure"),
        "title": (
            "Bearish Trend Short v1.1 (4h, loosened filters)" if structure
            else "Bearish Trend Short v1.1 (4h, loosened filters, no structure filter)"
        ),
        "genome": genome,
        "approximations": list(base["approximations"]) + changes,
    }


PULLBACK_RSI_NORMAL = 70
PULLBACK_RSI_AGGRESSIVE = 80
# v2 entry (owner's diagnosis 2026-10-26). v8/v9 stay on ADX > 18 with no
# volume filter. 1.2 is the same relative-volume floor Overbought Fade uses:
# volume_ratio_20 is the last closed candle over the mean of the 20 previous.
PULLBACK_V2_ADX_MIN = 25
PULLBACK_V2_VOLUME_MIN = 1.2
SHORT_BEARISH_CANDLE = "short_bearish_candle"


def bearish_pullback_short(*, rsi_min: int = PULLBACK_RSI_NORMAL) -> dict[str, Any]:
    """Bearish Pullback Short (4h), the owner's choice of 2026-10-26: RSI as
    an overbought signal, not a band. In a downtrend (1d close < 1d EMA200,
    4h EMA20 < EMA50) it shorts a bounce once RSI(14) is overbought:
    >= 70 normal, >= 80 aggressive. v3's "close < EMA20" and "-DI > +DI" are
    left out, since RSI 70+ practically never coincides with them; ADX(14) >
    18 and the support distance >= 1.5 ATR are v3's. The exit is the trend
    turning: EMA20 > EMA50 on two closed candles in a row (the owner's
    choice; "two closes above EMA50" was dropped because a bounce strong
    enough for RSI 70 is already above EMA50, so it fired on the entry
    candle and nothing ever opened). A swing stop closer than 1.1 ATR is
    placed at 1.1 ATR instead of refusing the entry. Partial exit, lock,
    trail, risk and max hold are v3's."""
    if rsi_min not in (PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE):
        raise ValueError("rsi_min is the owner's 70 (normal) or 80 (aggressive)")
    tf = 240
    adapters = {
        "short_ema20_below_ema50": _compare(
            "short_ema20_below_ema50", "lt", _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
        SUPPORT_DISTANCE_ATR: _support_distance_atr(),
        "short_regime_1d_close_below_ema200": _compare(
            "short_regime_1d_close_below_ema200", "lt", _field("close_price"),
            _field("ema_200"), ["close_price", "ema_200"]),
        "short_ema20_above_ema50": _compare(
            "short_ema20_above_ema50", "gt", _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
    }
    entry = [
        _rule(tf, "short_ema20_below_ema50", "eq", True),
        _rule(tf, "adx_14", "gt", 18),
        _rule(tf, "rsi_14", "gte", rsi_min),
        _rule(tf, SUPPORT_DISTANCE_ATR, "gte", 1.5),
        _rule(1440, "short_regime_1d_close_below_ema200", "eq", True),
        _rule(1440, "ema_200_warmup_complete", "eq", True),
    ]
    exits = [_rule(tf, "short_ema20_above_ema50", "eq", True)]
    genome = _genome(
        lineage="futures-short-bearish-trend", timeframe=tf, entry=entry, exits=exits,
        adapters=adapters, atr_multiple="2.0", take_profit_rr="1.4", max_hold_bars=30,
    )
    genome.pop("research_entry_risk")
    genome["futures_risk"] = _full_risk(
        stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
              "min_atr": "1.1", "max_atr": "2.3", "over_max": "cap", "under_min": "floor"},
        partial_exit={"at_r": "1.4", "fraction": "0.45"},
        lock_r="0.2",
        trail={"atr_multiple": "2.0", "activation_r": "1.4"},
        risk_per_trade_pct="0.9",
        exit_confirm_bars=2,
        exit_signal_action="close",
    )
    label = "normal" if rsi_min == PULLBACK_RSI_NORMAL else "aggressive"
    return {
        "key": f"bearish-pullback-short-v1-rsi{rsi_min}",
        "title": f"Bearish Pullback Short v1 (4h, RSI >= {rsi_min} {label}, 1d regime)",
        "source": "owner_specification_2026-10-26",
        "genome": genome,
        "approximations": FULL_INTERPRETATIONS + [
            f"entry (owner 2026-10-26): RSI(14) >= {rsi_min} as the overbought SHORT signal "
            "(70 normal, 80 aggressive), in a downtrend: 4h EMA20 < EMA50 and the last "
            "closed 1d close < 1d EMA200 (EMA200 warmed up); ADX(14) > 18 and support "
            ">= 1.5 ATR below as in v3; v3's close < EMA20 and -DI > +DI left out",
            "exit (owner 2026-10-26): EMA20 > EMA50 on two closed 4h candles in a row, the "
            "downtrend turning (v3: two closes above EMA20; two closes above EMA50 was "
            "dropped: it held on the RSI-70 entry candle, so nothing opened)",
            "stop: 20-bar swing high + 0.35 ATR, placed at 2.3 ATR when farther and at "
            "1.1 ATR when closer (never refused)",
        ],
    }


def bearish_pullback_short_v2(
    *, rsi_min: int = PULLBACK_RSI_NORMAL, bearish_candle: bool = True,
) -> dict[str, Any]:
    """Bearish Pullback Short v2 (4h): the owner's diagnosis of 2026-10-26.

    v8/v9 (``bearish_pullback_short``) stay frozen. This version keeps their
    downtrend (4h EMA20 < EMA50, 1d close < 1d EMA200), support distance
    >= 1.5 ATR, exit (EMA20 > EMA50 on two closed candles), swing stop with
    the 1.1 ATR floor, 45 % partial at 1.4R, 0.2R lock, 2.0 ATR trail, 0.9 %
    risk and 30-bar hold, and changes only the entry filters the diagnosis
    named:

    * ADX(14) > 25 (v8/v9: > 18; > 18 is too weak in crypto);
    * ``volume_ratio_20`` >= 1.2, the same primitive Overbought Fade and the
      multi-factor profiles use (last closed candle / mean of the previous
      20; no new volume feature);
    * ``bearish_candle``: the closed 4h candle is bearish (close < open), a
      ``derived_expression`` adapter in the same style as
      ``short_ema20_below_ema50``. It times the short after RSI is already
      overbought, so a bounce that stays strong (close >= open) does not
      enter. Close < EMA20 is not required: v8/v9 left it out because RSI
      >= 70 almost never coincides with it, and requiring it would veto the
      pullback instead of confirming the rejection.

    ``bearish_candle=False`` is the sibling that isolates ADX and volume.
    A new frozen key each; v8/v9 keep theirs."""
    if rsi_min not in (PULLBACK_RSI_NORMAL, PULLBACK_RSI_AGGRESSIVE):
        raise ValueError("rsi_min is the owner's 70 (normal) or 80 (aggressive)")
    base = bearish_pullback_short(rsi_min=rsi_min)
    genome = deepcopy(base["genome"])
    spec = genome["rule_spec"]
    if bearish_candle:
        spec["feature_adapters"][SHORT_BEARISH_CANDLE] = _compare(
            SHORT_BEARISH_CANDLE, "lt", _field("candle_close"), _field("candle_open"),
            ["candle_close", "candle_open"],
        )
    entry: list[dict[str, Any]] = []
    for rule in spec["entry_rules"]:
        if rule["feature"] == "adx_14":
            rule = {**rule, "value": PULLBACK_V2_ADX_MIN}
        entry.append(rule)
        if rule["feature"] == "rsi_14":
            entry.append(_rule(240, "volume_ratio_20", "gte", PULLBACK_V2_VOLUME_MIN))
            if bearish_candle:
                entry.append(_rule(240, SHORT_BEARISH_CANDLE, "eq", True))
    spec["entry_rules"] = entry
    confirmation = (
        "closed 4h candle is bearish (candle_close < candle_open) as the rejection "
        "confirmation after RSI is already overbought"
        if bearish_candle else
        "no bearish-candle confirmation, so this sibling isolates ADX and volume"
    )
    label = "normal" if rsi_min == PULLBACK_RSI_NORMAL else "aggressive"
    bearish_title = ", bearish candle" if bearish_candle else ""
    return {
        "key": (
            f"bearish-pullback-short-v2-rsi{rsi_min}-adx25-vol"
            + ("-bearish" if bearish_candle else "")
        ),
        "title": (
            f"Bearish Pullback Short v2 (4h, RSI >= {rsi_min} {label}, "
            f"ADX > {PULLBACK_V2_ADX_MIN}, volume >= {PULLBACK_V2_VOLUME_MIN}"
            f"{bearish_title}, 1d regime)"
        ),
        "source": "owner_diagnosis_2026-10-26",
        "genome": genome,
        "approximations": list(base["approximations"]) + [
            "v2 entry (owner diagnosis 2026-10-26): ADX(14) > 25 (v8/v9: > 18) and "
            f"volume_ratio_20 >= {PULLBACK_V2_VOLUME_MIN} (last closed candle / mean of the "
            f"previous 20); {confirmation}; close < EMA20 still not required (RSI >= 70 "
            "almost never coincides with it); stop, 45 % at 1.4R, lock, trail, 1d regime, "
            "0.9 % risk and 30 bars are v8/v9's",
        ],
    }


BEAR_RALLY_INTERPRETATIONS = [
    "source: the VPS session's offline study of 2026-10-26 (about 2,200 configurations, "
    "11 idea families, Research Hub costs), built on the owner's \"ja\" to option B "
    "(BTC/USD and ETH/USD); 2025-26 was seen while the idea family was chosen and "
    "EMA75 was chosen on 2020-23, so neither is a blind test",
    "regime on the last closed daily candle: close < EMA75 and EMA75 < EMA75 of 20 "
    "candles earlier, on the coin AND on BTC/USD (the market filter; coin-only lost in "
    "the study), from research_feature_provider bear-rally-features-v1",
    "entry: the daily high >= EMA50 and the close < EMA50 (a rejected bear-market "
    "rally); filled at the signal candle's close (the study: next open; the VPS session "
    "measured the difference as negligible: dev +38.3 % vs +40.4 %)",
    "exit: the first daily close > EMA20 after the entry candle (provider feature "
    "bear_rally_exit_above_ema20; a new entry signal while short keeps the position "
    "instead of closing and reopening at about the same price)",
    "stop: 3 x ATR(14) above the entry (Wilder ATR of the signal candle); no take-profit, "
    "no trail; max hold 90 days, the longest allowed (no time stop in the study, "
    "longest trade 66 days)",
    "sizing: the engine's whole window capital at 1x per symbol (the study: 50 % of "
    "equity per coin across two coins); re-entry on any later signal, one position",
]


def bear_rally_short() -> dict[str, Any]:
    """Bear Rally Short (1d), the owner's choice of 2026-10-26 (option B):
    in a daily downtrend of the coin and of BTC/USD, short a rally that
    touched EMA50 and closed back below it; out on the first close above
    EMA20, 3 ATR stop. The regime and the rejection come from the versioned
    feature provider (``research_feature_providers``), which reads BTC/USD's
    closed daily candles next to the coin's own."""
    tf = 1440
    entry = [
        _rule(tf, "bear_rally_coin_regime", "eq", True),
        _rule(tf, "bear_rally_market_regime", "eq", True),
        _rule(tf, "bear_rally_rejected_at_ema50", "eq", True),
    ]
    exits = [_rule(tf, "bear_rally_exit_above_ema20", "eq", True)]
    genome = _genome(
        lineage="futures-short-bear-rally-1d", timeframe=tf, entry=entry, exits=exits,
        adapters={}, atr_multiple="3.0", take_profit_rr=None, max_hold_bars=90,
    )
    genome.pop("research_entry_risk")
    genome["research_feature_provider"] = {
        "version": "bear-rally-features-v1", "timeframe_minutes": tf,
        "ema_length": 75, "slope_bars": 20, "market_symbol": "BTC/USD",
    }
    genome["futures_risk"] = _full_risk(
        stop={"type": "atr", "atr_multiple": "3.0"},
        exit_confirm_bars=1,
        exit_signal_action="close",
    )
    return {
        "key": "bear-rally-short-1d-v1",
        "title": "Bear Rally Short (1d): rejected EMA50 rally in a coin + BTC downtrend",
        "source": "vps_offline_study_2026-10-26",
        "genome": genome,
        "approximations": list(BEAR_RALLY_INTERPRETATIONS),
    }


def overbought_fade_short(
    *, regime_4h: bool = True, variant: str = "approx", timeframe: int = 60,
    stop_cap: bool = False,
) -> dict[str, Any]:
    """Overbought Fade Short on 1h, or 15m in the full variant (owner's
    strategy 2).

    ``stop_cap`` (full variant only, the owner's choice of 2026-10-25, the
    same principle as Bearish Trend v3): a 20-bar swing stop farther than
    1.8 ATR is placed at 1.8 ATR; only a stop closer than 0.8 ATR refuses the
    entry. A new frozen version; v2-full stays as it was."""
    if stop_cap and variant != "full":
        raise ValueError("stop_cap applies to the full variant only")
    if timeframe not in (15, 60) or (timeframe == 15 and variant != "full"):
        raise ValueError("Overbought Fade Short runs on 1h, or 15m in the full variant")
    tf = timeframe
    adapters = {
        "short_close_above_bb_upper": _compare(
            "short_close_above_bb_upper", "gt", _field("close_price"),
            _field("bollinger_upper_20"), ["close_price", "bollinger_upper_20"]),
        SUPPORT_DISTANCE_ATR: _support_distance_atr(),
        "short_close_below_bb_middle": _compare(
            "short_close_below_bb_middle", "lt", _field("close_price"),
            _field("bollinger_middle_20"), ["close_price", "bollinger_middle_20"]),
    }
    entry = [
        _rule(tf, "rsi_14", "gt", 68),
        _rule(tf, "short_close_above_bb_upper", "eq", True),
        _rule(tf, "adx_14", "lt", 25),
        _rule(tf, "volume_ratio_20", "gte", 1.2),
        _rule(tf, SUPPORT_DISTANCE_ATR, "gte", 1.2),
    ]
    approximations = [
        "timeframe: 1h (15m needs 15m OKX history)",
        "stop: 1.5x ATR(14) instead of swing-high (10-20 bars) + 0.3x ATR with 0.8-1.8x ATR bounds",
        "exit: whole position at 1.0R or close below the Bollinger middle instead of 60 % "
        "scale-out, breakeven +0.1R and 1.5x ATR trail",
        "sizing: engine's fixed share of cash instead of 0.6-0.8 % risk per trade",
    ]
    if regime_4h:
        adapters["short_regime_4h_close_below_ema50"] = _compare(
            "short_regime_4h_close_below_ema50", "lt", _field("close_price"),
            _field("ema_50"), ["close_price", "ema_50"])
        entry.append(_rule(240, "short_regime_4h_close_below_ema50", "eq", True))
    else:
        approximations.append("regime: 4h close < 4h EMA50 left out")
    exits = [_rule(tf, "short_close_below_bb_middle", "eq", True)]
    hold_bars = 24 if tf == 15 else 12
    genome = _genome(
        lineage="futures-short-overbought-fade", timeframe=tf, entry=entry,
        exits=exits, adapters=adapters, atr_multiple="1.5",
        take_profit_rr="1.0", max_hold_bars=hold_bars,
    )
    if variant == "full":
        genome.pop("research_entry_risk")
        # 60 % at 1.0R or when close falls below the Bollinger middle
        # (the exit rule takes only that partial), then the trail.
        genome["futures_risk"] = _full_risk(
            stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.3",
                  "min_atr": "0.8", "max_atr": "1.8",
                  **({"over_max": "cap"} if stop_cap else {})},
            partial_exit={"at_r": "1.0", "fraction": "0.6"},
            lock_r="0.1",
            trail={"atr_multiple": "1.5", "activation_r": "1.0"},
            risk_per_trade_pct="0.7",
            exit_confirm_bars=1,
            exit_signal_action="partial",
        )
        label = "15m" if tf == 15 else "1h"
        cap_note = (
            ["stop: a swing stop farther than 1.8 ATR is placed at 1.8 ATR (owner's choice "
             "2026-10-25); only a stop closer than 0.8 ATR refuses the entry"] if stop_cap else []
        )
        return {
            "key": (f"overbought-fade-short-{label}-v3-full-cap" if stop_cap
                    else f"overbought-fade-short-{label}-v2-full"),
            "title": (f"Overbought Fade Short ({label}, v3 stop cap)" if stop_cap
                      else f"Overbought Fade Short ({label}, v2-full)"),
            "genome": genome,
            "approximations": FULL_INTERPRETATIONS + cap_note + (
                [] if regime_4h else ["regime: 4h close < 4h EMA50 left out"]
            ),
        }
    return {
        "key": "overbought-fade-short-v1-approx",
        "title": "Overbought Fade Short (1h, v1-approx)",
        "genome": genome,
        "approximations": approximations,
    }


def _resistance_distance_atr() -> dict[str, Any]:
    # (nearest resistance - close) / ATR(14): the LONG mirror of the support
    # distance; no level or no ATR -> unknown, never an entry.
    return {
        "feature_key": RESISTANCE_DISTANCE_ATR,
        "mode": "derived_expression",
        "value_type": "number",
        "expression": {"op": "div", "args": [
            {"op": "sub", "args": [_field("nearest_resistance"), _field("close_price")]},
            _field("atr_14"),
        ]},
        "primitive_features": ["nearest_resistance", "close_price", "atr_14"],
    }


RESISTANCE_DISTANCE_ATR = "long_resistance_distance_atr"


def bullish_trend_long() -> dict[str, Any]:
    """Bullish Trend Long (4h): the owner's choice of 2026-10-25 (option A)
    for the LONG side of the two-sided trend strategy, Bearish Trend Short v3
    mirrored. Every rule, stop and exit is the SHORT side's with the sign
    flipped; RSI 30-60 mirrors around 50 to 40-70; no 1d regime (the SHORT
    side runs without it too)."""
    tf = 240
    adapters = {
        "long_ema20_above_ema50": _compare(
            "long_ema20_above_ema50", "gt", _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
        "long_close_above_ema20": _compare(
            "long_close_above_ema20", "gt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
        "long_plus_di_above_minus_di": _compare(
            "long_plus_di_above_minus_di", "gt", _field("plus_di_14"),
            _field("minus_di_14"), ["plus_di_14", "minus_di_14"]),
        RESISTANCE_DISTANCE_ATR: _resistance_distance_atr(),
        "long_close_below_ema20": _compare(
            "long_close_below_ema20", "lt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
    }
    entry = [
        _rule(tf, "long_ema20_above_ema50", "eq", True),
        _rule(tf, "long_close_above_ema20", "eq", True),
        _rule(tf, "adx_14", "gt", 18),
        _rule(tf, "long_plus_di_above_minus_di", "eq", True),
        _rule(tf, "rsi_14", "between", [40, 70]),
        _rule(tf, RESISTANCE_DISTANCE_ATR, "gte", 1.5),
    ]
    exits = [_rule(tf, "long_close_below_ema20", "eq", True)]
    genome = _genome(
        lineage="futures-long-bullish-trend", timeframe=tf, entry=entry,
        exits=exits, adapters=adapters, atr_multiple="2.0",
        take_profit_rr="1.4", max_hold_bars=30,
    )
    genome["rule_spec"]["direction"] = "long"
    genome.pop("research_entry_risk")
    genome["futures_risk"] = _full_risk(
        stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
              "min_atr": "1.1", "max_atr": "2.3", "over_max": "cap"},
        partial_exit={"at_r": "1.4", "fraction": "0.45"},
        lock_r="0.2",
        trail={"atr_multiple": "2.0", "activation_r": "1.4"},
        risk_per_trade_pct="0.9",
        exit_confirm_bars=2,
        exit_signal_action="close",
    )
    return {
        "key": "bullish-trend-long-v1-mirror",
        "title": "Bullish Trend Long (4h, mirror of Bearish Trend Short v3)",
        "genome": genome,
        "approximations": FULL_INTERPRETATIONS + [
            "LONG side: Bearish Trend Short v3 mirrored (owner's choice A, 2026-10-25); "
            "RSI 30-60 mirrored to 40-70; support distance mirrored to resistance distance",
            "stop: a swing stop farther than 2.3 ATR is placed at 2.3 ATR; only a stop closer "
            "than 1.1 ATR refuses the entry",
        ],
    }


def trend_long_short() -> dict[str, Any]:
    """The owner's two-sided trend strategy (alternative 2, 2026-10-25):
    Bullish Trend Long (mirror) as the LONG side, Bearish Trend Short v3 as
    the SHORT side, one 4h strategy that closes before it opens the other
    way."""
    long = bullish_trend_long()
    short = bearish_trend_short(variant="full", regime_1d=False, stop_cap=True)
    genome = {
        "lineage": "futures-trend-long-short",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "both",
            "entry_rules": [],
            "exit_rules": [],
            "required_features": [],
        },
        "two_sided": {
            "version": "two-sided-v1",
            "long": deepcopy(long["genome"]),
            "short": deepcopy(short["genome"]),
        },
    }
    return {
        "key": "trend-long-short-v1",
        "title": "Trend LONG + SHORT (4h): Bullish Trend Long + Bearish Trend Short v3",
        "genome": genome,
        "approximations": ["two-sided: close first, the other side opens on a later candle; "
                           "each side must be net positive"]
        + [f"LONG: {item}" for item in long["approximations"]]
        + [f"SHORT: {item}" for item in short["approximations"]],
    }


HEALTH_INTERPRETATIONS = [
    "original: multi-factor-trend-a-4h-health (LONG only, SPOT research engine)",
    "RSI(14) 20-80 kept from the original on both sides (symmetric around 50)",
    "resistance distance: (nearest resistance - close) / ATR(14), Quant's "
    "nearest_resistance_distance_atr; SHORT mirror (close - nearest support) / ATR(14)",
    "two closes beyond EMA20: the exit rule must hold on two closed 4h candles in a row "
    "(exit_confirm_bars = 2) instead of the original's history adapter, same condition",
    "stop: structure stop (20-bar swing low/high +/- 0.35 ATR) between 1.1 and 2.5 ATR; "
    "farther than 2.5 ATR is placed at 2.5 ATR (the original's 2.5 x ATR stop), "
    "closer than 1.1 ATR skips the entry",
    "trail: 3 x ATR(14) from +1R as the original; the futures engine fixes the "
    "distance with the entry candle's ATR",
    "no take-profit, no partial exit (as the original); max hold 30 days (180 x 4h)",
    "risk per trade: 0.9 % (original 1 %), capped by the margin budget; "
    "leverage chosen per validation run (1-3x)",
]


def _mft_health_side(side: str) -> dict[str, Any]:
    """One side of the two-sided multi-factor-trend-a-4h-health (owner's
    specification 2026-10-25): LONG is the original's rules on the futures
    engine; SHORT is the exact mirror."""
    tf = 240
    long = side == "long"
    above, below = ("gt", "lt") if long else ("lt", "gt")
    prefix = f"mft_health_{side}"
    distance = RESISTANCE_DISTANCE_ATR if long else SUPPORT_DISTANCE_ATR
    adapters = {
        f"{prefix}_ema20_vs_ema50": _compare(
            f"{prefix}_ema20_vs_ema50", above, _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
        f"{prefix}_close_vs_ema20": _compare(
            f"{prefix}_close_vs_ema20", above, _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
        distance: _resistance_distance_atr() if long else _support_distance_atr(),
        f"{prefix}_close_against_ema20": _compare(
            f"{prefix}_close_against_ema20", below, _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
    }
    entry = [
        _rule(tf, f"{prefix}_ema20_vs_ema50", "eq", True),
        _rule(tf, f"{prefix}_close_vs_ema20", "eq", True),
        _rule(tf, "rsi_14", "between", [20, 80]),
        _rule(tf, distance, "gte", 2.0),
    ]
    exits = [_rule(tf, f"{prefix}_close_against_ema20", "eq", True)]
    genome = _genome(
        lineage=f"mft-a-4h-health-{side}", timeframe=tf, entry=entry, exits=exits,
        adapters=adapters, atr_multiple="2.5", take_profit_rr=None, max_hold_bars=180,
    )
    genome["rule_spec"]["direction"] = side
    genome.pop("research_entry_risk")
    genome["futures_risk"] = _full_risk(
        stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
              "min_atr": "1.1", "max_atr": "2.5", "over_max": "cap"},
        trail={"atr_multiple": "3.0", "activation_r": "1.0"},
        risk_per_trade_pct="0.9",
        exit_confirm_bars=2,
        exit_signal_action="close",
    )
    return genome


def mft_health_long() -> dict[str, Any]:
    """multi-factor-trend-a-4h-health, LONG side alone on the futures engine."""
    return {
        "key": "mft-a-4h-health-long-v1",
        "title": "MFT A 4h Health LONG (4h): EMA20 > EMA50, close > EMA20, resistance >= 2 ATR",
        "genome": _mft_health_side("long"),
        "approximations": list(HEALTH_INTERPRETATIONS),
    }


def mft_health_short() -> dict[str, Any]:
    """multi-factor-trend-a-4h-health mirrored: the SHORT side alone."""
    return {
        "key": "mft-a-4h-health-short-v1",
        "title": "MFT A 4h Health SHORT (4h): EMA20 < EMA50, close < EMA20, support >= 2 ATR",
        "genome": _mft_health_side("short"),
        "approximations": list(HEALTH_INTERPRETATIONS) + ["SHORT side: the LONG rules mirrored"],
    }


HEALTH_SHORT_TREND_INTERPRETATIONS = [
    "original: multi-factor-trend-a-4h-health (LONG only, SPOT research engine); "
    "a SHORT-only strategy for the downside, not a side of a two-sided one",
    "entry (closed 4h candles): EMA20 < EMA50, close < EMA20, "
    "(close - nearest support) / ATR(14) >= 2.0 (no support level below: no entry), "
    "ADX(14) > 20, -DI(14) > +DI(14)",
    "regime: the last closed 1d candle's close < 1d EMA200, only once EMA200 has "
    "200 closed daily candles (ema_200_warmup_complete); Kraken 1d history",
    "no RSI filter (the owner's entry list has none; health-short-v1 kept RSI 20-80)",
    "stop: 20-bar highest high + 0.35 ATR (the buffer of health-short-v1 and Bearish "
    "Trend v3); farther than 2.3 ATR is placed at 2.3 ATR, closer than 1.1 ATR skips "
    "the entry",
    "exit: two closed 4h candles in a row above EMA20 (exit_confirm_bars = 2)",
    "trail: 3 x ATR(14) (the original health's multiple) from the lowest mark since "
    "entry, active from +1R as the original; the distance is fixed with the entry "
    "candle's ATR",
    "no take-profit, no partial exit (as the original); max hold 30 days (180 x 4h)",
    "risk per trade: 0.9 %, capped by the margin budget; leverage chosen per "
    "validation run (1x in the Research Hub)",
]


def mft_health_short_trend() -> dict[str, Any]:
    """MFT A 4h Health SHORT v2 (owner's specification 2026-10-26): a
    SHORT-only strategy built from multi-factor-trend-a-4h-health for the
    downside. health-short-v1's trend and support rules plus trend strength
    (ADX(14) > 20, -DI > +DI) and the 1d regime (close < 1d EMA200), without
    its RSI filter; the swing stop is capped at 2.3 ATR (v1: 2.5). Exit,
    trail, max hold and risk are the health strategy's. A new frozen version
    in health-short-v1's family; v1 stays as it was."""
    tf = 240
    prefix = "mft_health_short"
    adapters = {
        f"{prefix}_ema20_vs_ema50": _compare(
            f"{prefix}_ema20_vs_ema50", "lt", _field("ema_20"), _field("ema_50"),
            ["ema_20", "ema_50"]),
        f"{prefix}_close_vs_ema20": _compare(
            f"{prefix}_close_vs_ema20", "lt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
        SUPPORT_DISTANCE_ATR: _support_distance_atr(),
        "short_minus_di_above_plus_di": _compare(
            "short_minus_di_above_plus_di", "gt", _field("minus_di_14"),
            _field("plus_di_14"), ["minus_di_14", "plus_di_14"]),
        "short_regime_1d_close_below_ema200": _compare(
            "short_regime_1d_close_below_ema200", "lt", _field("close_price"),
            _field("ema_200"), ["close_price", "ema_200"]),
        f"{prefix}_close_against_ema20": _compare(
            f"{prefix}_close_against_ema20", "gt", _field("close_price"), _field("ema_20"),
            ["close_price", "ema_20"]),
    }
    entry = [
        _rule(tf, f"{prefix}_ema20_vs_ema50", "eq", True),
        _rule(tf, f"{prefix}_close_vs_ema20", "eq", True),
        _rule(tf, SUPPORT_DISTANCE_ATR, "gte", 2.0),
        _rule(1440, "short_regime_1d_close_below_ema200", "eq", True),
        _rule(1440, "ema_200_warmup_complete", "eq", True),
        _rule(tf, "adx_14", "gt", 20),
        _rule(tf, "short_minus_di_above_plus_di", "eq", True),
    ]
    exits = [_rule(tf, f"{prefix}_close_against_ema20", "eq", True)]
    genome = _genome(
        lineage="mft-a-4h-health-short", timeframe=tf, entry=entry, exits=exits,
        adapters=adapters, atr_multiple="2.3", take_profit_rr=None, max_hold_bars=180,
    )
    genome.pop("research_entry_risk")
    genome["futures_risk"] = _full_risk(
        stop={"type": "swing", "lookback_bars": 20, "buffer_atr": "0.35",
              "min_atr": "1.1", "max_atr": "2.3", "over_max": "cap"},
        trail={"atr_multiple": "3.0", "activation_r": "1.0"},
        risk_per_trade_pct="0.9",
        exit_confirm_bars=2,
        exit_signal_action="close",
    )
    return {
        "key": "mft-a-4h-health-short-v2-trend",
        "source": "owner_specification_2026-10-26",
        "title": "MFT A 4h Health SHORT v2 (4h): downtrend + ADX/-DI + 1d EMA200, stop cap 2.3 ATR",
        "genome": genome,
        "approximations": list(HEALTH_SHORT_TREND_INTERPRETATIONS),
    }


def mft_health_long_short() -> dict[str, Any]:
    """The owner's two-sided multi-factor-trend-a-4h-health (2026-10-25):
    the LONG and SHORT sides above in one 4h strategy that closes before it
    opens the other way."""
    long, short = mft_health_long(), mft_health_short()
    genome = {
        "lineage": "mft-a-4h-health-long-short",
        "strategy_type": "research_rule_spec_v1",
        "research_only": True,
        "trading_style": "swing",
        "rule_spec": {
            "version": "research_rule_spec_v1",
            "direction": "both",
            "entry_rules": [],
            "exit_rules": [],
            "required_features": [],
        },
        "two_sided": {
            "version": "two-sided-v1",
            "long": deepcopy(long["genome"]),
            "short": deepcopy(short["genome"]),
        },
    }
    return {
        "key": "mft-a-4h-health-long-short-v1",
        "title": "MFT A 4h Health LONG + SHORT (4h), mirrored, close before flip",
        "genome": genome,
        "approximations": ["two-sided: close first, the other side opens on a later candle; "
                           "each side must be net positive"] + list(HEALTH_INTERPRETATIONS),
    }


STRATEGIES = {
    "bearish-trend-short": bearish_trend_short,
    "overbought-fade-short": overbought_fade_short,
}


def candidate_fields(strategy: dict[str, Any]) -> dict[str, Any]:
    """Fields for ``create_manual_research_candidate``; the futures
    validation must accept the genome or nothing is stored."""
    genome = deepcopy(strategy["genome"])
    fingerprint = canonical_fingerprint({
        "version": STRATEGY_VERSION, "key": strategy["key"], "genome": genome,
    })
    candidate_id = uuid5(NAMESPACE_URL, "tradingcenter:futures-short-strategy:" + fingerprint)
    try:
        plan = futures_strategy_plan({
            "id": str(candidate_id), "strategy_type": "research_rule_spec_v1", "genome": genome,
        })
    except FuturesValidationRefused as exc:  # a broken spec is never stored
        raise ValueError(f"{strategy['key']}: {exc}") from exc
    return {
        "candidate_id": UUID(str(candidate_id)),
        "design_fingerprint": fingerprint,
        "title": strategy["title"],
        "strategy_type": "research_rule_spec_v1",
        "lineage": genome["lineage"],
        "hypothesis": {
            "source": strategy.get("source", "owner_specification_2026-10-25"),
            "summary": strategy["title"],
            "approximations": list(strategy["approximations"]),
        },
        "evidence": {
            "manual_design_fingerprint": fingerprint,
            "provenance": {
                "futures_short_strategy": {
                    "version": STRATEGY_VERSION,
                    "key": strategy["key"],
                    "written_by": "owner",
                    "approximations": list(strategy["approximations"]),
                    "market": "okx:FUTURES",
                    "authority": {"paper": False, "promotion": False, "live": False},
                }
            },
        },
        "genome": genome,
        "plan_side": "both" if plan.get("two_sided") else plan["side"].value,
        "plan_timeframes": plan["timeframes"],
    }
