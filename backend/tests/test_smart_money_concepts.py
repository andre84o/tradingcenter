"""Smart Money Concepts in the rule catalog (owner decision 2026-10-27).

``price_action.compute_smart_money_features``: break of structure / change
of character, fair value gap zones, order blocks and the dealing range, on
closed candles and the confirmed pivots every other price-action feature
uses. Added next to the validated strategies, never in their place; the
research chain decides what has an edge.
"""
from datetime import datetime, timedelta, timezone

import pandas as pd

from app.services import price_action as pa
from app.services.capability_registry import PRICE_ACTION_FEATURES
from app.services.quant import compute_quant_snapshot
from app.services.research_rules import (
    FEATURE_VALUE_GUIDANCE,
    RULE_FEATURE_SCHEMA_VERSION,
    SUPPORTED_FEATURES,
)
from app.services.strategy_lab_spec import (
    BOOLEAN_FEATURES,
    ENUM_FEATURES,
    LEVEL_FEATURES,
    NUMERIC_FEATURES,
    WARMUP_BARS,
)

START = datetime(2026, 1, 1, tzinfo=timezone.utc)
TOL = 0.35  # atr_14 = 1.0 -> pivot tolerance max(0.35, close * 0.0005)


def frame(rows):
    """rows: (open, high, low, close) per closed candle."""
    return pd.DataFrame([
        {"open_time": (START + timedelta(minutes=i)).isoformat(), "open": o, "high": h, "low": l,
         "close": c, "vwap": c, "volume_base": 100.0}
        for i, (o, h, l, c) in enumerate(rows)
    ])


def features(rows):
    f = frame(rows)
    return pa.compute_price_action_features(frame=f, atr_14=1.0, atr_series=pd.Series([1.0] * len(f)))


def up_candles(highs, bearish_at=()):
    """Bullish candles (close = high - 0.5) with a bearish one where asked."""
    rows = []
    for i, h in enumerate(highs):
        if i in bearish_at:
            rows.append((h - 0.5, h, h - 2.5, h - 1.5))
        else:
            rows.append((h - 1.0, h, h - 2.0, h - 0.5))
    return rows


def mirror(rows, axis=200.0):
    return [(axis - o, axis - l, axis - h, axis - c) for (o, h, l, c) in rows]


# Highs: swing high 105 at 2, higher swing high 108 at 6 (confirmed at 8),
# the last close 109.5 is the first close above 108.
BOS_ROWS = up_candles([100, 101, 105, 102, 101, 103, 108, 104, 103, 106, 110], bearish_at=(9,))
# Highs: swing high 115 at 2, lower swing high 112 at 6, the last close
# 112.5 is the first close above the lower high.
CHOCH_ROWS = up_candles([110, 111, 115, 112, 110, 109, 112, 108, 107, 109, 113])


def test_first_close_above_a_higher_high_is_a_bullish_break_of_structure():
    out = features(BOS_ROWS)
    assert out["break_of_structure"] == "bullish"
    assert out["change_of_character"] == "none"
    assert out["structure_break_level"] == 108.0
    # The candle before the break is not a break (the swing holds).
    before = features(BOS_ROWS[:-1])
    assert before["break_of_structure"] == "none" and before["structure_break_level"] is None


def test_first_close_above_a_lower_high_is_a_bullish_change_of_character():
    out = features(CHOCH_ROWS)
    assert out["change_of_character"] == "bullish"
    assert out["break_of_structure"] == "none"
    assert out["structure_break_level"] == 112.0


def test_mirrored_candles_give_the_bearish_labels_and_levels():
    out = features(mirror(BOS_ROWS))
    assert out["break_of_structure"] == "bearish"
    assert out["structure_break_level"] == 200.0 - 108.0
    assert out["in_discount"] is True and out["in_premium"] is False
    assert features(mirror(CHOCH_ROWS))["change_of_character"] == "bearish"


def test_order_block_is_the_last_opposite_candle_before_the_break_and_dies_on_a_close_through():
    out = features(BOS_ROWS)
    # Candle 9 is the bearish candle before the close above 108: high 105.5 (106 - 0.5), low 103.5.
    assert (out["bullish_order_block_low"], out["bullish_order_block_high"]) == (103.5, 106.0)
    assert out["bullish_order_block_age_bars"] == 1
    assert out["price_in_bullish_order_block"] is False
    # Price comes back into the block: inside; a close below it: gone.
    inside = features(BOS_ROWS + [(109.0, 109.5, 104.0, 105.0)])
    assert inside["price_in_bullish_order_block"] is True and inside["bullish_order_block_age_bars"] == 2
    gone = features(BOS_ROWS + [(109.0, 109.5, 102.0, 103.0)])
    assert gone["bullish_order_block_low"] is None and gone["price_in_bullish_order_block"] is False
    mirrored = features(mirror(BOS_ROWS))
    assert (mirrored["bearish_order_block_low"], mirrored["bearish_order_block_high"]) == (94.0, 96.5)


