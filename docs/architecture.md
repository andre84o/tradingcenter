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
historical_market_structure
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
- 1m / 5m / 15m / 60m trading OHLC state;
- 4h / 1d OHLC state for macro market structure;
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

Each genome applies its own trading weights to 1m/5m/15m/60m. The 4h/1d snapshots are kept outside those direct weights and provide broader support/resistance and breakout/breakdown context to shared Intelligence.

## Deterministic market structure

The Quant layer now derives reproducible support/resistance zones from closed OHLCV candles before AI analysis.

For each configured timeframe the engine:

- confirms local pivot highs/lows without using future candles beyond the current snapshot;
- clusters nearby pivots with an ATR-aware price tolerance;
- scores zone strength from repeated touches, post-touch reaction in ATR units, relative volume, recency and role reversal;
- exposes strong/moderate/weak labels plus nearest-level distance;
- stores structured support/resistance zones in `quant_snapshots`.

The legacy 20-candle extrema remain available, but they are no longer the only market-structure representation. Live analysis now calculates the same deterministic zone model on 4h and 1d candles, giving roughly 20 days and 120 days of structural context with the default 120-candle history. Those macro snapshots are advisory context and are not direct genome timeframe weights; structure-aware trading rules still require historical and out-of-sample validation.

Historical structure is also persisted separately in `public.historical_market_structure`. The cache stores absolute zone prices/widths, strength, touches, reaction/volume metadata and the structure algorithm version, but not `distance_pct`. Distances and support/resistance side must be rebased against the actual decision price when consumed. This keeps historical structure reusable and prevents stale timeframe-close distances from being treated as entry-price distances.


## Shared AI Intelligence

AI research is shared by the colony so agents do not pay to rediscover the same market state independently.

Current roles:

~~~text
Gemini
  optional event/news classification and interpretation
  Google Search discovery currently disabled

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

Gemini Google Search discovery is currently disabled with NEWS_RESEARCH_ENABLED=false. When disabled, the Intelligence worker does not perform a Gemini news call or read the news cache; downstream analysis receives neutral news context instead.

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

The live/PAPER pipeline also maintains 4h and 1d macro-structure snapshots. Historical 240m/1440m Kraken candles for BTC/USD and ETH/USD have already been imported across Q1 + Q2 2026. Each symbol currently has 1,086 four-hour candles and 181 daily candles available for macro-structure research.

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
- 1m / 5m / 15m / 60m trading Quant Engine plus 4h / 1d macro-structure snapshots;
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
- exact 30-day evaluation windows and warm-up isolation;
- prepared Quant snapshot caching and progress reporting;
- per-trade audit records and exit-reason summaries;
- deterministic execution-cost scenarios;
- delayed signal-exit counterfactual analysis;
- entry-quality and pre-entry trajectory analysis;
- isolated research-only entry gates;
- deterministic 24-variant run-up parameter sweep across configurable symbols/months and two execution-cost models;
- gated-entry winner/loser indicator profiling across Quant, RSI, normalized MACD, ATR, momentum, VWAP distance, volatility and support/resistance location;
- out-of-sample directional hypothesis validation that compares Q1 winner/loser feature direction with the Q2 exploratory profile without threshold fitting;
- score diagnostics;
- separate historical research store;
- Kraken Q2 2026 BTC/USD + ETH/USD research history;
- persisted backtest results;
- live dashboard repository;
- deterministic support/resistance zone detection with strength scoring, 4h/1d macro structure and multi-timeframe AI context;
- automated backend test suite with a current target of **128 passing tests**.

### Latest entry-research status

The corrected Q2 baseline for the current research entry hypothesis (120m/0.25% run-up + strong support on 15m/60m + positive 15m MACD histogram) produced 18 completed trades, 4 winners, mean return about -0.236% and mean drawdown about 0.642% across six BTC/USD + ETH/USD symbol/month windows.

Exit-only experiments did not establish a profitable edge. Structure stops reduced drawdown but all six structure trades lost; fixed targets at 0.5R/0.75R/1R/1.5R were not better than the baseline overall; ATR stop buffers also produced zero winners in the surviving six-trade sample.

The current research focus is therefore entry location. Across 22 qualifying Q2 signal candidates, 16 structure plans failed with invalid_structure_target, meaning the buffered resistance target was already at/below entry. Winner/loser feature profiling also showed more local room to resistance and lower local range position among winners. The next frozen discovery set tests only local resistance room (0.05%/0.10%/0.15%) plus one ROOM_BOUNCE composite. These remain research-only and cannot change PAPER.
## Roadmap

