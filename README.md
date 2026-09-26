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

Quant Engine v1 reads shared market data from Supabase and calculates deterministic indicators before any AI model sees the market state.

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
```

Systemd service template:

```text
deploy/systemd/tradingcenter-quant.service
```

Latest quant state is exposed through the protected endpoint:

```text
GET /v1/quant/latest?symbol=BTC/USD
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
- **Reproduction:** net equity >= 300% of birth capital.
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

## Safety

AI providers never receive exchange secrets. The frontend never receives exchange secrets. Live trading cannot be enabled from the dashboard and requires explicit backend environment configuration.
