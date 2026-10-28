# Multi-factor trend research: fixed profiles and isolated 4h experiments

Status: **code-only, unvalidated research hypotheses**. No VPS deployment,
Research Hub jobs, AI calls, backtests, PAPER/LIVE entries, or promotions are
created by this PR. The operator adds tests from the existing Research Hub
after the research services have been deployed and checked.

## Indicator additions (Python Quant, closed-candle and point-in-time)

- RSI(7/9/10/12) in addition to existing RSI(14). Wilder-style smoothing
  reuses the existing RSI(14) implementation's conventions.
- EMA(20) in addition to existing EMA(50)/EMA(200).
- +DI(14) and -DI(14), computed from the **same Wilder-smoothed TR/DM**
  as ADX(14); the established ADX values and Quant trading score are
  unchanged.
- `nearest_resistance_distance_atr`, the existing nearest confirmed
  resistance distance expressed in ATR(14) units on the **same closed
  timeframe**. Missing pivot/ATR/market structure yields `None` and a
  rejected entry, never synthetic resistance.
- `choppiness_14`, Choppiness Index(14): `100 * log10(sum of the last 14
  true ranges / (14-bar highest high - 14-bar lowest low)) / log10(14)`,
  0..100, on the same closed timeframe and from the same true range as
  ATR(14). First value on the 15th candle; a flat 14-bar range yields
  `None` (fails closed). Research only; not part of the Quant score.
- Existing `volume_ratio_20`, `adx_14`, `atr_14`, support/resistance
  and higher-timeframe EMA200 are reused.

Research-configured RSI: **1m 7, 5m 9, 15m 10, 30m 12, 1h 14, 4h 14**,
with an **80/20** overbought/oversold caution threshold on every interval.
30m is an explicitly synthesized research interval, not a new native
runtime data feed. No current PAPER entry logic receives this configuration.
The three frozen tests below use RSI(14) on 1h and `20 < RSI < 80`.

## Frozen research candidates (Kraken Spot BTC/USD, ETH/USD; LONG only)

Profiles are exposed by `research_test_profiles.PROFILES` in the existing
Research Hub API; runner is
`backend/scripts/run_multi_factor_trend_candidates.py`, version
`multi-factor-trend-candidates-v1`.

| Hub profile key | Candidate family | 1h entry checks |
| --- | --- | --- |
| `multi-factor-trend-a` | `multi-factor-trend-a-1h` | RSI(14) 20–80, close > EMA20 > EMA50, resistance room >=2.0 ATR |
| `multi-factor-trend-b` | `multi-factor-trend-b-1h` | RSI(14) 20–80, close > EMA20 > EMA50, ADX(14) >22, +DI>-DI, relative volume >=1.4 |
| `multi-factor-trend-c` | `multi-factor-trend-c-1h` | B plus resistance room >=2.5 ATR and warmed 4h close > EMA200 |

All candidates use the *same* 1h ATR stop (2.5 ATR), 1h trailing
(3.0 ATR, activated after +1R), 30-day maximum hold, one-percent
risk-per-trade and 50% research-only cash/position caps. No partial exit
or research quality score is used in execution. This deliberately
holds exit/sizing semantics constant for an entry-filter comparison;
further exit comparisons are separate experiments.

RSI 80/20 is a directional risk warning, *not a buying trigger*: a long
entry is only considered within the range and after the other hard gates.
Thresholds, win rates, and claimed returns are **not validated**.

Both EMA and DI comparisons use existing auto-implementable,
constant-free, declarative derived-expression adapters.
Resistance-in-ATR is calculated directly in Quant because the feature
DSL rejects derived expressions with arbitrary numeric constants.
Missing data/invalid warmup fails closed.

## How to start tests (operator action after verified deploy)

Use the existing Research Hub "Start test" for each of the six pairs:

- A: BTC/USD and ETH/USD
- B: BTC/USD and ETH/USD
- C: BTC/USD and ETH/USD

The Hub creates its normal five chronological validation blocks per
profile/symbol, with a locked holdout. Do not automatically submit these
jobs from a deployment, migration or import. No large backtest or
walk-forward is started by code installation. Prefer first running
`--help` or `plan` against the isolated research checkout and reviewing
the cost/history preflight before manually adding jobs.

