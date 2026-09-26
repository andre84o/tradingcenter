# TradingCenter architecture and roadmap

## Design principle

AI decides what it wants to do. Deterministic code decides what is mathematically true, what is permitted and what actually reaches the execution layer.

TradingCenter is intentionally split into three concerns:

1. **Research and intelligence** produce market opinions and candidate trade intents.
2. **Deterministic trading code** calculates indicators, position sizing, accounting and risk limits.
3. **Execution** is isolated behind an exchange adapter and can never bypass the Risk Guard.

## Runtime architecture

~~~text
                    Public market/news sources
                              |
                              v
                     Shared Intelligence
            Gemini / DeepSeek / Kimi / Claude / OpenAI
                              |
                              v
Kraken market data ---> Python Quant Engine
       |                      |
       |                      v
       +---------------> Market State
                              |
                              v
                    Agent-specific genome
              component + timeframe weighting
                              |
                              v
                         Trade intent
                              |
                              v
                         Risk Guard
                              |
                 +------------+------------+
                 |                         |
                 v                         v
             PAPER fill              LIVE adapter
             simulator               (future Kraken)
                 |                         |
                 +------------+------------+
                              |
                              v
                     Positions / trades
                              |
                              v
                        Agent ledger
                              |
                              v
                    Lifecycle / evolution
~~~

## Application layers

### Next.js / Vercel

The web application is the authenticated control and observability layer.

Responsibilities:

- Supabase Auth session handling;
- live colony dashboard;
- agent state, genealogy and lifecycle visibility;
- PnL and AI-cost reporting;
- quant/intelligence visibility;
- persisted backtest results.

The browser never receives Supabase service credentials or exchange secrets.

### Python / VPS

The VPS is the trusted trading runtime.

Responsibilities:

- Kraken market-data ingestion;
- deterministic Quant Engine;
- shared AI Intelligence worker;
- autonomous PAPER colony;
- deterministic Risk Guard;
- paper execution;
- lifecycle/reproduction;
- backtest engine;
- future live exchange adapter and reconciliation.

### Supabase

Supabase is the shared state and persistence layer.

Important tables include:

~~~text
agents
paper_accounts
paper_positions
trades
agent_decisions
agent_ledger
market_snapshots
market_candles
market_order_book_snapshots
historical_candles
quant_snapshots
intelligence_runs
intelligence_outputs
ai_usage
backtest_runs
~~~

RLS is enabled on trading tables. Trusted backend services use server-side credentials.

## Market data

The initial market-data provider is Kraken Spot.

Current research and PAPER symbols:

~~~text
BTC/USD
ETH/USD
~~~

Live workers maintain:

- ticker and 24-hour statistics;
- 1m / 5m / 15m / 60m OHLC state;
- order-book snapshots;
- spread and depth;
- deterministic order-book imbalance.

The Quant Engine calculates:

- RSI 14;
- MACD 12/26/9;
- ATR 14;
- rolling VWAP;
- momentum;
- volatility;
- support/resistance;
- order-book imbalance;
- a normalized score from -1 to 1.

Each genome applies its own weights to the four timeframes.

## Shared AI Intelligence

AI research is shared by the colony so agents do not pay to rediscover the same market state independently.

Current roles:

~~~text
Gemini
  fresh news discovery and source grounding

DeepSeek
  interpretation of deterministic quant measurements

Kimi
  macro and cross-asset synthesis

Claude
  independent critic and risk review

OpenAI
  chief-trader synthesis
~~~

The Intelligence cadence defaults to 15 minutes.

Gemini news research is cached longer than the core Intelligence cycle so fresh quant state can be re-evaluated without unnecessarily repeating expensive search work.

AI output is advisory. No AI provider can execute an order directly.

## Agent strategy

The initial colony contains five generation-0 lineages:

~~~text
momentum-day
balanced-day
news-reactive-day
conservative-day
macro-swing
~~~

Each genome controls:

- component weights for Quant / News / Macro / Chief;
- timeframe weights;
- entry and exit thresholds;
- minimum confidence;
- risk per trade;
- maximum position allocation;
- stop loss;
- take-profit risk/reward;
- maximum drawdown;
- cooldown;
- trading style.

Agents consume the same shared Intelligence run but can reach different decisions because their genomes weight the evidence differently.

## Risk and execution