### Phase 1: validate the deterministic strategy layer

Current work.

Completed in this phase:

1. 30-day BTC/USD momentum-day validation runs execute on an exact 2,880-step 15-minute cadence.
2. Quant snapshot preparation is cached and reused so long historical runs no longer recompute every timeframe on every 1-minute candle.
3. Per-trade audit data exposes entry/exit timestamps, strategy/Quant/timeframe scores, exit reason, holding time, fees, slippage and PnL.
4. AI-cost assumptions can be isolated from trading performance. Historical research scripts make zero provider calls.
5. Execution-cost scenarios show that trading friction materially worsens the current momentum strategy, but frictionless performance is still negative.
6. Signal-exit delay analysis shows that a 15-minute delay is mildly helpful in the June sample, while 60/120-minute delays are not.
7. Entry-quality diagnostics show weak post-entry price behavior, making entry timing the current research focus.
8. Research-only entry gates have been implemented without changing the production genome.
9. A strong-support-near filter survived the February/March Q1 check as a loss-reduction filter, although the surviving sample remained too small and still negative overall.
10. Q2 confirmation discovery found that only positive 15m MACD histogram changed the strong-support results; it improved loss/drawdown modestly but did not create a profitable edge.
11. Live/PAPER now maintains separate 4h/1d market-structure snapshots for major support/resistance context without adding those timeframes to the current trading-score weights.

Latest June BTC/USD momentum-day FAITHFUL result:

~~~text
baseline PAPER costs       -9.1824%   27 trades   2 wins / 25 losses
frictionless               -3.5000%   27 trades   7 wins / 20 losses
80 bps fee stress          -13.9631%  27 trades   1 win  / 26 losses
60m run-up <= 1% gate      -4.8408%   18 trades   2 wins / 16 losses
~~~

The rising-score, fresh-signal-30m and 15m-confirmation gates rejected zero entries in that sample. The 60m run-up guard rejected 18 candidate entry evaluations and removed nine completed losing trades without removing either winner, so it is the only current entry hypothesis worth broader validation.

Latest six-window sweep result:

~~~text
120m / 0.25%   mean -1.3783%   positive 1/6   mean DD 1.7121%   42 trades
90m  / 0.25%   mean -1.6087%   positive 1/6   mean DD 1.9116%   47 trades
60m  / 0.25%   mean -2.8318%   positive 0/6   mean DD 2.9795%   63 trades
30m  / 0.25%   mean -3.4755%   positive 0/6   mean DD 3.8468%   91 trades
~~~

The 120m / 0.25% gate is the strongest current damage-control hypothesis, but it is not profitable across the validation matrix and must not be promoted to PAPER as-is.

Q2 gated-entry profile:

~~~text
42 trades total
5 winners
37 losers

Strongest exploratory separators included:
- lower 5m and 15m range position for winners;
- more remaining distance to resistance on 5m/15m;
- stronger immediate 1m RSI/Quant state;
- less overheated 60m RSI/MACD/momentum.
~~~

These findings are discovery-only because they were measured on the same Q2 windows used to inspect the gate.

Immediate next work:

1. Finish the locked February/March 2026 Q1 out-of-sample validation of BASELINE versus ROOM_0.05pct. Do not retune the threshold or validation months after seeing the result.
2. After that result is recorded, build a **separate trend-pullback lineage** rather than continuing to patch momentum-day. The intended information hierarchy is: 4h/1d trend permission; 15m/60m pullback-to-support; 5m/15m room-to-resistance; 1m/5m bounce confirmation.
3. Expand historical coverage across multiple bull/bear/range/volatility regimes and add buy-and-hold plus simple deterministic benchmarks. Move toward walk-forward validation with enough observations to distinguish signal from noise.
4. Put LLM trading influence into shadow/evaluation mode before increasing its weight. Persist the existing DeepSeek/Kimi/Claude/Chief outputs, measure forward returns and actual ai_usage cost, and require demonstrated predictive value before any LLM component receives material trading weight. Event-risk veto/advisory use is preferred while directional value is unproven.
5. After a deterministic pullback baseline exists, add orthogonal derivatives/microstructure data such as funding, open interest, basis and liquidation activity using sources that can be reproduced historically and live.
6. Delay LightGBM/XGBoost meta-labeling and large offline genome evolution until the system has hundreds/thousands of labeled candidate entries. Use purged walk-forward validation and net performance after costs. ML should first decide whether to accept a deterministic candidate, not replace the strategy with an opaque end-to-end model.
7. Revisit maker/limit execution only with a realistic fill model. Measure actual Kraken fees rather than permanently assuming the current 40 bps PAPER fee.
8. Add hard AI hourly/daily spend limits and a provider-spend kill switch before long unattended PAPER evaluation.

