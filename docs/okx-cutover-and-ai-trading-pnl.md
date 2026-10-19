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
