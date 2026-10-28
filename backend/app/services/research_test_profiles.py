"""Research test profiles: the backend owns how a strategy is tested.

A profile fixes, per strategy, the frozen candidate (lineage and spec), its
signal timeframe, the replay cadence (``INTELLIGENCE_POLL_SECONDS``) and the
symbols it may be tested on. Every test runs on one step of the fixed,
sequential period list ``TEST_STEPS``: step 0 is in-sample, steps 1 and 2 are
out-of-sample and never overlap an earlier step. A new test starts at step 0;
an approved AI proposal (one allow-listed parameter change) is tested on the
next step only, so a change is always proven on data it was not derived
from. The Research Hub and the queue API can choose a profile and a symbol,
never a timeframe, period or cadence.

Strategy Lab profiles. Besides the fixed profiles below, every strategy the
Strategy Lab built from an approved AI proposal is a profile per timeframe
(key ``strategy-lab-<12 hex>-v<n>-<timeframe>``, see ``lab_profile``). Its
family, spec and timeframe are encoded in the key and its cadence follows
from the timeframe, so the queue validates a lab entry without a database;
the API resolves the symbols from the stored build and the robot checks the
frozen candidate before it runs. No profile is written by hand per strategy.
On a lab profile the last step is the holdout: discovery never sees data or
results from that period.

Research Validation v2 (validation batches). A new test is no longer one
step: it is a validation batch of chronological blocks that runs one frozen
strategy version on every block automatically and in order
(``VALIDATION_BLOCKS``: four development/validation blocks and the locked
holdout, together 2020-01-01 .. 2026-06-30 without gaps or overlap). The
blocks are evaluation partitions, not walk-forward windows: each block entry
validates with ``walk_forward.anchor = "test_start"``, so its internal
walk-forward test windows tile the block itself and every window warms up on
the real history before it. Generation 0 (the original strategy) runs all
blocks; generation 1+ (an approved AI proposal: a derived, frozen version)
runs the development blocks only. 1m strategies keep their three short,
verified periods as blocks (two development, one holdout); no candle range
is added for them. Legacy step entries (``TEST_STEPS``) stay valid and keep
their behaviour.

Research only: profiles grant no PAPER, Risk Guard, promotion or LIVE
authority.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

PROFILES_VERSION = "research-test-profiles-v1"

# Every walk-forward test window in candidate validation starts a fresh
# account with this capital (research_validation); a test's net PnL is the
# sum over its windows, its return the windows compounded.
RESEARCH_WINDOW_CAPITAL_USD = Decimal("100")

# The step 5b runner scripts (backend/scripts/) and their spec-version
# prefixes. The Test-Robot runs only these; Strategy Lab uses the prefix of a
# candidate's design_version to name its runner.
RUNNER_SCRIPTS: tuple[tuple[str, str], ...] = (
    ("run_breakout_trend_candidates.py", "breakout-trend-candidates"),
    ("run_breakout_trend_v2_candidates.py", "breakout-trend-v2-candidates"),
    ("run_trend_1h_candidates.py", "trend-1h-candidates"),
    ("run_trend_following_candidates.py", "trend-following-candidates"),
    ("run_mean_reversion_candidates.py", "mean-reversion-candidates"),
    ("run_liquidity_sweep_candidates.py", "liquidity-sweep-candidates"),
    # Strategy Lab strategies: loaded from the database by family and spec
    # (no specs in code; the robot resolves them separately).
    ("run_strategy_lab_candidates.py", "strategy-lab-candidates"),
    ("run_multi_factor_trend_candidates.py", "multi-factor-trend-candidates"),
    # The owner's SHORT strategies: Kraken price history through the futures
    # engine with OKX futures costs (labelled; never OKX futures evidence).
    ("run_futures_short_candidates.py", "futures-short-candidates"),
)

TEST_STEPS: tuple[dict[str, str | int], ...] = (
    {"step": 0, "kind": "in_sample", "start": "2020-01-01", "end": "2021-12-31"},
    {"step": 1, "kind": "out_of_sample", "start": "2022-01-01", "end": "2023-12-31"},
    {"step": 2, "kind": "out_of_sample_2", "start": "2024-01-01", "end": "2026-06-30"},
)

# 1m research profile (Strategy Lab). A two-year 1m walk-forward is about a
# million candles per symbol and step, so 1m uses three short, separate,
# non-overlapping periods inside the same development / validation /
# holdout boundaries as TEST_STEPS (steps 0 and 1 end before the holdout
# starts, step 2 lies inside it), each at most MAX_ONE_MINUTE_STEP_DAYS
# (about 89k candles), with short walk-forward windows so validation can
# still reach its minimum window count.
ONE_MINUTE = 1
MAX_ONE_MINUTE_STEP_DAYS = 62
TEST_STEPS_1M = (
    {"step": 0, "kind": "in_sample", "start": "2023-09-01", "end": "2023-10-31"},
    {"step": 1, "kind": "out_of_sample", "start": "2023-11-01", "end": "2023-12-31"},
    {"step": 2, "kind": "out_of_sample_2", "start": "2024-01-01", "end": "2024-02-29"},
)
ONE_MINUTE_WALK_FORWARD = {
    "train_days": 7,
    "test_days": 2,
    "purge_minutes": 240,
    "embargo_days": 0,
}


# Research Validation v2: the five evaluation blocks (calendar quarters:
# 15/15/15/15/18 months). Blocks 1-4 are used for development and
# validation (AI analysis reads them); block 5 is the locked holdout: only
# generation 0 runs it once and no AI, learning, discovery or comparison
# reads it.
BLOCK_MODEL = "blocks-v2"
VALIDATION_BLOCKS: tuple[dict[str, Any], ...] = (
    {"block": 1, "kind": "development", "start": "2020-01-01", "end": "2021-03-31"},
    {"block": 2, "kind": "development", "start": "2021-04-01", "end": "2022-06-30"},
    {"block": 3, "kind": "validation", "start": "2022-07-01", "end": "2023-09-30"},
    {"block": 4, "kind": "validation", "start": "2023-10-01", "end": "2024-12-31"},
    {"block": 5, "kind": "holdout", "start": "2025-01-01", "end": "2026-06-30"},
)
# 1m: the verified short periods of TEST_STEPS_1M as blocks; the last one
# is the 1m holdout. No longer 1m range is invented.
VALIDATION_BLOCKS_1M: tuple[dict[str, Any], ...] = (
    {"block": 1, "kind": "development", "start": "2023-09-01", "end": "2023-10-31"},
    {"block": 2, "kind": "validation", "start": "2023-11-01", "end": "2023-12-31"},
    {"block": 3, "kind": "holdout", "start": "2024-01-01", "end": "2024-02-29"},
)
HOLDOUT_KIND = "holdout"
# Block entries place their walk-forward test windows inside the block.
BLOCK_WINDOW_ANCHOR = "test_start"


def blocks_for(timeframe_minutes: Any = None) -> tuple[dict[str, Any], ...]:
    """The validation blocks of a timeframe (1m: the short verified ones)."""
    return VALIDATION_BLOCKS_1M if timeframe_minutes == ONE_MINUTE else VALIDATION_BLOCKS


def development_blocks(timeframe_minutes: Any = None) -> tuple[dict[str, Any], ...]:
    return tuple(b for b in blocks_for(timeframe_minutes) if b["kind"] != HOLDOUT_KIND)


def holdout_block(timeframe_minutes: Any = None) -> dict[str, Any]:
    return next(b for b in blocks_for(timeframe_minutes) if b["kind"] == HOLDOUT_KIND)


def get_block(block: Any, timeframe_minutes: Any = None) -> dict[str, Any]:
    blocks = blocks_for(timeframe_minutes)
    if isinstance(block, bool) or not isinstance(block, int) or not 1 <= block <= len(blocks):
        raise ResearchProfileError(f"unknown validation block {block!r}")
    return dict(blocks[block - 1])


def is_batch_entry(entry: dict[str, Any] | None) -> bool:
    """A Research Validation v2 block entry (part of a validation batch)."""
    return bool(entry) and entry.get("validation_model") == BLOCK_MODEL


def block_walk_forward(timeframe_minutes: Any = None) -> dict[str, Any]:
    """The walk-forward settings of a block entry: windows anchored at the
    block start, plus the short 1m windows for a 1m strategy."""
    return {**(walk_forward_for(timeframe_minutes) or {}), "anchor": BLOCK_WINDOW_ANCHOR}


def entry_timeframe(entry: dict[str, Any]) -> int | None:
    profile = entry.get("profile")
    if is_lab_profile(profile):
        try:
            return parse_lab_profile_key(profile)["timeframe_minutes"]
        except ResearchProfileError:
            return None
    fixed = PROFILES.get(str(profile or ""))
    return fixed["timeframe_minutes"] if fixed else None


def steps_for(timeframe_minutes: Any = None) -> tuple[dict[str, Any], ...]:
    """The test steps of a timeframe: the short 1m steps or TEST_STEPS."""
    return TEST_STEPS_1M if timeframe_minutes == ONE_MINUTE else TEST_STEPS


def walk_forward_for(timeframe_minutes: Any = None) -> dict[str, int] | None:
    """Walk-forward window overrides of a timeframe (None: the defaults)."""
    return dict(ONE_MINUTE_WALK_FORWARD) if timeframe_minutes == ONE_MINUTE else None

# profile key -> frozen candidate, timeframe and cadence. timeframe_minutes is
# the genome's signal timeframe (the first entry rule); the robot refuses an
# entry whose resolved candidate has another one. intelligence_poll_seconds
# is the replay decision cadence: 3600 decides on every closed 1h candle;
# 900 is the runtime cadence the validated trend-following v3 and
# mean-reversion v6 runs used (v6 sets research_evaluation_interval_minutes
# = 15, which may not exceed the poll).
# added_at: when the profile was added to this file (its first commit, UTC);
# the Research Hub shows it as the profile's creation time. Set it for a
# new profile from its commit, never from a later edit.
PROFILES: dict[str, dict[str, Any]] = {
    "multi-factor-trend-a": {
        "label": "Multi-factor A · RSI / EMA / Structure (1h)",
        "added_at": "2026-10-22T18:58:09+00:00",
        "strategy_family": "multi-factor-trend-a-1h",
        "spec_version": "v1",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
    },
    "multi-factor-trend-b": {
        "label": "Multi-factor B · RSI / EMA / ADX / Volume (1h)",
        "added_at": "2026-10-22T18:58:09+00:00",
        "strategy_family": "multi-factor-trend-b-1h",
        "spec_version": "v1",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
    },
    "multi-factor-trend-c": {
        "label": "Multi-factor C · Trend / Structure / 4h Regime (1h)",
        "added_at": "2026-10-22T18:58:09+00:00",
        "strategy_family": "multi-factor-trend-c-1h",
        "spec_version": "v1",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
    },
    "multi-factor-trend-a-4h": {
        "label": "Multi-factor A · RSI / EMA / Structure (4h)",
        "added_at": "2026-10-22T21:37:50+00:00",
        "strategy_family": "multi-factor-trend-a-4h",
        "spec_version": "v2",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-adx": {
        "label": "Multi-factor A 4h · ADX rising > 25 [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-adx",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-partial": {
        "label": "Multi-factor A 4h · 50% partial at +1.5R [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-partial",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-trail": {
        "label": "Multi-factor A 4h · 1.9 ATR trailing [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-trail",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-time": {
        "label": "Multi-factor A 4h · 96h max hold [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-time",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-room": {
        "label": "Multi-factor A 4h · 3 ATR resistance room [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-room",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-stop": {
        "label": "Multi-factor A 4h · 2.2 ATR initial stop [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-stop",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-health": {
        "label": "Multi-factor A 4h · Two closes below EMA20 exit [isolated]",
        "added_at": "2026-10-22T22:49:34+00:00",
        "strategy_family": "multi-factor-trend-a-4h-health",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-v1-1-4h": {
        "label": "Multi-factor trend v1.1 · ADX / Volume / Chop / Regime (4h)",
        "added_at": "2026-10-24T13:06:58+00:00",
        "strategy_family": "multi-factor-trend-v1-1-4h",
        "spec_version": "v4",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        # Specified after the 4h A's holdout had been seen.
        "development_only": True,
    },
    "multi-factor-trend-v1-2-4h": {
        "label": "Multi-factor trend v1.2 · ADX / Volume / Room (4h)",
        "added_at": "2026-10-24T14:37:40+00:00",
        "strategy_family": "multi-factor-trend-v1-2-4h",
        "spec_version": "v5",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        # New family: without this flag the Hub would queue block 5.
        # Specified after v1.1 and the 4h A's holdout had been seen.
        "development_only": True,
    },
    "breakout-trend-v2": {
        "label": "Breakout trend v2 (1h)",
        "added_at": "2026-10-21T11:35:03+00:00",
        "strategy_family": "breakout-trend-v2-1h",
        "spec_version": "v2",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
    # Owner's specification 2026-10-25, replacing breakout-trend-v2 (1h):
    # 1h EMA20/50 + ADX/DI + RSI + volume in a 4h EMA200 uptrend, structure
    # stop capped at 2.2 ATR, ATR trail from +1R (run_trend_1h_candidates.py).
    "trend-following-1h": {
        "label": "Trend following 1h (EMA20/50, ADX/DI, 4h EMA200, strukturstopp)",
        "added_at": "2026-10-25T22:30:00+00:00",
        "strategy_family": "trend-following-1h",
        "spec_version": "v1",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
    },
    "trend-following": {
        "label": "Trend following v3 (1d)",
        "added_at": "2026-10-21T11:35:03+00:00",
        "strategy_family": "trend-following-1d",
        "spec_version": "v3",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
    # Owner decision 2026-10-27: SMA200 instead of EMA200. v4 is the
    # validated v3 (Ellen #4's strategy) with that one swap; specified after
    # v3's holdout had been seen, so development blocks only.
    "trend-following-sma200": {
        "label": "Trend following v4 (1d, SMA200)",
        "added_at": "2026-10-27T18:28:27+00:00",
        "strategy_family": "trend-following-1d-sma200",
        "spec_version": "v4",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    # The same frozen v4 tested again (owner's request 2026-10-28). The first
    # test's ETH blocks and BTC block 1 reused prepared cache files without
    # sma_200 and never traded (fixed in #523, docs/architecture.md,
    # "Prepared quant cache and the snapshot schema"); its rejected entries
    # stay as the record, so the rerun is its own profile.
    "trend-following-sma200-r2": {
        "label": "Trend following v4 (1d, SMA200), omkörning efter cachefelet",
        "added_at": "2026-10-28T12:10:00+00:00",
        "strategy_family": "trend-following-1d-sma200",
        "spec_version": "v4",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
        "rerun_of": "trend-following-sma200",
    },
    # Owner decision 2026-10-28: Smart Money Concepts only as a filter or a
    # confirmation on the indicators we already use, never the engine. Each
    # profile is an existing strategy with exactly one SMC entry filter;
    # specified after their holdouts had been seen, so development blocks only.
    "multi-factor-trend-a-4h-trail-smc-discount": {
        "label": "Multi-factor A 4h trail + SMC-filter: inte i premium (4h)",
        "added_at": "2026-10-28T17:00:00+00:00",
        "strategy_family": "multi-factor-trend-a-4h-trail-smc-discount",
        "spec_version": "v6",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "multi-factor-trend-a-4h-trail-smc-orderblock": {
        "label": "Multi-factor A 4h trail + SMC-filter: färskt bullish order block (4h)",
        "added_at": "2026-10-28T17:00:00+00:00",
        "strategy_family": "multi-factor-trend-a-4h-trail-smc-orderblock",
        "spec_version": "v6",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    "trend-following-smc-discount": {
        "label": "Trend following v3 + SMC-filter: inte i premium (1d)",
        "added_at": "2026-10-28T17:00:00+00:00",
        "strategy_family": "trend-following-1d-smc-discount",
        "spec_version": "v5",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
    },
    # The SMC profiles' bases tested again (owner's request 2026-10-28): the
    # first tests ran on 2026-10-24 under the legacy fee model and trend
    # following v3 never ran on BTC with these blocks, so the SMC comparison
    # needs the same frozen bases on both symbols under FEE_MODEL
    # okx-fees-v1. Development blocks only; the first tests stay the record.
    "multi-factor-trend-a-4h-trail-okx-fees": {
        "label": "Multi-factor A 4h trail, omkörning med OKX-avgifter (jämförelse för SMC)",
        "added_at": "2026-10-28T18:20:00+00:00",
        "strategy_family": "multi-factor-trend-a-4h-trail",
        "spec_version": "v3",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
        "rerun_of": "multi-factor-trend-a-4h-trail",
    },
    "trend-following-okx-fees": {
        "label": "Trend following v3 (1d), omkörning med OKX-avgifter (jämförelse för SMC)",
        "added_at": "2026-10-28T18:20:00+00:00",
        "strategy_family": "trend-following-1d",
        "spec_version": "v3",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD"),
        "development_only": True,
        "rerun_of": "trend-following",
    },
    "mean-reversion": {
        "label": "Mean reversion v6 (1h)",
        "added_at": "2026-10-21T11:35:03+00:00",
        "strategy_family": "mean-reversion-60m",
        "spec_version": "v6",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 900,
        "symbols": ("BTC/USD", "ETH/USD", "XRP/USD", "DOGE/USD"),
    },
    # The owner's SHORT strategies (2026-10-25): SHORT simulation on Kraken
    # prices with OKX futures costs, funding not modelled
    # (scripts/run_futures_short_candidates.py).
    "futures-short-bearish-trend-4h": {
        "label": "SHORT · Bearish Trend Short v1 (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T16:00:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v2-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    "futures-short-bearish-trend-4h-v3": {
        "label": "SHORT · Bearish Trend Short v3, stopptak 2,3 ATR (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T17:00:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v3-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    # Owner's v1.1 (2026-10-25): v3 with loosened entry filters (ADX > 15,
    # no -DI > +DI, RSI 25-65, support >= 1.2 ATR); -nostructure is the
    # next step without the support filter. Stop, exits and risk are v3's.
    "futures-short-bearish-trend-4h-v1-1": {
        "label": "SHORT · Bearish Trend Short v1.1, lossade filter (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T19:00:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v4-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    "futures-short-bearish-trend-4h-v1-1-nostructure": {
        "label": "SHORT · Bearish Trend Short v1.1 utan strukturfilter (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T19:00:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v5-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    # v3 + 1d regime with RSI as a band (v6-4h 30-70, v7-4h 20-80): retired on
    # the owner's correction of 2026-10-26 (RSI is an overbought/oversold
    # signal, not a band). Retired, not deleted: the 30-70 version was
    # already tested, and the queue validates every stored entry against its
    # profile, so a deleted profile makes the whole queue unreadable (503 on
    # 7d7e459a). A retired profile is hidden from the picker and refuses new
    # tests; its stored tests stay readable.
    "futures-short-bearish-trend-4h-v3-regime": {
        "label": "SHORT · Bearish Trend Short v3 + 1d-regim, RSI 30–70 normal (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T01:52:21+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v6-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
        "retired": True,
    },
    "futures-short-bearish-trend-4h-v3-regime-aggressive": {
        "label": "SHORT · Bearish Trend Short v3 + 1d-regim, RSI 20–80 aggressiv (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T01:52:21+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v7-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
        "retired": True,
    },
    # Owner's choice 2026-10-26: shorts a bounce in a 1d downtrend once RSI(14)
    # is overbought, >= 70 normal or >= 80 aggressive. Blocks 1-4 only: the
    # family's holdout years were already seen.
    # Owner's choice B (2026-10-26): Bear Rally Short on daily candles, from
    # the VPS session's offline study; coin + BTC/USD daily downtrend, short a
    # rally rejected at EMA50, out above EMA20, 3 ATR stop. Blocks 1-4 only:
    # 2025-26 was seen while the idea was chosen.
    "futures-short-bear-rally-1d": {
        "label": "SHORT · Bear Rally Short: avvisad EMA50-rally i coin + BTC-nedtrend (1d) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T14:17:11+00:00",
        "strategy_family": "futures-short-bear-rally-1d",
        "spec_version": "bear-rally-v1-1d",
        "timeframe_minutes": 1440,
        "intelligence_poll_seconds": 86400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    "futures-short-bearish-pullback-4h-rsi70": {
        "label": "SHORT · Bearish Pullback Short, RSI ≥ 70 normal, 1d-regim (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T09:54:39+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v8-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    "futures-short-bearish-pullback-4h-rsi80": {
        "label": "SHORT · Bearish Pullback Short, RSI ≥ 80 aggressiv, 1d-regim (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T09:54:39+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v9-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    # Owner's diagnosis 2026-10-26: v8/v9 stay. v2 tightens the entry
    # (ADX > 25, volume_ratio_20 >= 1.2) and, on v10 and v12, waits for a
    # bearish closed candle. v11 is v10 without that confirmation. Blocks
    # 1-4 only: the family's holdout years were already seen.
    "futures-short-bearish-pullback-4h-v10-rsi70-adx25-vol-bearish": {
        "label": "SHORT · Bearish Pullback Short v2, RSI ≥ 70, ADX > 25, volym ≥ 1,2, bearish ljus, 1d-regim (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T13:20:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v10-4h-rsi70-adx25-vol-bearish",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    "futures-short-bearish-pullback-4h-v11-rsi70-adx25-vol": {
        "label": "SHORT · Bearish Pullback Short v2, RSI ≥ 70, ADX > 25, volym ≥ 1,2, 1d-regim (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T13:20:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v11-4h-rsi70-adx25-vol",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    "futures-short-bearish-pullback-4h-v12-rsi80-adx25-vol-bearish": {
        "label": "SHORT · Bearish Pullback Short v2, RSI ≥ 80, ADX > 25, volym ≥ 1,2, bearish ljus, 1d-regim (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T13:20:00+00:00",
        "strategy_family": "futures-short-bearish-trend",
        "spec_version": "v12-4h-rsi80-adx25-vol-bearish",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    # The 15m Overbought Fade profiles (v2-15m, v3-15m) were removed from the
    # picker on the owner's request (2026-10-26) after their tests were
    # deleted; the strategies stay in run_futures_short_candidates.STRATEGIES.
    "futures-short-overbought-fade-1h-v3": {
        "label": "SHORT · Overbought Fade Short v3, stopptak 1,8 ATR (1h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T17:00:00+00:00",
        "strategy_family": "futures-short-overbought-fade",
        "spec_version": "v3-1h",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    # Alternative 2 (owner, 2026-10-25): one 4h strategy with a LONG side
    # (Bullish Trend Long, mirror) and a SHORT side (Bearish Trend Short v3).
    "futures-trend-long-short-4h": {
        "label": "LONG + SHORT · Trend (4h): Bullish Trend Long + Bearish Trend Short v3 [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T17:00:00+00:00",
        "strategy_family": "futures-trend-long-short",
        "spec_version": "v1-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "both",
    },
    # Owner's two-sided multi-factor-trend-a-4h-health (2026-10-25): LONG and
    # SHORT alone first, then the two-sided candidate (close before flip).
    "futures-mft-health-long-4h": {
        "label": "LONG · MFT A 4h Health, futures-motor (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T21:00:00+00:00",
        "strategy_family": "mft-a-4h-health-long",
        "spec_version": "health-long-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "long",
        # LONG on the futures engine (Kraken prices, OKX costs), not SPOT.
        "engine": "futures",
    },
    "futures-mft-health-short-4h": {
        "label": "SHORT · MFT A 4h Health spegelvänd (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T21:00:00+00:00",
        "strategy_family": "mft-a-4h-health-short",
        "spec_version": "health-short-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
    # Owner's SHORT-only health for the downside (2026-10-26): v1's trend and
    # support rules + ADX(14) > 20, -DI > +DI and 1d close < 1d EMA200, no
    # RSI, swing stop capped at 2.3 ATR. Blocks 1-4 only: a variant of a
    # strategy whose holdout years were already seen.
    "futures-mft-health-short-4h-v2": {
        "label": "SHORT · MFT A 4h Health nedsida v2: ADX/−DI + 1d EMA200, stopptak 2,3 ATR (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-26T00:43:42+00:00",
        "strategy_family": "mft-a-4h-health-short",
        "spec_version": "health-short-v2-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
        "development_only": True,
    },
    "futures-mft-health-long-short-4h": {
        "label": "LONG + SHORT · MFT A 4h Health tvåsidig (4h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T21:00:00+00:00",
        "strategy_family": "mft-a-4h-health-long-short",
        "spec_version": "health-ls-4h",
        "timeframe_minutes": 240,
        "intelligence_poll_seconds": 14400,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "both",
    },
    "futures-short-overbought-fade-1h": {
        "label": "SHORT · Overbought Fade Short (1h) [Kraken-pris, OKX-avgift]",
        "added_at": "2026-10-25T16:00:00+00:00",
        "strategy_family": "futures-short-overbought-fade",
        "spec_version": "v2-1h",
        "timeframe_minutes": 60,
        "intelligence_poll_seconds": 3600,
        "symbols": ("BTC/USD", "ETH/USD"),
        "direction": "short",
    },
}


def profile_direction(key: Any) -> str:
    """"long" (every SPOT profile and Strategy Lab), "short" (the owner's SHORT
    strategies) or "both" (two-sided strategies); the latter two run on
    Kraken prices with OKX futures costs (scripts/run_futures_short_candidates.py)."""
    if not isinstance(key, str):
        return "long"
    return str((PROFILES.get(key) or {}).get("direction") or "long")


def is_short_profile(key: Any) -> bool:
    """A futures-engine profile: SHORT, two-sided (LONG + SHORT) or a LONG
    profile marked ``engine = "futures"``."""
    if isinstance(key, str) and (PROFILES.get(key) or {}).get("engine") == "futures":
        return True
    return profile_direction(key) in ("short", "both")


class ResearchProfileError(ValueError):
    """An entry does not match its profile, or no such step exists."""


LAB_PROFILE_PREFIX = "strategy-lab-"
_LAB_KEY = re.compile(r"^(strategy-lab-[0-9a-f]{12})-(v[1-9][0-9]{0,2}-([0-9]+)([mhd]))$")
_UNIT_MINUTES = {"m": 1, "h": 60, "d": 1440}


def is_lab_profile(key: Any) -> bool:
    return isinstance(key, str) and key.startswith(LAB_PROFILE_PREFIX)


def lab_poll_seconds(timeframe_minutes: int) -> int:
    """Decide on every closed candle up to 1h; at most hourly above (the
    rules still read closed 4h/1d candles only). Never below the 900 s
    runtime poll; a 5m strategy lowers its own research cadence instead."""
    return min(max(int(timeframe_minutes) * 60, 900), 3600)


def parse_lab_profile_key(key: str) -> dict[str, Any]:
    match = _LAB_KEY.match(str(key or ""))
    if not match:
        raise ResearchProfileError(f"unknown research profile {key!r}")
    minutes = int(match.group(3)) * _UNIT_MINUTES[match.group(4)]
    if timeframe_label(minutes) != f"{match.group(3)}{match.group(4)}":
        raise ResearchProfileError(f"unknown research profile {key!r}")
    return {
        "strategy_family": match.group(1),
        "spec_version": match.group(2),
        "timeframe_minutes": minutes,
        "intelligence_poll_seconds": lab_poll_seconds(minutes),
    }


# "Starta test" tests a strategy on these symbols together (operator
# decision 2026-10-24: both, never a choice), as far as the profile has them.
STANDARD_TEST_SYMBOLS = ("BTC/USD", "ETH/USD")


def lab_profile(proposal: dict[str, Any], built: dict[str, Any]) -> dict[str, Any]:
    """The profile of one built timeframe of a Strategy Lab proposal.

    Its symbols are the proposal's testable ones plus every standard symbol
    (BTC/USD and ETH/USD, operator decision 2026-10-25): the same frozen
    rules are tested on both, so a strategy proposed for one of them can
    still reach the BTC+ETH Challenger path. A standard symbol the build's
    data check found without data for this timeframe stays out; on an older
    build that never checked it, the robot's own data check skips the test
    with its reason instead of running it on missing candles.
    """
    key = built["profile_key"]
    parsed = parse_lab_profile_key(key)
    symbols = tuple(built.get("testable_symbols") or proposal.get("symbols") or ())
    missing = set(built.get("missing_data") or [])
    label = timeframe_label(parsed["timeframe_minutes"])
    symbols += tuple(
        s for s in STANDARD_TEST_SYMBOLS if s not in symbols and f"{s} {label}" not in missing
    )
    name = built.get("strategy_full_name")
    return {
        **parsed,
        "key": key,
        "label": f"{proposal['name']} ({timeframe_label(parsed['timeframe_minutes'])})"
        + (f" · {name}" if name else ""),
        "symbols": symbols,
        "source": "strategy_lab",
        "strategy_lab_proposal_id": str(proposal["id"]),
        "candidate_id": built.get("candidate_id"),
        "strategy_full_name": name,
        "strategy_number": built.get("strategy_number"),
        "version": (proposal.get("build") or {}).get("version"),
        # When the strategy was built (approve and build); None if not stored.
        "built_at": (proposal.get("build") or {}).get("built_at"),
        "missing_data": list(built.get("missing_data") or []),
    }


def get_profile(key: str, lab_profiles: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    if is_lab_profile(key):
        profile = (lab_profiles or {}).get(key)
        if profile is None:
            raise ResearchProfileError(
                f"Strategy Lab profile {key!r} is not built or not ready for test"
            )
        return profile
    try:
        return PROFILES[key]
    except KeyError as exc:
        raise ResearchProfileError(f"unknown research profile {key!r}") from exc


def is_retired_profile(key: Any) -> bool:
    """A fixed profile kept only so its stored tests stay readable: hidden
    from the picker, and no new test may be queued for it."""
    return isinstance(key, str) and bool((PROFILES.get(key) or {}).get("retired"))


def _refuse_retired(key: str) -> None:
    if is_retired_profile(key):
        raise ResearchProfileError(
            f"research profile {key!r} is retired: its tests stay readable, no new test"
        )


def get_step(step: Any, timeframe_minutes: Any = None) -> dict[str, Any]:
    steps = steps_for(timeframe_minutes)
    if isinstance(step, bool) or not isinstance(step, int) or not 0 <= step < len(steps):
        raise ResearchProfileError(f"unknown test step {step!r}")
    return dict(steps[step])


def has_next_step(step: int) -> bool:
    return step + 1 < len(TEST_STEPS)


def timeframe_label(minutes: int) -> str:
    if minutes % 1440 == 0:
        return f"{minutes // 1440}d"
    if minutes % 60 == 0:
        return f"{minutes // 60}h"
    return f"{minutes}m"


def describe_profiles(
    lab_profiles: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """The profiles as the Research Hub shows them (read-only): the fixed
    ones, then every built Strategy Lab strategy."""
    out = [
        {
            "key": key,
            "label": profile["label"],
            "source": "profile",
            "strategy_family": profile["strategy_family"],
            "spec_version": profile["spec_version"],
            "timeframe_minutes": profile["timeframe_minutes"],
            "timeframe": timeframe_label(profile["timeframe_minutes"]),
            "symbols": list(profile["symbols"]),
            "steps": [dict(step) for step in TEST_STEPS],
            "validation_model": BLOCK_MODEL,
            "blocks": [dict(b) for b in blocks_for(profile["timeframe_minutes"])],
            # Fixed profiles live in code: when the profile was added
            # (its first commit, UTC), shown like a lab strategy's build time.
            "built_at": profile.get("added_at"),
            # "short": the owner's SHORT strategies on Kraken prices with OKX
            # futures costs (benchmarks are on the same side).
            "direction": profile.get("direction", "long"),
        }
        for key, profile in PROFILES.items()
        if not profile.get("retired")
    ]
    for key, profile in (lab_profiles or {}).items():
        steps = [dict(step) for step in steps_for(profile["timeframe_minutes"])]
        steps[-1]["holdout"] = True
        out.append(
            {
                "key": key,
                "label": profile["label"],
                "source": "strategy_lab",
                "strategy_family": profile["strategy_family"],
                "spec_version": profile["spec_version"],
                "timeframe_minutes": profile["timeframe_minutes"],
                "timeframe": timeframe_label(profile["timeframe_minutes"]),
                "symbols": list(profile["symbols"]),
                "steps": steps,
                "validation_model": BLOCK_MODEL,
                "blocks": [dict(b) for b in blocks_for(profile["timeframe_minutes"])],
                "strategy_lab_proposal_id": profile.get("strategy_lab_proposal_id"),
                "candidate_id": profile.get("candidate_id"),
                "strategy_full_name": profile.get("strategy_full_name"),
                "version": profile.get("version"),
                "built_at": profile.get("built_at"),
                "missing_data": profile.get("missing_data") or [],
            }
        )
    return out


def validate_profile_entry(entry: dict[str, Any]) -> None:
    """Fail closed unless a profile entry is exactly what its profile and
    step allow: lineage, spec, period, cadence and symbols. A Strategy Lab
    entry is checked against its key (family, spec, timeframe, cadence);
    its symbols against the stored build when it is added and run."""
    if is_lab_profile(entry.get("profile")):
        profile = parse_lab_profile_key(entry["profile"])
    else:
        profile = get_profile(entry.get("profile"))
    if is_batch_entry(entry):
        _validate_block_entry(entry, profile)
    else:
        if entry.get("validation_model") is not None:
            raise ResearchProfileError(
                f"entry {entry.get('id')}: unknown validation_model "
                f"{entry.get('validation_model')!r}"
            )
        _validate_step_entry(entry, profile)
    if "symbols" not in profile:
        return
    outside = sorted(set(entry.get("symbols") or []) - set(profile["symbols"]))
    if outside:
        raise ResearchProfileError(
            f"entry {entry.get('id')}: symbols {', '.join(outside)} are not in "
            f"profile {entry['profile']}"
        )


def _is_archived_4h_a_holdout(entry: dict[str, Any]) -> bool:
    """Accept only the completed, pre-policy 4h A BTC holdout as history.

    The operator had already finished this one block before the 4h profile
    became development-only. It must remain readable in the persisted queue.
    A new, pending, retried, or post-policy block-5 entry is never allowed.
    """
    legacy_id = "multi-factor-trend-a-4h-btc-usd-g0-b5"
    legacy_batch = "multi-factor-trend-a-4h-btc-usd-g0"
    if (
        entry.get("profile") != "multi-factor-trend-a-4h"
        or entry.get("id") != legacy_id
        or entry.get("batch_id") != legacy_batch
        or entry.get("lineage_root") != legacy_batch
        or entry.get("symbols") != ["BTC/USD"]
        or entry.get("generation") != 0
        or entry.get("status") != "completed"
    ):
        return False
    try:
        added_at = datetime.fromisoformat(str(entry["added_at"]).replace("Z", "+00:00"))
        finished_at = datetime.fromisoformat(str(entry["finished_at"]).replace("Z", "+00:00"))
    except (KeyError, ValueError, TypeError):
        return False
    cutoff = datetime(2026, 10, 23, tzinfo=timezone.utc)
    return (
        added_at.tzinfo is not None
        and finished_at.tzinfo is not None
        and added_at <= finished_at <= cutoff
    )


def _validate_block_entry(entry: dict[str, Any], profile: dict[str, Any]) -> None:
    entry_id = entry.get("id")
    timeframe = profile.get("timeframe_minutes")
    block = get_block(entry.get("block"), timeframe)
    if (profile.get("development_only") and block["kind"] == HOLDOUT_KIND
            and not _is_archived_4h_a_holdout(entry)):
        raise ResearchProfileError(
            f"entry {entry_id}: profile {entry['profile']} forbids reused holdout"
        )
    generation = entry.get("generation")
    if isinstance(generation, bool) or not isinstance(generation, int) or generation < 0:
        raise ResearchProfileError(f"entry {entry_id}: generation must be an integer >= 0")
    for key in ("batch_id", "lineage_root"):
        if not isinstance(entry.get(key), str) or not entry[key]:
            raise ResearchProfileError(f"entry {entry_id}: {key} is required")
    if generation > 0:
        if block["kind"] == HOLDOUT_KIND:
            # Generation 1+ never touches the holdout (holdout protection).
            raise ResearchProfileError(
                f"entry {entry_id}: generation {generation} may not run the holdout block"
            )
        if not entry.get("parent_batch_id") or not entry.get("parameter_overrides"):
            raise ResearchProfileError(
                f"entry {entry_id}: generation {generation} needs parent_batch_id "
                "and parameter_overrides"
            )
    elif entry.get("parent_batch_id") or entry.get("parameter_overrides"):
        raise ResearchProfileError(
            f"entry {entry_id}: generation 0 is the unchanged original strategy"
        )
    expected = {
        "strategy_family": profile["strategy_family"],
        "spec_version": profile["spec_version"],
        "step": block["block"] - 1,
        "test_period": {"start": block["start"], "end": block["end"]},
        "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
        "walk_forward": block_walk_forward(timeframe),
    }
    for key, value in expected.items():
        if entry.get(key) != value:
            raise ResearchProfileError(
                f"entry {entry_id}: {key} {entry.get(key)!r} does not match "
                f"profile {entry['profile']} block {block['block']} ({value!r})"
            )


def _validate_step_entry(entry: dict[str, Any], profile: dict[str, Any]) -> None:
    step = get_step(entry.get("step"), profile.get("timeframe_minutes"))
    entry_id = entry.get("id")
    expected = {
        "strategy_family": profile["strategy_family"],
        "spec_version": profile["spec_version"],
        "test_period": {"start": step["start"], "end": step["end"]},
        "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
        "walk_forward": walk_forward_for(profile.get("timeframe_minutes")),
    }
    for key, value in expected.items():
        if entry.get(key) != value:
            raise ResearchProfileError(
                f"entry {entry_id}: {key} {entry.get(key)!r} does not match "
                f"profile {entry['profile']} step {step['step']} ({value!r})"
            )


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def unique_entry_id(base: str, existing: set[str]) -> str:
    base = base[:72]
    if base not in existing:
        return base
    for n in range(2, 1000):
        candidate = f"{base}-{n}"
        if candidate not in existing:
            return candidate
    raise ResearchProfileError(f"no free queue entry id for {base}")


def profile_entry(
    key: str,
    *,
    symbol: str,
    step: int = 0,
    existing_ids: set[str],
    parameter_overrides: dict[str, Any] | None = None,
    parent_id: str | None = None,
    proposal_id: str | None = None,
    lab_profiles: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """A pending queue entry for one profile, symbol and step."""
    _refuse_retired(key)
    profile = get_profile(key, lab_profiles)
    period = get_step(step, profile.get("timeframe_minutes"))
    if symbol not in profile["symbols"]:
        raise ResearchProfileError(f"symbol {symbol!r} is not in profile {key}")
    suffix = "" if not parameter_overrides else "-ai"
    entry = {
        "id": unique_entry_id(f"{key}-{_slug(symbol)}-s{step}{suffix}", existing_ids),
        "profile": key,
        "profiles_version": PROFILES_VERSION,
        "step": step,
        "strategy_family": profile["strategy_family"],
        "spec_version": profile["spec_version"],
        "test_period": {"start": period["start"], "end": period["end"]},
        "symbols": [symbol],
        "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
        "status": "pending",
    }
    windows = walk_forward_for(profile.get("timeframe_minutes"))
    if windows:
        entry["walk_forward"] = windows
    if is_lab_profile(key):
        entry["profile_label"] = profile["label"]
        entry["strategy_lab_proposal_id"] = profile.get("strategy_lab_proposal_id")
        if profile.get("candidate_id"):
            entry["candidate_id"] = profile["candidate_id"]
    if parameter_overrides:
        entry["parameter_overrides"] = dict(parameter_overrides)
    if parent_id:
        entry["parent_id"] = parent_id
    if proposal_id:
        entry["proposal_id"] = proposal_id
    validate_profile_entry(entry)
    return entry


def _lab_parent_profile(parent: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """A lab entry's own profile, rebuilt from the entry (its key, label and
    symbols were checked against the build when it was added)."""
    key = parent["profile"]
    return {
        key: {
            **parse_lab_profile_key(key),
            "label": parent.get("profile_label") or parent["strategy_family"],
            "symbols": tuple(parent["symbols"]),
            "strategy_lab_proposal_id": parent.get("strategy_lab_proposal_id"),
            "candidate_id": parent.get("candidate_id"),
        }
    }


def next_step_entry(
    parent: dict[str, Any],
    *,
    parameter_overrides: dict[str, Any] | None,
    proposal_id: str | None,
    existing_ids: set[str],
) -> dict[str, Any]:
    """The parent's profile and symbols on the next step: the rerun of an
    approved proposal (with its change), or for a Strategy Lab strategy the
    unchanged frozen spec on the next, unseen period."""
    step = int(parent["step"])
    if not has_next_step(step):
        raise ResearchProfileError(
            f"entry {parent['id']} is on the last step ({step}); there is no "
            "unused period left for a rerun"
        )
    symbols = list(parent["symbols"])
    entry = profile_entry(
        parent["profile"],
        symbol=symbols[0],
        step=step + 1,
        existing_ids=existing_ids,
        parameter_overrides=parameter_overrides,
        parent_id=parent["id"],
        proposal_id=proposal_id,
        lab_profiles=_lab_parent_profile(parent) if is_lab_profile(parent["profile"]) else None,
    )
    entry["symbols"] = symbols
    validate_profile_entry(entry)
    return entry


def validation_batch_entries(
    key: str,
    *,
    symbol: str,
    existing_ids: set[str],
    generation: int = 0,
    parameter_overrides: dict[str, Any] | None = None,
    parent_batch: dict[str, Any] | None = None,
    proposal_id: str | None = None,
    lab_profiles: dict[str, dict[str, Any]] | None = None,
    include_holdout: bool = True,
) -> list[dict[str, Any]]:
    """The pending block entries of one validation batch, in block order.

    Generation 0 is the unchanged frozen strategy on every block, the
    holdout last. Generation 1+ (``parent_batch``: any block entry of the
    parent batch; ``parameter_overrides``: the cumulative approved changes)
    is a new frozen version on the development blocks only. Every entry of
    the batch carries the same family, spec, overrides, symbol and cadence,
    so the whole batch tests exactly one frozen version.
    """
    _refuse_retired(key)
    profile = get_profile(key, lab_profiles)
    if symbol not in profile["symbols"]:
        raise ResearchProfileError(f"symbol {symbol!r} is not in profile {key}")
    if generation < 0:
        raise ResearchProfileError("generation must be >= 0")
    if generation and (parent_batch is None or not parameter_overrides):
        raise ResearchProfileError("a later generation needs its parent batch and overrides")
    timeframe = profile.get("timeframe_minutes")
    full = generation == 0 and include_holdout and not profile.get("development_only")
    blocks = blocks_for(timeframe) if full else development_blocks(timeframe)
    ids = set(existing_ids)
    base = f"{key}-{_slug(symbol)}-g{generation}"[:66]
    batch_id = base
    n = 2
    while batch_id in ids or any(i.startswith(batch_id + "-b") for i in ids):
        batch_id = f"{base}-{n}"
        n += 1
        if n > 999:
            raise ResearchProfileError(f"no free batch id for {base}")
    root = batch_id if generation == 0 else str(parent_batch["lineage_root"])
    entries = []
    for block in blocks:
        entry: dict[str, Any] = {
            "id": f"{batch_id}-b{block['block']}",
            "profile": key,
            "profiles_version": PROFILES_VERSION,
            "validation_model": BLOCK_MODEL,
            "batch_id": batch_id,
            "block": block["block"],
            "step": block["block"] - 1,
            "generation": generation,
            "lineage_root": root,
            "strategy_family": profile["strategy_family"],
            "spec_version": profile["spec_version"],
            "test_period": {"start": block["start"], "end": block["end"]},
            "symbols": [symbol],
            "intelligence_poll_seconds": profile["intelligence_poll_seconds"],
            "walk_forward": block_walk_forward(timeframe),
            "status": "pending",
        }
        if is_lab_profile(key):
            entry["profile_label"] = profile["label"]
            entry["strategy_lab_proposal_id"] = profile.get("strategy_lab_proposal_id")
            if profile.get("candidate_id"):
                entry["candidate_id"] = profile["candidate_id"]
        if generation == 0 and not full:
            # The strategy chain already looked at the holdout once: a
            # second look would reuse it for selection.
            entry["holdout_skipped"] = "chain_already_saw_holdout"
        if generation:
            entry["parameter_overrides"] = dict(parameter_overrides or {})
            entry["parent_batch_id"] = parent_batch["batch_id"]
            if proposal_id:
                entry["proposal_id"] = proposal_id
        validate_profile_entry(entry)
        entries.append(entry)
    return entries


def batch_profile(entry: dict[str, Any]) -> dict[str, dict[str, Any]] | None:
    """A Strategy Lab block entry's own profile (rebuilt from the entry, as
    for a next step), or None for a fixed profile."""
    return _lab_parent_profile(entry) if is_lab_profile(entry.get("profile")) else None
