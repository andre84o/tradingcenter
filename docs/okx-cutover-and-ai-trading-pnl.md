# OKX EEA USDC market feed and agent AI-expense separation

## What is implemented (code only)

- A read-only OKX EEA REST + WebSocket market-data adapter for explicit
  BTC/USDC and ETH/USDC identities. The adapter covers public tickers,
  1m/5m/15m/60m/240m/1440m finalized candles, order-book depth, and
  realtime bid/ask observations. Data is tagged `exchange=okx` and
  `symbol=BTC/USDC` / `ETH/USDC`, never rebranded as Kraken/USD.
- An opt-in bounded warm-up script for the missing OKX candle histories
  (`scripts/prewarm_okx_usdc_candles.py`). It defaults to **dry-run**.
- OKX WebSocket observation sources map to the candle exchange `okx`
  for forward outcome labeling, without reusing Kraken prices.
- A **fail-closed PAPER cutover guard**: the existing PAPER account/position
  ledger is denominated USD, not USDC. Changing `MARKET_DATA_PROVIDER` to
  `okx` in the current PAPER configuration raises an error rather than
  mispricing capital or leaving legacy positions unprotected.
- Agent equity, backtest equity/drawdown, lifecycle R, champion-health checks,
  confidence calibration, experience recall, and strategy knowledge use
  fill-based trading P&L net of exchange fees/slippage rather than AI overhead.
- Platform AI consumption and entry AI cost remain recorded in their existing
  ledgers/usage tables and in separate AI-inclusive economic diagnostics.
- Metric versions are bumped and migration
  `086_trading_only_lifecycle_r.sql` can restate historical reliable
  lifecycle-R values while saving the originals within the audit snapshot.

## Safety and incomplete work

**Merging this code is NOT approval to switch PAPER to OKX.**
The new adapter only supports USDC-quoted instruments. Existing PAPER
capital, trades, account balances, position identities, UI labels, and
risk-exposure metrics use USD denominators. A currency-safe accounting
transition is still required. No 1:1 USDC/USD assumption is silently made.

Before production cutover, the deployment process must:

1. Verify the current VPS release SHA, worktree, services, migrations, and
   open legacy BTC/USD and ETH/USD PAPER positions.
2. Define account currency, FX conversion/valuation (including depeg/stale
   conditions), and migration or draining of the old positions.
3. Warm up OKX USDC candles and verify Quant / Intelligence / Learning
   freshness, source provenance, API/dashboard prices, and order sizing.
4. Change PAPER fee/slippage assumptions with a separately versioned OKX
   profile only after checking venue and account-specific conditions.
5. Exercise both order sides, protective exits, risk guard, and rollback on
   a test deployment before releasing the cutover.
6. Apply migration 086 using the normal canonical manifest, preserving the
   original AI-inclusive evidence.

LIVE remains locked. No private OKX API credentials or order submission
are introduced by this change. Do not run historical multi-year research
replays, and do not deploy Vercel as part of the backend migration.


## Follow-up implementation: guarded OKX PAPER USD valuation

The follow-up code adds a disabled-by-default, PAPER-only
`OKX_PAPER_CUTOVER_ENABLED` flag. Enabling requires the explicit
`MARKET_DATA_PROVIDER=okx`, `MARKET_DATA_SYMBOLS=BTC/USDC,ETH/USDC`,
`EXECUTION_MODE=paper`, `EXCHANGE_PROVIDER=paper`,
`LIVE_TRADING_ENABLED=false`, `DATABASE_BACKEND=postgres`, and
`PAPER_FEE_BPS` / `PAPER_SLIPPAGE_BPS` equal to `OKX_SHADOW_TAKER_FEE_BPS` /
`OKX_SHADOW_SLIPPAGE_BPS`. The original requirement was `PAPER_FEE_BPS=20` and
`PAPER_SLIPPAGE_BPS=5`, matching the frozen 2026-09-25 shadow profile.

**Update 2026-10-20:** the OKX shadow profile now matches the OKX spot fees the
user verified for a Regular user (EEA): maker 8 bps, taker 10 bps, slippage
5 bps, with `OKX_SHADOW_PROFILE_VERSION=okx-eea-spot-regular-2026-10-20-v1`
(the previous profile `okx-eea-spot-regular-2026-09-25-v1` used taker 20 and
maker 10). The VPS `/etc/tradingcenter/.env` sets these values together with
`PAPER_FEE_BPS=10` and `PAPER_SLIPPAGE_BPS=5`, so the cutover cost requirement
is already satisfied. Nothing else changed: `MARKET_DATA_PROVIDER` is still
`kraken` and `OKX_PAPER_CUTOVER_ENABLED` is still `false`. See
"PAPER-kostnadsantagande" in `docs/architecture.md`.

