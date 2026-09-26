# TradingCenter

TradingCenter is an autonomous crypto-trading research platform with two separate layers:

- **Next.js / Vercel**: authenticated dashboard, observability, agent genealogy, PnL and AI-cost reporting.
- **Python / VPS**: market ingestion, AI analysis, risk controls, colony lifecycle and exchange execution.

## Authentication

The public home page is the sign-in screen. The dashboard and all non-public application routes are protected with Supabase Auth and cookie-based SSR sessions.

Users can sign in with either:

- their Supabase Auth email address; or
- a username.

Username resolution runs only on the trusted VPS backend. A user's custom username is read from Supabase Auth `user_metadata.username`. If no custom username exists, the part of the email address before `@` is accepted as a fallback username.

The application intentionally does not expose a sign-up form. Authorized users should be created in Supabase Auth.

### Backend API protection

The FastAPI backend is public on the network but protected at the application layer:

- `/health` is public for service monitoring.
- `/v1/auth/login` is public because it exchanges valid login credentials for a Supabase session.
- Every other `/v1/*` endpoint requires a valid Supabase access token in `Authorization: Bearer <token>`.
- The backend verifies access tokens against Supabase Auth before executing protected handlers.
- `SUPABASE_SECRET_KEY` remains VPS-only and is never exposed to the browser or Vercel client bundle.

Required Vercel variables:

```env
NEXT_PUBLIC_SUPABASE_URL=
NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY=
TRADING_API_URL=https://api.tradingcenter.intenzze.com
```

## Market data

Market Data v1 uses Kraken Spot public REST endpoints as the first provider. No Kraken account or Kraken API key is required for these public market-data requests.

Default symbols:

- `BTC/USD`
- `ETH/USD`

Every 60 seconds the VPS worker stores:

- ticker/price and 24-hour market statistics;
- recent 1-minute OHLC candles;
- top 10 order-book levels;
- spread, USD depth and deterministic order-book imbalance.

The worker writes to:

- `public.market_snapshots`
- `public.market_candles`
- `public.market_order_book_snapshots`

All three tables have RLS enabled and are intended to be read through the authenticated backend rather than directly from anonymous clients.

Worker configuration:

```env
MARKET_DATA_PROVIDER=kraken
MARKET_DATA_SYMBOLS=BTC/USD,ETH/USD
MARKET_DATA_POLL_SECONDS=60
MARKET_DATA_CANDLE_INTERVAL_MINUTES=1
MARKET_DATA_CANDLE_WRITE_LIMIT=5
MARKET_DATA_ORDER_BOOK_LEVELS=10
KRAKEN_API_URL=https://api.kraken.com/0
```

Systemd service template:

```text
deploy/systemd/tradingcenter-market-data.service
```

## Quant engine

Quant Engine reads shared market data from Supabase and calculates deterministic indicators before any AI model sees the market state. It now runs across 1m, 5m, 15m and 60m timeframes.

Indicators:

- RSI 14 using Wilder-style smoothing;
- MACD 12/26 with 9-period signal;
- ATR 14;
- rolling volume-weighted VWAP over 20 candles;
- 10-candle momentum;
- 20-candle log-return volatility;
- 20-candle support and resistance;
- latest order-book imbalance.

The engine combines normalized indicator components into a deterministic score from `-1` to `1` and a simple `bullish`, `neutral` or `bearish` bias. This is input for later AI reasoning, not an execution instruction.

Quant snapshots are stored in:

```text
public.quant_snapshots
```

The worker requires at least 40 closed candles. On first start, when stored history is insufficient, it bootstraps recent Kraken candles once and then returns to consuming the shared Supabase history.

Configuration:

```env
QUANT_POLL_SECONDS=60
QUANT_HISTORY_CANDLES=120
QUANT_MIN_CANDLES=40
QUANT_TIMEFRAMES=1,5,15,60
```

Each agent genome contains its own timeframe weights. Day-trading lineages emphasize the shorter intervals while the macro swing lineage emphasizes 15m and 60m context. Quant snapshots are idempotent per source candle, so repeated worker cycles do not create duplicate snapshots for the same symbol/timeframe/candle.

Systemd service template:

```text
deploy/systemd/tradingcenter-quant.service
```

Latest quant state is exposed through the protected endpoint:

