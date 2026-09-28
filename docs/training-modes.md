# Training and execution modes

TradingCenter has three execution modes plus two historical backtest semantics. The distinction matters because the project deliberately refuses to pretend that unavailable historical AI context existed.

## BACKTEST

BACKTEST replays historical market data through deterministic Quant, Risk Guard and paper execution logic.

Historical research scripts:

- read stored candle history;
- calculate Quant snapshots locally;
- reuse prepared snapshots across experiments;
- simulate fees, slippage and optional AI accounting cost;
- **do not call Gemini, DeepSeek, Kimi, Claude or OpenAI**.

The CLI historical runner defaults simulated AI cost to zero. The protected API still accepts `assumed_ai_cost_per_15m_usd`; that field changes accounting behavior only and does not trigger provider calls.

Backtest results are not proof of future profitability.

### FAITHFUL

FAITHFUL keeps the live genome's component weights while unavailable historical components remain neutral:

~~~text
News  = 0
Macro = 0
Chief = 0
~~~

This answers:

> What would this genome do if only historically reconstructable Quant evidence were available while preserving its live component weighting?

It is not a replay of the full PAPER strategy.

With the current seed genomes, only `momentum-day` can theoretically reach its entry threshold from Quant alone. The other four seed lineages can therefore produce zero-entry FAITHFUL runs by construction.

### RESEARCH

RESEARCH normalizes the multi-timeframe Quant signal and is intended for deterministic strategy experiments:

- timeframe weighting;
- entry/exit research;
- execution-cost sensitivity;
- trade-frequency analysis;
- entry-gate experiments;
- parameter sweeps;
- walk-forward validation.

RESEARCH results must not be described as full AI-agent performance.

### Current historical limitations

The research store contains BTC/USD and ETH/USD trading timeframes for Q1/Q2 2026 plus imported 240m/1440m macro history for Q1/Q2. The frozen February/March Q1 ROOM_0.05pct validator intentionally uses only 1m/5m/15m/60m, because the baseline entry logic and room gate use only those timeframes and momentum-day has no 240m/1440m trading weights. This keeps February valid without inventing a dependency on unavailable pre-2026 macro candles.

Historical Kraken OHLCVT does not provide the live order-book snapshots or historical AI outputs used by PAPER. Historical research therefore:

- uses order-book imbalance = 0;
- uses the marked OHLC-derived VWAP proxy;
- does not reconstruct old News/Macro/Chief outputs;
- is currently bounded to the imported research history.

## PAPER

PAPER is the default operational mode.

Agents receive live market data, live Quant state and the latest shared AI Intelligence run. Orders are simulated using the current paper fee/slippage configuration.

Current PAPER implementation includes:

- five seed lineages;
- shared Intelligence rather than per-agent duplicate AI research;
- provider retry handling and JSON validation;
- Gemini news caching;
- AI token/cost recording;
- equal allocation of shared Intelligence cost across active agents per run;
- deterministic Risk Guard;
- long-spot paper positions;
- stop-loss, take-profit and maximum-holding exits;
- agent death/reproduction lifecycle;
- persisted decisions, risk evaluations, fills, accounts and positions.

AI API usage in PAPER is a real external cost even though the orders are simulated.

### PAPER cost-control gap

Shared Intelligence and caching reduce cost, but the repository does **not** yet contain a hard hourly/daily AI spend cap or automatic provider-call shutdown.

Before long unattended PAPER sessions, implement:

1. configurable hourly and daily spend budgets;
2. a deterministic pre-call budget check;
3. automatic refusal of new provider calls after the cap is reached;
4. clear logging/dashboard state showing that Intelligence is paused for budget;
5. manual reset/override only from trusted backend configuration.

## LIVE

LIVE is not implemented.

The backend reports:

~~~text
live_execution_implemented = false
~~~

Configuration already prevents accidental LIVE startup unless explicit backend flags are set, but there is no real exchange-order adapter yet.

LIVE must not be enabled until the project has:

- private Kraken authentication;
- real order submission/status/fill handling;
- persistent exchange IDs;
- idempotent order submission;
- balance/order/fill reconciliation;
- startup recovery;
- emergency stop;
- maximum daily loss;
- maximum colony exposure;
- operational alerts;
- credentials with withdrawals disabled;
- controlled small-capital rollout.

The first planned LIVE scope remains:

~~~text
BTC/USD
ETH/USD
spot only
no leverage
no futures
~~~

## Position duration

The system is designed for day and short swing trading.

Default limits:

- day: 1,080 minutes / 18 hours;
- swing: 4,320 minutes / 72 hours.

A time exit is deterministic and independent of the AI's opinion. Once the maximum holding time is reached, the position becomes eligible for forced closure by the risk/execution layer.

## Current broker limitations

The paper broker models long spot positions only:

- BUY opens or increases a long position;
- SELL reduces an existing long position;
- CLOSE closes the full long position;
- HOLD performs no trade.

Short selling, leverage, futures and derivatives must be implemented as explicit exchange capabilities later rather than being faked into the current spot model.

## Promotion rule

A research rule should move toward PAPER only after it survives multiple independent historical windows and both initial symbols without relying on one tuned month.

Current evidence:

- the 120m / 0.25% run-up rule reduced losses but remained negative;
- the strong-support-near rule improved both Q2 and the frozen February/March Q1 check, but Q1 still had only four surviving trades and no positive symbol/month window;
- positive 15m MACD histogram was the only tested Q2 confirmation that changed the strong-support baseline, improving mean return and drawdown modestly while remaining negative overall;
- 4h/1d macro history is available for Q1/Q2 2026, but the frozen February/March ROOM_0.05pct validation excludes macro snapshots because that entry rule does not use them.

No one of those findings is sufficient by itself to promote a new production entry or exit rule. ROOM_0.05pct is now frozen as the sole local-resistance candidate for the February/March Q1 out-of-sample check; the validation window must not be used to retune the threshold.

### Research sequence after ROOM_0.05pct

The next stages are intentionally ordered:

1. Record the frozen Q1 ROOM_0.05pct result without retuning it.
2. Build a separate deterministic trend-pullback lineage using higher-timeframe trend permission, pullback-to-support, room-to-resistance and short-horizon bounce confirmation.
3. Expand historical coverage across multiple market regimes and add buy-and-hold/simple baselines plus walk-forward validation.
4. Evaluate DeepSeek/Kimi/Claude/Chief in shadow mode: log decisions, future returns and real ai_usage cost. Do not assume that multiple LLM interpretations of the same Quant context are independent alpha.
5. Add orthogonal derivatives/microstructure features such as funding, open interest, basis and liquidation data only after the deterministic strategy baseline exists.
6. Train ML meta-labelers or run large offline genome evolution only after hundreds/thousands of labeled trade candidates exist. Use purged walk-forward validation and net-after-cost fitness.

The current momentum-day Quant score should therefore be treated as a research baseline. RSI, MACD histogram, momentum and price-vs-VWAP are correlated recent-price-strength measurements; order-book imbalance is the distinct fifth component. Improvement from run-up/support/resistance gates is evidence that entry location matters, not proof that the underlying momentum family has a durable edge.