The current out-of-sample entry validation remains deliberately locked to February + March 2026 and the Q2-discovered ROOM_0.05pct rule:

~~~bash
nice -n 10 python scripts/validate_room_005_q1_oos.py
~~~

This validator intentionally loads only 1m/5m/15m/60m. The frozen baseline and ROOM_0.05pct entry gate do not consume 240m/1440m, and momentum-day has no macro trading weights. Q1 is a validation surface, not a continuation of Q2 parameter search.

Research guardrails:

- PAPER remains unchanged until an independently validated deterministic rule exists.
- Exit/ATR tuning remains frozen while entry-family research is unresolved.
- Gemini Google Search/news discovery remains disabled during deterministic strategy research.
- Historical backtests remain provider-free.
- The current 18 completed Q2 trades are sufficient for diagnosis/hypothesis generation, not for ML training or proof of edge.

FAITHFUL-mode interpretation warning:

~~~text
momentum-day can cross its current entry threshold from Quant alone.
balanced-day, news-reactive-day, conservative-day and macro-swing cannot.
~~~

This follows from the current component weights and thresholds. In FAITHFUL mode News/Macro/Chief stay neutral rather than renormalizing Quant. Therefore a zero-trade FAITHFUL run for those four lineages is expected by construction and is not a meaningful verdict on their full PAPER strategy.

After the entry hypothesis has been validated, run the broader comparison matrix with this caveat explicitly reflected in reporting.

No genome thresholds should be changed solely because one short backtest looks bad.

### Planned strategy family: trend-pullback

This is a new lineage, not a renamed momentum-day genome.

Proposed deterministic hierarchy:

~~~text
4h / 1d
  higher-timeframe trend permission
        ↓
15m / 60m
  pullback into strong support
        ↓
5m / 15m
  sufficient room to resistance
        ↓
1m / 5m
  bounce / reversal confirmation
        ↓
candidate BUY
~~~

Because the initial execution scope is long spot only, the family should be allowed to stay fully out of the market when higher-timeframe structure is bearish. The first version must remain simple enough to backtest deterministically before derivatives data, LLM vetoes or ML meta-labeling are added.

### Phase 2: backtest quality and research tooling

- persist run-up sweep experiment results in Supabase after the cross-window output format is validated;
- prepared Quant data is reusable across monthly windows and persisted to a fingerprinted local disk cache; the entry-failure and structure-risk diagnostics both reuse it; extend the same cache pattern only where future research scripts still recompute Quant unnecessarily;
- expand historical periods well beyond Q1/Q2 2026 and cover materially different bull, bear, range and volatility regimes;
- add benchmark comparisons such as buy-and-hold and simple deterministic baselines;
- add walk-forward validation and explicit purging/embargo rules before any ML stage;
- keep correlated symbols/regimes from being counted as independent evidence;
- add richer aggregate trade-audit comparison views and experiment persistence;
- persist forward-return labels for signal/LLM shadow evaluation;
- add actual AI-cost reporting from ai_usage beside trading-equity results;
- add funding/open-interest/basis/liquidation history only after the deterministic trend-pullback baseline is measurable;
- later add triple-barrier/meta-label datasets for LightGBM/XGBoost only when sample size is adequate;
- separate trading-equity performance from operating-cost-adjusted economic performance in reports;
- keep PAPER, FAITHFUL and RESEARCH metrics clearly separated.

### Phase 3: PAPER validation

Run the autonomous colony continuously on live data only after the deterministic strategy experiments are understood.

Before unattended PAPER operation, add a hard AI spend budget with at least hourly/daily limits and an automatic stop for new Intelligence provider calls when the configured budget is exhausted. Backtests must remain provider-free.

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
- hard AI provider-spend kill switch;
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
- private order/fill streaming where appropriate;
- balances;
- persistent exchange order IDs;
- idempotent submission and duplicate-order protection;
- reconciliation against exchange balances/orders/fills;
- startup recovery;
- emergency stop;
- maximum daily loss and total-exposure enforcement;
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