```text
GET /v1/quant/latest?symbol=BTC/USD&interval_minutes=15
```

## Shared AI intelligence

The shared intelligence worker runs once for the entire BTC/ETH market context instead of making every future colony agent pay to rediscover the same information.

Central model configuration lives in `backend/app/ai/catalog.py`:

- **Gemini 3.8 Flash**: fresh news discovery and source grounding with Google Search.
- **DeepSeek V4.1 Flash**: interpretation of deterministic quant measurements.
- **Kimi K3**: macro and cross-asset synthesis over the shared research.
- **Claude Sonnet 5**: independent critic and risk review.
- **GPT-5.6 Terra**: chief-trader synthesis into advisory BUY / SELL / HOLD intents.

The chain is sequential where context depends on earlier work. Gemini research and deterministic quant interpretation feed macro analysis, Claude reviews the combined evidence, and the chief trader sees all prior outputs.

The worker defaults to one shared run every 15 minutes. Gemini news research is cached for one hour, so the expensive Google Search step is normally refreshed only once per hour while DeepSeek, Kimi, Claude and OpenAI continue to evaluate fresh quant state every 15 minutes.

```env
INTELLIGENCE_POLL_SECONDS=900
NEWS_CACHE_TTL_SECONDS=3600
```

It stores:

- `public.intelligence_runs`
- `public.intelligence_outputs`
- token and estimated cost entries in `public.ai_usage`

AI output is advisory only. The intelligence worker cannot execute an order. A later deterministic Risk Guard must approve any trading intent before the execution layer can act.

Latest completed shared intelligence is available through the protected endpoint:

```text
GET /v1/intelligence/latest
```

## Autonomous paper colony

The first autonomous colony loop runs only in PAPER mode. On startup it ensures five generation-0 seed agents exist, each with a different genome:

- momentum day trader;
- balanced day trader;
- news-reactive day trader;
- conservative day trader;
- macro swing trader.

Every agent consumes the same shared intelligence run, but deterministic genome weights convert quant, news, macro and chief-trader inputs into an agent-specific strategy score. The agents can therefore reach different BUY / SELL / HOLD conclusions without paying for duplicate AI research.

Before a paper order is allowed, the deterministic Risk Guard checks:

- agent status and net equity;
- confidence threshold;
- peak-to-current drawdown;
- trade cooldown;
- risk budget per trade;
- maximum position size;
- available paper cash;
- stop-loss and take-profit levels.

Risk-reducing exits are never blocked by entry cooldown or drawdown rules. Open paper positions are also monitored every colony poll for stop-loss, take-profit and maximum-holding-time exits.

Shared AI cost is allocated equally across active agents once per intelligence run. Exchange fees and simulated slippage are tracked separately. Agent net equity subtracts external AI/data/funding costs while avoiding a second subtraction of exchange fees and slippage already reflected in paper cash and mark-to-market equity.

Defaults:

```env
COLONY_POLL_SECONDS=60
AGENT_BIRTH_CAPITAL_USD=100
PAPER_FEE_BPS=40
PAPER_SLIPPAGE_BPS=5
```

Systemd service:

```text
deploy/systemd/tradingcenter-colony.service
```

## Evolution lifecycle

Lifecycle rules are enforced by the colony worker after every newly processed intelligence run:

- an agent dies when net equity is at or below 50% of birth capital;
- open positions are force-closed before a dead agent is retired;
- an agent may reproduce when net equity reaches at least 300% of birth capital and enough free paper cash exists to fund a child;
- the child's birth capital is transferred from the parent instead of being created from nothing;
- child agents inherit the parent genome with deterministic 5% mutations and generation/parent lineage links;
- parents remain active after reproduction and must rebuild their capital before another child can be funded.

## Backtesting

TradingCenter includes a protected deterministic historical backtest endpoint:

```text
POST /v1/backtest/run
```

The current backtest replays historical OHLC data through the same 1m/5m/15m/60m quant calculations, per-genome timeframe weights, deterministic Risk Guard and paper fill/fee/slippage engine used by the paper colony. Candle series are aligned by close time, so a higher-timeframe candle is never used before it has actually closed. Strategy evaluation follows the live Intelligence cadence (15 minutes by default), and the quant-only score keeps the same component weighting as the live agent strategy with unavailable news/macro/chief inputs treated as neutral rather than silently renormalizing quant upward. It also supports an assumed per-agent AI cost for each Intelligence evaluation.

