# Multi-factor trend research: three fixed Research Hub profiles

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