**Update 2026-10-27 (S2, `FEE_MODEL=okx-fees-v1`, default `legacy`):** the
same OKX spot profile becomes the only SPOT fee source. Kraken SPOT PAPER and
research on any SPOT history charge `OKX_SHADOW_TAKER_FEE_BPS`, and
`PAPER_FEE_BPS` is no longer read. This is not the global cutover; the price
feed stays Kraken. See "Avgifter per börs i backtest (P8b)" in
`docs/multi-venue-inventory.md`.

**Never switch these settings before the read-only preflight and a
separately approved release.** The current VPS runs Kraken until changed.

PAPER accounting remains in USD, while OKX market data stays in native
USDC. At the boundary, the system queries the **public** Kraken USDC/USD
bid/ask as an FX valuation oracle; it does not place orders on Kraken.
USDC/USD valuations must be bounded around the peg, have adequate market
volume, and have a spread below the safety cap. Risk valuation and
protective orders use FX bid (sell/mark) or FX ask (buy) conservatively.
The unconverted OKX observation remains stored independently, and the
USD risk/decision snapshot records its native prices, FX bid/ask, time,
source and conversion version. No 1:1 stablecoin assumption is allowed.

The colony worker and real-time PAPER execution block when *any* legacy
or unknown open SPOT PAPER position or unfinished SPOT PAPER order remains.
Since P1 of the multi-venue plan (`docs/multi-venue-inventory.md`,
"ExecutionContext (P1)", on branch, not merged) the guard counts only
`market_type = 'SPOT'` rows: FUTURES positions and orders have their own
engine and OKX futures prices and no longer block the spot cutover. The
start-up check also runs in the other direction: with
`MARKET_DATA_PROVIDER=kraken`, colony and realtime execution refuse to start
while an open SPOT position is in a USDC symbol (an OKX instrument), so a
switch back to Kraken cannot value or close OKX positions with Kraken prices
(`assert_spot_venue_preflight`, `assert_spot_positions_venue_compatible`).
Every SPOT PAPER fill additionally requires an execution context whose venue,
symbol, price source and bid/ask match the active venue; an OKX USDC price
must carry its USDC/USD FX record. The read-only preflight can run while
Kraken is still active:

```bash
cd /opt/tradingcenter/app/backend
source .venv/bin/activate
set -a; source /etc/tradingcenter/.env; set +a
python scripts/preflight_okx_paper_cutover.py
```

The preflight does not create orders, close positions, change config or
import historical batches. It checks open positions/pending orders,
independent FX quote, OKX tickers, 5-level depth, and bounded finished
candles across both USDC markets and all required timeframes.

**Remaining operations:**
- Perform a *read-only* live VPS inventory of current open positions,
  pending orders and any deployment drift. If old positions are open,
  safely drain them using the *current Kraken PAPER system* first.
- Validate actual OKX EU account eligibility, taker fees and available
  balances/instruments. Test the FX oracle and actual observable
  execution costs over more than one market regime.
- Design and verify a single GitHub-driven deploy with preflight
  before env/services change, stop/start order, downtime-safe
  protective exits, warm-up, health checks and automatic rollback.
  A successful GitHub merge alone must not trigger trading cutover.
- Verify 5 agents, Quant, Intelligence, Learning forward labeling,
  risk/exposure, dashboard and source provenance on OKX.
- LIVE remains disabled throughout. This is still *simulated*
  settlement in USD; no actual USDC cash inventory is managed.

**The USDC/USD oracle is a safety dependency.** Missing, illiquid,
stale or depegged quotes fail closed. An operational release must
confirm the fallback/recovery story, including protecting any open
PAPER position during a transient FX outage.

## Related: OKX X-Perps futures

The FUTURES LONG/SHORT extension on OKX EEA X-Perps is a separate track with
its own adapter (`market_data/okx_futures.py`), symbols (`BTC/USD:XPERP`) and
flags; it does not change this spot USDC cutover or its guards. See
`docs/okx-futures-long-short.md`.