Backtests expose two explicit modes:

- `faithful` (default): keeps Quant at the same component weight used by the live agent while unavailable News, Macro and Chief inputs remain neutral.
- `research`: normalizes the deterministic multi-timeframe Quant signal so the Quant/timeframe genome can be studied independently. Research output must not be interpreted as a replay of the full live strategy.

Runs include score diagnostics such as strategy/quant score ranges, entry/exit signal counts and the remaining gap to each threshold. Old Gemini news, historical order-book state and historical Kimi/Claude/OpenAI outputs are not reconstructed when they are unavailable.

For longer research windows, TradingCenter has a separate `public.historical_candles` store. Kraken's downloadable OHLCVT files can be imported without mixing research archives into the live candle table. The Kraken CSV format does not include VWAP, so historical backtests derive an explicit typical-price VWAP proxy `(high + low + close) / 3` and mark `historical_vwap_estimated=true` in the result.

After extracting a Kraken OHLCVT archive, import each required symbol/timeframe file with:

```bash
cd backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

python scripts/import_kraken_ohlcvt.py \
  --file /path/to/PAIR_1.csv \
  --symbol BTC/USD \
  --interval 1
```

Repeat for the configured 1m, 5m, 15m and 60m files for BTC/USD and ETH/USD. A backtest request can then set `history_days` (up to 30) to use the historical store instead of Kraken's short REST OHLC window.

### Current historical research dataset

Kraken Q2 2026 OHLCVT data has been imported into `public.historical_candles` for the two initial research markets:

| Symbol | Timeframe | Rows | Coverage |
| --- | ---: | ---: | --- |
| BTC/USD | 1m | 130,969 | 2026-04-01 00:00 UTC → 2026-06-30 23:59 UTC |
| BTC/USD | 5m | 26,207 | 2026-04-01 00:00 UTC → 2026-06-30 23:55 UTC |
| BTC/USD | 15m | 8,736 | 2026-04-01 00:00 UTC → 2026-06-30 23:45 UTC |
| BTC/USD | 60m | 2,184 | 2026-04-01 00:00 UTC → 2026-06-30 23:00 UTC |
| ETH/USD | 1m | 130,240 | 2026-04-01 00:00 UTC → 2026-06-30 23:59 UTC |
| ETH/USD | 5m | 26,207 | 2026-04-01 00:00 UTC → 2026-06-30 23:55 UTC |
| ETH/USD | 15m | 8,736 | 2026-04-01 00:00 UTC → 2026-06-30 23:45 UTC |
| ETH/USD | 60m | 2,184 | 2026-04-01 00:00 UTC → 2026-06-30 23:00 UTC |

Kraken names Bitcoin files with `XBT`, so the imported source files are:

```text
XBTUSD_1.csv
XBTUSD_5.csv
XBTUSD_15.csv
XBTUSD_60.csv
ETHUSD_1.csv
ETHUSD_5.csv
ETHUSD_15.csv
ETHUSD_60.csv
```

The import is idempotent because `historical_candles` uses `(exchange, symbol, interval_minutes, open_time)` as its primary key.

The current validation target is a 30-day comparison of `faithful` and `research` modes before running the full five-lineage × two-symbol matrix. Warm-up candles are used only to calculate indicators; the scored evaluation window is explicitly bounded to the requested historical period. With complete 1-minute data, 30 days at the 15-minute Intelligence cadence produces exactly 2,880 evaluation steps.

Long historical runs precompute Quant snapshots only at actual Intelligence evaluation times instead of recalculating every timeframe on every base candle. Higher-timeframe snapshots are cached by closed-candle index, and the same prepared Quant dataset can be reused across FAITHFUL and RESEARCH runs. This keeps strategy semantics unchanged while removing the dominant redundant Pandas work.

For an optimized 30-day validation with progress output and persisted results:

~~~bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a
source /etc/tradingcenter/.env
set +a

python scripts/run_historical_backtest.py \
  --symbol BTC/USD \
  --lineage momentum-day \
  --days 30
~~~

Progress is reported separately for `quant_precompute` and `strategy_replay`. The historical runner defaults to `--ai-cost 0`; that value is accounting simulation only and this runner never calls Gemini, DeepSeek, Kimi, Claude or OpenAI.