def test_fair_value_gap_zone_stays_until_filled():
    rows = [(9.2, 10.0, 9.0, 9.8), (10.6, 11.0, 10.5, 10.9), (11.6, 13.0, 11.5, 12.8)]
    out = features(rows)
    assert (out["bullish_fvg_low"], out["bullish_fvg_high"], out["bullish_fvg_age_bars"]) == (10.0, 11.5, 0)
    assert out["fair_value_gap"] == "bullish" and out["price_in_bullish_fvg"] is False
    partial = features(rows + [(12.0, 12.0, 11.0, 11.2)])
    assert partial["bullish_fvg_age_bars"] == 1 and partial["price_in_bullish_fvg"] is True
    filled = features(rows + [(12.0, 12.0, 11.0, 11.2), (11.2, 11.5, 9.8, 10.1)])
    assert filled["bullish_fvg_low"] is None and filled["price_in_bullish_fvg"] is False
    assert features(mirror(rows))["bearish_fvg_high"] == 200.0 - 10.0


def test_dealing_range_premium_and_discount():
    out = features(BOS_ROWS)
    assert (out["dealing_range_low"], out["dealing_range_high"]) == (101.0, 108.0)
    assert out["equilibrium"] == 104.5
    assert round(out["dealing_range_position_pct"], 2) == round((109.5 - 101.0) / 7.0 * 100.0, 2)
    assert out["in_premium"] is True and out["in_discount"] is False
    too_short = features(BOS_ROWS[:4])
    assert too_short["dealing_range_low"] is None and too_short["dealing_range_position_pct"] is None
    assert too_short["in_discount"] is False and too_short["break_of_structure"] == "none"


def test_no_look_ahead_breaks_seen_candle_by_candle_equal_the_full_series():
    closes = pd.Series([r[3] for r in BOS_ROWS], dtype=float).to_numpy()
    f = frame(BOS_ROWS)
    from app.services.market_structure import extract_confirmed_pivots

    pivots, _ = extract_confirmed_pivots(frame=f, atr_14=1.0)
    highs = [p for p in pivots if p["kind"] == "high"]
    full = pa._structure_breaks(closes, highs, kind="high", pivot_radius=2)
    assert full == [(6, 105.0), (10, 108.0)]
    seen = [
        i for i in range(len(BOS_ROWS))
        if features(BOS_ROWS[:i + 1])["break_of_structure"] != "none"
        or features(BOS_ROWS[:i + 1])["change_of_character"] != "none"
    ]
    # A break needs two confirmed swings: the break of 105 at candle 6 is
    # known to a reader at 6 only as a break (one swing), so only 10 is
    # labelled; nothing is labelled from a pivot confirmed later.
    assert seen == [10]


def test_every_smc_feature_is_registered_once_and_the_schema_version_is_unchanged():
    keys = set(pa.SMC_FEATURE_KEYS)
    assert keys <= SUPPORTED_FEATURES and keys <= PRICE_ACTION_FEATURES
    catalogs = [set(NUMERIC_FEATURES), set(BOOLEAN_FEATURES), set(ENUM_FEATURES), set(LEVEL_FEATURES)]
    for key in keys:
        assert sum(key in catalog for catalog in catalogs) == 1, key
        assert key in WARMUP_BARS, key
    for key in keys & (set(BOOLEAN_FEATURES) | set(ENUM_FEATURES)):
        assert key in FEATURE_VALUE_GUIDANCE, key
    assert ENUM_FEATURES["break_of_structure"][0] == ("bullish", "bearish", "none")
    # Existing feature values are unchanged, so research checkpoints keep
    # their identity.
    assert RULE_FEATURE_SCHEMA_VERSION == "price-action-v2"
    out = features(BOS_ROWS)
    assert keys <= set(out)


def test_quant_snapshot_carries_the_smc_keys():
    rows = []
    for i in range(80):
        close = 100.0 + (i % 7) + i * 0.1
        rows.append({
            "open_time": START + timedelta(hours=i), "open": close - 0.3, "high": close + 1.0,
            "low": close - 1.0, "close": close, "vwap": close, "volume_base": 10.0, "trade_count": 3,
        })
    snapshot = compute_quant_snapshot(
        exchange="kraken", symbol="BTC/USD", interval_minutes=60, candles=rows,
        order_book_imbalance=0.0, min_candles=40, as_of=rows[-1]["open_time"] + timedelta(hours=2),
    )
    assert set(pa.SMC_FEATURE_KEYS) <= set(snapshot)
    assert snapshot["break_of_structure"] in {"bullish", "bearish", "none"}
    assert isinstance(snapshot["in_discount"], bool)