The frozen candidates use `research_rule_spec_v1` and
`research_only=true`. The approved pipeline stays Replay →
purged walk-forward → regime safety → PAPER shadow → Champion, without
promotion as part of this change. Research results use the existing
PostgreSQL/checkpoint and Research Hub mechanisms.

## Known limitations

- These are **not independent** strategy-performance proofs. The variants
  share several correlated indicators; any comparative advantage can vanish
  out of sample.
- The A and C resistance gate depends on point-in-time confirmed pivots.
  When there is no qualified overhead resistance, both fail closed and may
  trade rarely.
- A/B/C do **not** implement an AI-generated score, custom blocked-trade
  counterfactual outcomes or partial-fill/scale-out policy. Existing
  persisted test/rejection evidence is reused; these are future, separate
  features if tests justify them.
- No new data import, queue insertion, env flag, database migration,
  PAPER strategy activation or change to other VPS projects is part of
  this feature.


## Multi-factor A: identical 4h timeframe port (v2)

The **separate** fixed profile `multi-factor-trend-a-4h` resolves to
`multi-factor-trend-a-4h` / `multi-factor-trend-candidates-v2`.
The existing `multi-factor-trend-a` 1h candidate, frozen v1 design and
fingerprint remain unchanged.

This is a **timeframe-only port**: closed 4h candles drive RSI(14), EMA20/50,
close > EMA20 > EMA50 and confirmed resistance distance >=2.0 times ATR(14).
4h ATR is also used for the existing 2.5x initial stop and 3.0x trailing
exit after +1R. Position sizing, risk limits, 30-day maximum holding period,
markets, fees and LONG-only spot research authority are unchanged.
The relative number of warm-up candles remains 240, now at 4h resolution.
Decisions occur once per closed 4h candle (14400 seconds).

The hub can display this 4h profile independently for BTC/USD and ETH/USD,
using the same chronological validation-block configuration. Installing
the code does not queue or start any test. No database migration, agent
change, PAPER/LIVE change or unrelated VPS action is required.

**Evidence caution:** this variation was requested after the original 1h
strategy's 2020–2026 results had been viewed, including its 2025–2026
holdout. A new 4h test over the same historical range is exploratory
comparison, **not a new independent holdout**. Independent confirmation
requires prospective data from after the variation was specified.

## Multi-factor A: isolated 4h follow-up experiments (v3, BTC/USD and ETH/USD)

The previously frozen 1h A v1 and the identical-timeframe-port 4h A v2
are **unchanged**. The new fixed profiles below copy the frozen 4h v2
candidate into new lineage, candidate ID, fingerprint and v3 spec, then
change **exactly one mechanism**. None inherit any trade/result as evidence.

| Hub profile key suffix after `multi-factor-trend-a-4h-` | Isolated change versus v2 |
| --- | --- |
| `adx` | 4h ADX(14) strictly greater than 25 and rising versus the previous **closed** bar |
| `partial` | Scale out 50% at +1.5R; original 3 ATR trail on the remainder |
| `trail` | 4h trail becomes 1.9 ATR (from 3.0); no scale-out |
| `time` | Force close after 24 × 4h bars (96h), replacing 30 days |
| `room` | Require resistance distance >=3.0 ATR (from >=2.0 ATR) |
| `stop` | Initial fixed stop becomes 2.2 ATR (from 2.5 ATR), **not** an entry-rejection cap |
| `health` | Close remaining position after two consecutive **closed** 4h candle closes below their respective EMA20 values |

The 4h baseline was proposed **after** the original historical holdout was
observed (2025-01-01 to 2026-06-30). Consequently, the 4h v2 baseline
and **every** v3 follow-up profile have `development_only=True`.
Research Hub queues only blocks 1–4 (2020–2024); block 5 is **not run again**
for these hypotheses. The already-completed BTC/USD v2 block-5 entry
`multi-factor-trend-a-4h-btc-usd-g0-b5` (added/finished on 2026-10-22)
remains **readable as historical evidence** under a narrowly scoped archival
exception: exactly that ID, batch, lineage, symbol, generation 0, completed
status and timestamps before 2026-10-23 00:00 UTC. This is not permission
to enqueue, retry or rerun the holdout; any pending, new or tampered block 5
still fails queue validation. An
independent holdout requires genuinely unseen future data. Results on
blocks 1–4 are exploratory and must not be sold as independent validation.