Trade intent does not equal permission to trade.

The deterministic Risk Guard verifies:

- agent lifecycle status;
- net equity;
- confidence;
- drawdown;
- cooldown;
- risk budget;
- available cash;
- current position;
- maximum position size;
- stop-loss and take-profit constraints.

Risk-reducing exits can bypass entry restrictions that should not prevent a position from being closed.

Maximum holding time is deterministic:

~~~text
day   = 18 hours
swing = 72 hours
~~~

The current PAPER broker models long spot positions only.

## Accounting

An agent's lifecycle is based on net equity, not gross trading performance.

~~~text
net_equity =
  gross_equity
  - AI costs
  - exchange fees
  - funding fees
  - slippage costs
  - direct data costs
~~~

Lifecycle thresholds:

~~~text
death        <= 50% of birth capital
reproduction >= 300% of birth capital
~~~

A child is funded from the parent's available paper capital. Reproduction does not create artificial money.

Child genomes inherit the parent strategy with bounded deterministic mutation.

## Backtesting architecture

Backtesting uses the same deterministic Quant, Risk Guard and paper execution logic as the PAPER colony wherever historical inputs exist.

Historical candles are aligned by close time. A higher-timeframe candle is never visible before it has closed.

### FAITHFUL mode

"faithful" keeps the same Quant component weight used by the live genome.

Unavailable historical components remain neutral:

~~~text
News  = 0
Macro = 0
Chief = 0
~~~

This mode answers:

> What would this genome do if only the historically reconstructable Quant evidence were available?

It must not be treated as a full replay of the live AI strategy.

### RESEARCH mode

"research" normalizes the multi-timeframe Quant signal to study the deterministic Quant/timeframe genome independently.

This mode is for:

- threshold research;
- timeframe-weight research;
- trade-frequency analysis;
- risk-setting experiments;
- rejecting weak deterministic variants before PAPER testing.

It must not be presented as the performance of the full live strategy.

### Diagnostics

Backtest output includes:

- min/max/mean Quant score;
- min/max/mean strategy score;
- entry/exit threshold;
- entry/exit signal counts;
- closest gap to entry/exit threshold;
- fees;
- slippage;
- assumed AI cost;
- drawdown;
- wins/losses;
- evaluated steps.

This is deliberately more useful than merely reporting "0 trades" and then changing thresholds blindly.

## Historical research dataset

A separate public.historical_candles table keeps research archives isolated from live market data.

Current imported Kraken Q2 2026 data covers:

~~~text
2026-04-01 through 2026-06-30

BTC/USD: 1m / 5m / 15m / 60m
ETH/USD: 1m / 5m / 15m / 60m
~~~

The current archive contains roughly:

~~~text
BTC/USD 1m   130,969 rows
BTC/USD 5m    26,207 rows
BTC/USD 15m    8,736 rows
BTC/USD 60m    2,184 rows

ETH/USD 1m   130,240 rows
ETH/USD 5m    26,207 rows
ETH/USD 15m    8,736 rows
ETH/USD 60m    2,184 rows
~~~

Kraken OHLCVT archives do not contain historical order books or VWAP. Historical research therefore:

- explicitly reports that historical order-book data is unavailable;
- derives a marked VWAP proxy from OHLC data;
- never pretends unavailable historical AI context existed.

## Current status

### Completed

- authenticated Next.js dashboard;
- protected FastAPI backend;
- Kraken public market data;
- 1m / 5m / 15m / 60m Quant Engine;
- shared AI Intelligence pipeline;
- five autonomous PAPER agents;
- deterministic Risk Guard;
- paper fills, fees and slippage;
- stop-loss / take-profit / maximum-hold exits;
- AI-cost allocation;
- lifecycle death and reproduction;
- deterministic genome mutation;
- multi-timeframe backtesting;
- FAITHFUL and RESEARCH backtest modes;
- score diagnostics;
- separate historical research store;
- Kraken Q2 2026 BTC/USD + ETH/USD research history;
- persisted backtest results;
- live dashboard repository;
- automated backend test suite.

## Roadmap

### Phase 1: validate the deterministic strategy layer

Current work.