Every closed trade now includes an audit record with entry/exit timestamps and prices, strategy and Quant scores, timeframe scores, exit reason, holding time, fees, slippage, gross PnL and net PnL. Results also summarize exit reasons and average holding time.

A deterministic analysis runner reuses the same prepared Quant data to compare execution-cost assumptions without making new AI calls. It also measures whether delaying `signal_exit` by 15/30/60/120 minutes would have improved the gross exit price, and measures post-entry returns over the same horizons to expose weak entry timing.

~~~bash
python scripts/analyze_historical_backtest.py \
  --symbol BTC/USD \
  --lineage momentum-day \
  --days 30 \
  --mode faithful
~~~

The default cost scenarios are frictionless execution, the configured PAPER fee/slippage values, and an 80 bps fee stress case. These are research scenarios, not claims about a future live venue fee schedule.

The same runner now analyzes pre-entry score/price trajectories at -60/-30/-15/0 minutes and runs isolated entry-gate experiments without changing the production genome:

- A: current baseline;
- B: strategy score must still be rising at entry;
- C: the entry signal must be no older than 30 minutes;
- D: the 15-minute Quant score must confirm the entry with a positive score;
- E: the prior 60-minute price run-up must not exceed 1%.

These are research hypotheses only. A variant is not promoted into PAPER logic from a single month of backtest data.

Backtest results are persisted in:

```text
public.backtest_runs
```

## Dashboard

The authenticated Next.js dashboard now reads live backend state instead of placeholder module data. It displays:

- active/dead agents, generation and reproduction count;
- colony net equity and allocated AI cost;
- open position count;
- latest 1m/5m/15m/60m quant state;
- recent agent decisions;
- latest intelligence status;
- recent persisted backtests.

The dashboard consumes the protected backend endpoint:

```text
GET /v1/dashboard/overview
```

## Execution modes

TradingCenter has three explicit modes:

- **BACKTEST**: historical data, simulated capital and accelerated evaluation.
- **PAPER**: live market/news/signals with simulated capital and simulated fills.
- **LIVE**: real market data and real exchange orders. Live execution is not implemented yet and is hard-gated by backend environment configuration.

Paper mode is the default.

## Trading horizon

The project is for short-horizon trading, not month-long investing.

- **Day trading**: default maximum hold is 18 hours.
- **Swing trading**: default maximum hold is 72 hours.
- Every position must have an exit thesis and a maximum holding time.

## Colony rules

Each agent starts with a defined birth capital.

- **Death:** net equity <= 50% of birth capital.
- **Reproduction:** net equity >= 300% of birth capital, with child capital funded from parent paper cash.
- **Mutation:** child genomes receive deterministic 5% mutations within bounded risk parameters.
- **Net equity** includes AI/API costs, exchange fees, funding, slippage and direct data costs.
- Exchange withdrawals are never permitted for agent credentials.

## AI roles

- **Gemini**: news discovery, source verification and event classification.
- **DeepSeek**: quantitative reasoning over deterministic market metrics.
- **Kimi**: macroeconomic and long-context analysis.
- **Anthropic Claude**: independent critic, risk review and post-trade review.
- **OpenAI**: chief-trader orchestration / final decision lineage.
- **Python**: exact PnL, indicators, risk, position sizing and accounting.

## Structure

```text
app/                       Next.js control panel
lib/supabase/              Supabase SSR auth clients
proxy.ts                   Next.js 16 auth/session proxy
backend/app/               FastAPI trading backend
backend/app/dependencies/  FastAPI authentication dependencies
backend/app/services/      Trading and colony services
backend/app/workers/       Long-running VPS workers
backend/tests/             Python tests
deploy/systemd/            VPS service templates
supabase/migrations/       Database schema
docs/                      Architecture
```

## Web

```bash
npm install
npm run dev
```

## Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.main:app --reload --port 8100
pytest
```

Current backend verification target after entry-trajectory and gate experiments: **62 tests**. The remaining test-suite warning is an upstream Starlette/httpx deprecation warning and does not represent a failing TradingCenter test.

## Safety

AI providers never receive exchange secrets. The frontend never receives exchange secrets. Live trading cannot be enabled from the dashboard and requires explicit backend environment configuration.