These profiles are limited to **Kraken Spot BTC/USD and ETH/USD LONG
research** (ETH/USD opened on 2026-10-24 by the operator's decision; until
then BTC/USD only), 4h
closed candles, a 14400-second decision cadence and the existing research
cost model (no new fees or slippage assumptions). No futures, SHORT,
PAPER/LIVE permission, promotion, agent change, or new VPS service is
introduced. No tests are enqueued by merge or deploy.

### Research Hub workflow

After an approved, verified backend research-service deployment, start
**one profile at a time** in Research Hub for BTC/USD or ETH/USD. Compare
each completed batch's blocks 1–4 to the frozen 4h v2 baseline **on the same
symbol** under identical historical windows and execution assumptions; an
ETH/USD experiment needs a completed ETH/USD batch of `multi-factor-trend-a-4h`
first, since it has nothing to be compared with otherwise. Use the existing replay,
purged walk-forward, regime safety, liquidity stress and checkpoint
reports. Only after individual effects are understood should a separately
frozen *combined* hypothesis be considered.

Measure trade count, positive/negative windows, costs and after-cost
net R per trade, 4h Transition-regime share (target <40% only when sample
size is meaningful), MFE/MAE and giveback by exit reason. The supplied
15%-of-gross net target is not a meaningful standalone robustness
gate: a strategy can still have negative expected performance and high
cost sensitivity. Preserve the existing promotion and evidence gates.

**Important distinctions:** the original A's stop is fixed at 2.5 ATR,
so a separate rule "reject stops >2.2 ATR" would reject **100% of its
trades**. The `stop` variant instead tests a fixed 2.2 ATR stop.
The partial exit is an independently supported research v2 scale-out.
Since 2026-10-26 (owner decision) PAPER can run the `partial` profile's
scale-out too, behind `PAPER_RESEARCH_PARTIAL_EXIT_ENABLED` (off by
default, migration 115; `docs/architecture.md`, "PAPER partial exit"; enabled in
production on 2026-10-26 at 17:26Z).
That only makes it runnable in PAPER; it grants no promotion, activation
or assignment by itself.
The `time` variant is a 96-hour *maximum holding period*, not
"exit only if the trail has not activated". The `health` exit is
rule-based and can close before the trail, consistent with
`exit_logic=any`. Neither ADX strength nor a target share of Transition
automatically proves an edge.

The proposed optional regime-classification hard block was **not** added:
it would need a verified point-in-time entry feature rather than a
retrospectively assigned risk-analysis label. Likewise, no
unsupported structure-stop cap was smuggled into the frozen ATR stop.

### Validation and operations

From `backend/`, targeted unit tests:
`python -m pytest -q tests/test_multi_factor_trend_candidates.py tests/test_research_validation_v2.py`.
Manual research preview: `python scripts/run_multi_factor_trend_candidates.py plan --spec v3 --only ADX`
in the isolated TradingCenter research checkout, with runtime preflight,
without `--apply`. `--spec v1`/`v2` remain supported. The Research Hub
API/robot discover v3 through the existing runner registry. A code merge
alone does not make a card appear on an already pinned VPS backend.

## multi_factor_trend_v1.1_4h (v4, BTC/USD and ETH/USD)

Operator-specified on 2026-10-24 as the successor of the 4h A (v2),
aimed at more trades (target 30–45 over the same blocks) at a low
drawdown. Research Hub profile `multi-factor-trend-v1-1-4h`, lineage
`multi-factor-trend-v1-1-4h`, label `V11`, spec
`multi-factor-trend-candidates-v4`, provenance
`strategy = "multi_factor_trend_v1.1_4h"`. It copies the frozen v2
candidate's risk sizing (1% risk per trade, 50% cash/position caps),
markets, cost model and LONG-only research authority; v1, v2 and v3 are
unchanged. Unlike v3 it changes several mechanisms at once, so it is
compared with v2 as a whole strategy and says nothing about any single
change.

Entry, all on closed 4h candles, all must hold:

| Group | Rule |
| --- | --- |
| Trend | EMA20 > EMA50 and close > EMA20 (`mft_ema_bullish_240`) |
| Strength | ADX(14) > 18, +DI > -DI, ADX higher than two closed bars earlier (`mft_adx_14_rising_2_240`) |
| Momentum | 40 < RSI(14) < 70 |
| Volume | `volume_ratio_20` >= 1.25 (volume / mean of the 20 previous candles) |
| Room | `nearest_resistance_distance_atr` >= 2.2 (confirmed pivot; missing level rejects) |
| Regime | `choppiness_14` < 61.8 and no close below its bar's EMA50 on the last three closed bars (`mft_close_not_below_ema50_3_240`) |