1. Run a 30-day momentum-day BTC/USD comparison in both FAITHFUL and RESEARCH modes.
2. Inspect score ranges, threshold gaps, trade frequency, drawdown, fees and AI-cost assumptions.
3. Backtest performance optimization is implemented: Quant is precomputed only at Intelligence evaluation points, repeated higher-timeframe snapshots are cached, prepared Quant data can be reused across modes, and long runs expose progress events.
4. Exact historical evaluation windows and per-trade audit output are implemented. Warm-up data is excluded from scored results, and every closed trade records its exit reason, holding time, fees, slippage and PnL.
5. The zero-AI-cost June audit showed that execution costs and weak trade timing both matter. Deterministic research tooling now compares frictionless/configured/stress execution costs, delayed signal exits and 15/30/60/120-minute post-entry returns without calling AI providers.
6. Entry-trajectory diagnostics and isolated research gates are implemented. The baseline is compared with rising-score, fresh-signal, 15m-confirmation and 60m-runup-guard hypotheses while keeping the production genome unchanged.
7. Use the experiment results to reject weak entry hypotheses. Do not combine or promote a gate until it remains useful across additional windows and symbols.
8. Only after the engine is trusted, run the full matrix:

~~~text
5 lineages
x 2 symbols
x 2 modes
= 20 comparable runs
~~~

9. Compare results across multiple market windows rather than tuning to one month.

No genome thresholds should be changed solely because one short backtest looks bad.

### Phase 2: backtest quality and research tooling

- extend the prepared Quant cache across full multi-lineage experiment batches;
- expand historical periods beyond Q2 2026;
- add regime segmentation such as trend / range / high-volatility periods;
- add benchmark comparisons;
- add richer aggregate trade-audit comparison views and experiment persistence;
- persist deterministic strategy experiments and parameter sweeps;
- add walk-forward validation instead of optimizing and testing on the same window;
- keep PAPER and RESEARCH metrics clearly separated.

### Phase 3: PAPER validation

Run the autonomous colony continuously on live data.

Measure:

- net equity;
- realized and unrealized PnL;
- trade count;
- win/loss distribution;
- drawdown;
- exchange fees;
- simulated slippage;
- AI cost per agent;
- cost per trade;
- cost per profitable trade;
- lifecycle/reproduction behavior.

PAPER behavior must be compared with deterministic backtest expectations, but differences caused by live News/Macro/Chief inputs must remain visible rather than being hidden.

### Phase 4: production hardening

Before real-money trading:

- worker health/status reporting;
- stale Intelligence-run recovery;
- failed agent-cycle retry;
- provider retry/resume policy;
- stronger login/rate-limit protection;
- database/RLS review;
- exchange reconciliation;
- emergency stop;
- maximum daily loss;
- maximum total exposure;
- duplicate-order protection;
- idempotent execution;
- persistent exchange-order IDs and fill reconciliation;
- operational alerts.

### Phase 5: Kraken LIVE adapter

Kraken Spot is the first planned live execution provider because TradingCenter already consumes Kraken market data.

LIVE implementation must add:

- private Kraken authentication;
- order submission;
- order status;
- fills;
- balances;
- reconciliation;
- startup recovery;
- emergency stop;
- strict permission checks;
- credentials without withdrawal permission.

The first live scope is:

~~~text
BTC/USD
ETH/USD
spot only
no leverage
no futures
~~~

LIVE remains disabled until PAPER validation and production hardening are complete.

### Phase 6: controlled live rollout

Real-money activation starts with deliberately small capital.

The rollout should increase exposure only after execution, reconciliation, risk controls and accounting have been proven under real fills.

The colony architecture should not assume that a profitable backtest implies safe live operation.

### Phase 7: future expansion

Only after the first exchange and strategy loop are stable:

- additional spot symbols;
- multi-exchange market data;
- optional second execution venue;
- exchange-specific fee/liquidity models;
- additional agent lineages;
- improved evolutionary selection;
- historical news/macro archives if reliable sources are available;
- richer portfolio-level risk allocation.

Multi-exchange complexity should not be added merely because another API exists.

## Security

- AI providers never receive exchange secrets.
- Frontend never receives exchange secrets.
- Exchange credentials live only in the VPS backend environment.
- Withdrawal permissions must be disabled.
- LIVE cannot be enabled from the dashboard.
- LIVE requires explicit backend configuration.
- Real orders must always pass the deterministic Risk Guard.
- Backtest/PAPER/LIVE data must remain distinguishable in storage and reporting.