Stop: `structure-20-atr-research-v1` with `reference = low_20` (lowest
low of the last 20 closed 4h candles), buffer 0.35 ATR(14) and
`cap_distance_atr = 2.3`: stop = max(low_20 - 0.35 ATR, entry - 2.3 ATR),
i.e. the tighter one. A stop closer than 1.1 ATR rejects the entry
(`structure_stop_outside_atr_bounds`). The supplied formula wrote
`min(...)`, which as prices would always pick the wider stop and make the
1.1 ATR floor unreachable; the heading "structural + cap" was followed.

Exit (`research-exit-policy-v2`, `exit_logic = any`):

- 45% scale-out at +1.4R; the rest's stop moves to +0.2R (breakeven
  block, trigger 1.4R, offset 0.2R).
- 2.0 x 4h ATR trail from the highest high since entry, only upwards,
  active from +1.4R (the scale-out level).
- Close the rest after two consecutive closed 4h closes below EMA20
  (`mft_two_closes_below_ema20_240`, same expression as the v3 `health`
  variant).
- Maximum hold 30 closed 4h bars (7200 minutes, five days).
- Risk Guard sizing as v2; the replay holds at most one position per
  symbol.

Not implemented, deliberately: the 0–100 signal quality score and its
`score >= 65` BUY_CANDIDATE / HOLD split. It would be an execution gate,
and no existing score implementation matches "the same logic as before";
every hard rule decides and the replay keeps its normal rejection
evidence. "Swing high 15–40 bars" uses the existing confirmed-pivot
resistance and "swing low 12–20 bars" the 20-bar low, not new
look-back windows.

Holdout: v1.1 was specified after the 4h A's 2020–2026 results,
including the BTC/USD 2025–2026 holdout, were seen. The profile is
therefore `development_only`: the Research Hub queues blocks 1–4
(2020–2024) per symbol and refuses block 5. The requested criterion
"holdout not worse than -3%" cannot be evaluated honestly on that
period; it needs data from after 2026-10-24. Compare v1.1 with the 4h A
on blocks 1–4 under identical windows: trade count, net and Sharpe,
max drawdown, fees as a share of gross profit and the 4h Transition
share from the existing research risk analysis. Meeting the operator's
PAPER Shadow criteria (>= 28 trades, net > 12% over blocks 1–4, max DD
<= 4%, fees <= 25% of gross) does not itself promote anything; the
existing Challenger/Promotion gates still apply.

Start: after an approved, verified research-service deployment, select
`multi-factor-trend-v1-1-4h` in the Research Hub once for BTC/USD and
once for ETH/USD. Preview without `--apply`:
`python scripts/run_multi_factor_trend_candidates.py plan --spec v4`.

## multi_factor_trend_v1.2_4h (v5, BTC/USD and ETH/USD)

Operator-specified on 2026-10-24 as a loosening of v1.1, aimed at more
trades (purpose 15–35 over blocks 1–4) so the result can be compared
with the frozen 4h A (`multi-factor-trend-a-4h`, v2). Research Hub
profile `multi-factor-trend-v1-2-4h`, lineage
`multi-factor-trend-v1-2-4h`, label `V12`, spec
`multi-factor-trend-candidates-v5`, provenance
`strategy = "multi_factor_trend_v1.2_4h"`. It copies the frozen v2
candidate's risk sizing (1% risk per trade, 50% cash/position caps),
markets, cost model and LONG-only research authority. v1, v2, v3 and v4
are unchanged. There is no comparison field: `derived_from` records the
v1.1 parent (`multi-factor-trend-v1-1-4h`, spec v4). Compare with v2
by hand on the same blocks; `strategy_comparison.py` queues nothing.

Entry, all on closed 4h candles, all must hold:

| Group | Rule |
| --- | --- |
| Trend | EMA20 > EMA50 and close > EMA20 (`mft_ema_bullish_240`, `close_price`) |
| Strength | ADX(14) > 18 and +DI > -DI (`mft_plus_di_dominant_240`). No rising-ADX rule |
| Momentum | 40 < RSI(14) < 70 |
| Volume | `volume_ratio_20` >= 1.0 (volume / mean of the 20 previous candles) |
| Room | `nearest_resistance_distance_atr` >= 1.5 (confirmed pivot; missing level rejects) |
| Regime | No Choppiness filter and no three-bar EMA50 rule |

Stop: the same `structure-20-atr-research-v1` as v1.1. `reference = low_20`,
buffer 0.35 ATR(14), `cap_distance_atr = 2.3`: stop = max(low_20 − 0.35 ATR,
entry − 2.3 ATR). A stop closer than 1.1 ATR rejects the entry
(`structure_stop_outside_atr_bounds`). A stop farther than 2.3 ATR is
capped, not rejected. **Open question:** dropping `cap_distance_atr`
would make `max_distance_atr = 2.3` reject those entries instead, and
would change the fingerprint. This spec keeps v1.1's cap.

Exit (`research-exit-policy-v2`, `exit_rules = []`, `exit_logic = any`):

- 45% scale-out at +1.4R; the rest's stop moves to +0.2R.
- 2.0 x 4h ATR trail from the highest high since entry, only upwards,
  active from +1.4R.
- Maximum hold 30 closed 4h bars (7200 minutes, five days).
- Risk sizing as v2; the replay holds at most one position per symbol.
  There is no position-count field.
- **Open question:** v1.1's "two consecutive closes below EMA20" exit is
  not in the owner's rule list, so it is not in this spec. Adding
  `mft_two_closes_below_ema20_240` would be a new frozen spec.

Not implemented, deliberately: a 0–100 quality score, a numeric trade-count
gate, and any schema field naming the v2 comparison. 15–35 trades is the
reason for the looser gates, not an execution or promotion rule.

Holdout: v1.2 was specified after v1.1 and after the 4h A's 2020–2026
results, including the BTC/USD 2025–2026 holdout. The profile is a new
family, so `chain_saw_holdout` would not skip block 5 on its own. It is
therefore `development_only`: the Research Hub queues blocks 1–4
(2020–2024) per symbol and refuses block 5. An independent holdout needs
data from after 2026-10-24.

Start: after an approved, verified research-service deployment, select
`multi-factor-trend-v1-2-4h` and BTC/USD in the Research Hub (ETH/USD is
the same profile, queued separately). Preview without `--apply`:
`python scripts/run_multi_factor_trend_candidates.py plan --spec v5`.
`--spec v1` through `v4` stay supported. Installing the code queues nothing.

## Multi-factor A 4h trail with one SMC filter (v6, BTC/USD and ETH/USD)

Owner decision 2026-10-28: Smart Money Concepts only as a filter or a
confirmation on the indicators we use, never the engine
(`docs/architecture.md`, "SMC only as a filter"). Spec
`multi-factor-trend-candidates-v6` copies the unchanged 4h A `trail` (v3,
the strategy of Challenger #371) and appends exactly one SMC entry filter;
everything else (entry rules, 1.9 × 4h ATR trail, stop, sizing, max hold)
is the trail's. Development blocks only (specified after the 4h A holdout
had been seen).

| Hub profile | SMC filter added to the trail |
| --- | --- |
| `multi-factor-trend-a-4h-trail-smc-discount` | `in_premium = false` on 4h: the close is not above the equilibrium of the latest 4h swing range |
| `multi-factor-trend-a-4h-trail-smc-orderblock` | `bullish_order_block_age_bars ≤ 30` on 4h: a respected bullish order block at most 30 closed 4h bars old |

The runner's `--spec` choices come from `SPEC_VERSIONS` (`spec_choices`),
so a new frozen spec is accepted on the command line without a second list
(the hard-coded `v1`–`v5` list refused `--spec v6` and failed the first four
4h SMC blocks on 2026-10-28; `tests/test_smc_filter_variants.py` now runs
every runner's `--spec` for each of its frozen specs). The v6 candidates' builder then
sat after the script's `if __name__ == "__main__"` block, so a run as a
script (the Test-Robot's) failed with `NameError` although every import
saw it; it now stands above the block, and the same test file checks that
every script in `backend/scripts/` ends with its main block.

Its base for the comparison is the profile
`multi-factor-trend-a-4h-trail-okx-fees`: the same frozen trail (v3) on the
same development blocks and symbols under the current `FEE_MODEL`
(`okx-fees-v1`), because the trail's own test of 2026-10-24 ran under the
legacy fees (`docs/architecture.md`, "SMC only as a filter").
