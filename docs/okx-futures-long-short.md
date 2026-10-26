# OKX EEA X-Perps: FUTURES LONG/SHORT

Status (2026-10-25): **phases A, B and C are done; phase D is partly done;
phase E is not done.** Phase B is merged and deployed (PR #421). Phase C
(futures PAPER execution engine) is merged (PR #424, merge commit
`0f0ec8b7`, 2026-10-22) and deployed **without a caller**. Phase D so far:
P7 OKX history tables and import script (PR #447, migration 111), P8a
strategy venue identity and the futures-Champion guard (PR #448, migration
112), P8b backtest fee per venue (PR #449) and P8c1 futures backtest engine
(PR #450) are merged and deployed; P8c2 (futures validation, PR #451,
`24c9a47c`; follow-ups #453 shorter test windows and #454 window rows v2,
`e7333766`) is merged and has been run manually twice on 2026-10-25 from
locked releases (see "Current (2026-10-25)" below); it is a manual script,
not a deployed service. Phase E: P10 (the futures worker's systemd unit,
setup script, worker flag and watchdog; see "Worker service (P10)") is merged
(PR #466) and deployed on 2026-10-25: the unit is installed but not enabled
or started; the UI (P9) is not done.

Migrations on the VPS, all with `--apply-explicit …
--acknowledge-legacy-ledger` and the owner's approval: 107 (2026-10-22,
verified by the read-only inventory run 39838169618), 108, 109 (P2), 110
(P5), 111 (P7) and 112 (P8a), all 2026-10-24. Ledger times in UTC, as
reported by the read-only inventory run 40142603807 (#90, 2026-10-24
23:24Z, `INVENTORY_OK`): 108 14:17:10Z, 109 14:18:11Z, 110 17:21:10Z, 111
19:48:10Z, 112 20:51:10Z (earlier records quoted the same times in VPS local
time, CEST = UTC+2, e.g. 110 at 19:21). The ledger has 34 rows, all
`applied`, checksums equal to the files at the app head, latest 112. There
was then no migration 113. Since 2026-10-25 12:47Z `113_futures_research_validations.sql` (stored futures research validations, `docs/multi-venue-inventory.md`, "Futures-valideringsresultat") is applied (Deploy VPS `migrate`, ledger 35 rows).

Deployment (2026-10-26): the workers and the watchdog run `2f0aa406`; the API
and the Test-Robot units run `12f1f7fb` (`docs/multi-venue-inventory.md`,
section 1). All contain the phase C code: its
SPOT-side changes (free cash, SPOT filters, `apply_fill` against the locked
cash) are in production, the futures engine has no caller and no futures
rows exist. The futures worker (`python -m app.workers.futures_paper`) has a
unit since P10 (`tradingcenter-futures-paper.service`), installed and pinned
on the VPS on 2026-10-25, now to `f75a2cc7` (`disabled`, `inactive`), not started;
`PAPER_FUTURES_WORKER_ENABLED` is unset. Every futures execution flag is off
(`PAPER_FUTURES_EXECUTION_ENABLED` and all `OKX_FUTURES_*` unset), no agent
has a futures or SHORT permission (`agent_trading_permissions` 0 rows,
reserved margin 0, 0 open positions; inventory #90) and LIVE is off.

Current (2026-10-25):

- OKX history (P7) imported with the owner's approval: BTC and ETH X-Perps
  trade candles 60m and 240m and mark candles 60m from 2026-04-01, funding
  from 2026-07-20 08:00Z (290 rows each, every 8 h); 0 gaps.
- Futures fees set in `/etc/tradingcenter/.env` with the owner's approval,
  verified from the OKX account (Lv1, fee group 7, settlement USDC in the
  account view): `PAPER_FUTURES_MAKER_FEE_RATE=0.0002`,
  `PAPER_FUTURES_TAKER_FEE_RATE=0.0005`; `PAPER_FUTURES_SLIPPAGE_BPS` unset
  (default 5). `RESEARCH_OKX_SPOT_TAKER_FEE_RATE` is still unset.
- First futures validations (P8c2, `backend/scripts/validate_futures_candidate.py`,
  owner-approved): candidate `37cb374d` LONG BTC/USD:XPERP,
  2026-07-21..2026-10-24, `--anchor test_start --test-days 16`, 1x, capital
  100. v1 from release `0ca951df` had empty summary PnL fields (fixed in
  #454); the v2 rerun from `e7333766` (4 checkpoints) gave mean −3.48 % per
  window, compound −13.23 %, 73 trades, profit factor 0.33, execution cost
  ≈ the whole net loss, no liquidations, against buy-and-hold mean +5.08 %
  and SMA trend +2.96 %. The gate was **not** passed; nothing was written to
  candidate, Challenger or Champion. Details: `docs/multi-venue-inventory.md`,
  "Futures-validering (P8c2)".
- No service was switched for these runs; releases `0ca951df` and
  `e7333766` were staged and locked but not activated.

Verified VPS state and history of earlier deploys (`a154e01d`,
`0163ccca`, `a7810056`, `a97b58cb`): `docs/multi-venue-inventory.md`.**
Nothing in this document enables futures trading: every futures flag is off
by default, no agent has a futures permission, agent decisions cannot
produce a futures order, the futures worker is not started (its P10 unit is
never enabled or started by a deploy step, and the worker refuses to run
without `PAPER_FUTURES_WORKER_ENABLED`), and LIVE stays locked.

This document is the contract for extending TradingCenter from long-only spot
to `SPOT | FUTURES` with `LONG | SHORT` positions on OKX EEA X-Perps. It is an
extension of the existing colony, Risk Guard, research and learning stack,
not a separate trading system.

## Phases

| Phase | Scope | Status |
| --- | --- | --- |
| A | Architecture review and plan | Done (approved 2026-10-22) |
| B | Domain model, migration 107, agent trading permissions, OKX futures read-only adapter, VPS verification script | Done: merged (PR #421) and deployed; migration 107 applied (verified by inventory run 39838169618, 2026-10-22); contract terms verified from the VPS 2026-10-22 |
| C | Futures PAPER execution engine: margin/PnL, fees, slippage, funding, liquidation, futures Risk Guard, combined SPOT + FUTURES capital base, SPOT isolation, migration 108, maintenance worker, reconciliation script | Done: merged (PR #424, `0f0ec8b7`, 2026-10-22); migration 108 applied 2026-10-24; deployed (first on `a154e01d`, 2026-10-24; now in `f75a2cc7`); the worker is not installed or started (its unit came with P10) and the order entry has no caller. Follow-ups merged and deployed: P3 shared capital (PR #442), P4 futures market risk (PR #444), P5 stop-loss/take-profit (PR #445, migration 110), P6 market-type reader filter (PR #446) |
| D | Research/backtest/walk-forward and learning for LONG/SHORT | Partly done: two-sided strategies (LONG and SHORT rules in one strategy; close first, open the other side on a later candle; each side net positive; `docs/multi-venue-inventory.md`, "Strategier med LONG och SHORT (alternativ 2)"); SHORT strategies in the Research Hub on Kraken price history with OKX futures costs (funding not modelled, labelled; `docs/multi-venue-inventory.md`, "SHORT i Research Hub på Kraken-historik"); P7 OKX history tables and import (PR #447, migration 111 applied; history imported 2026-10-25, owner-approved), P8a strategy venue identity and futures-Champion guard (PR #448, migration 112 applied), P8b backtest fee per venue (PR #449), P8c1 futures backtest engine (PR #450) merged and deployed. P8c2 futures validation script (walk-forward, checkpoints, gate; PR #451, `24c9a47c`, with #453 and #454) merged; a manual script (not a deployed service), run manually twice 2026-10-25 on candidate `37cb374d` (gate not passed). Open: futures learning |
| E | UI, regression tests, deployment plan | P10 (worker unit, setup script, worker flag, watchdog; "Worker service (P10)") merged and deployed 2026-10-25, unit installed but not started; UI (P9) not done |

The P-numbers are the integration steps of `docs/multi-venue-inventory.md`
(P1 `ExecutionContext`, PR #429; P2 venue identity, PR #438, migration 109;
P3–P6 under phase C above; P7–P8 under phase D; P9–P10 under phase E; P11
venue per agent, not merged). Phase statuses in the sections below that say
"phase D" or "phase E" describe the scope each phase was planned with; the
table above is the current state.

Decisions approved with phase A (2026-10-22):

1. The X-Perps contract terms are verified read-only from the VPS before the
   PAPER contract model is built (see "VPS verification").
2. Funding: an instrument verified to have no funding runs without a funding
   cost. When the funding model or another mandatory cost is unknown, PAPER
   futures execution is blocked. No invented cost is ever treated as fact.
3. Capital: futures margin is reserved from the agent's existing PAPER cash
   (`paper_accounts`), with no double counting between spot and futures.
4. Four separate PRs (B, C, D, E). Nothing is merged without the owner's
   approval.
5. Futures strategies may reach PAPER Shadow but never become Champion
   automatically; a future activation is a separate decision.

## Verified contract terms (VPS, 2026-10-22)

Read-only output of `verify_okx_xperp_contracts.py` from the VPS. These are
facts as OKX returned them on that day; the adapter re-reads them from OKX
and never hard-codes them.

| Fact | BTC | ETH |
| --- | --- | --- |
| Instrument | `BTC-USD_UM_XPERP-310404` (only live xperp) | `ETH-USD_UM_XPERP-310404` (only live xperp) |
| Family / index | `BTC-USD_UM_XPERP` / `BTC-USD` | `ETH-USD_UM_XPERP` / `ETH-USD` |
| Contract | linear, `ctVal=0.0001`, `ctValCcy=BTC`, `ctMult=1` | linear, `ctVal=0.001`, `ctValCcy=ETH`, `ctMult=1` |
| Tick / lot / min size | 0.1 / 1 / 1 contract | 0.01 / 1 / 1 contract |
| Settlement | public list `USD`, **account view `USDC`** | public list `USD`, **account view `USDC`** |
| Fee group | `groupId=7` (account view) | `groupId=7` (account view) |
| Account fee, group 7, level Lv1 | maker 2 bps, taker 5 bps (OKX `-0.0002` / `-0.0005`) | same |
| Funding | published, every 8 h (rate fields not in the captured output) | published, every 8 h, cap ±0.75 % per period (`formulaType=withRate`, `method=current_period`) |
| Position tier 1 | 0–45 000 contracts, mmr 0.65 %, imr 2 %, max leverage 50 | 0–125 000 contracts, mmr 0.65 %, imr 2 %, max leverage 50 |
| Max leverage | 50 (tier 1) | 50 (instrument and tier 1) |
| Expiry | 2031-04-04 per instrument id (`expTime` not in the captured output) | 2031-04-04 (`expTime`) |

Account: `acctLv=2`, `posMode=net_mode`, `perm=read_only`, 0 open FUTURES
positions, account leverage setting 3 (an exchange-side setting; PAPER uses
the agent's own permission). Delivery fee 3 bps applies only at expiry.

Consequences:

- Both instruments fit the v1 contract model (linear, value in the base
  asset).
- **Settlement is USDC for this account**, although the public list says USD.
  The account view is authoritative: `reconcile_account_instrument` (phase B
  adapter) takes settlement currency and fee group from it and blocks when
  the views disagree on contract terms or the account view is missing. The
  USD PAPER ledger must value USDC through a fail-closed USDC/USD rate, never
  1:1 (`docs/multi-venue-inventory.md`, "Valutaväxling (USDC/USD)").
- **Wired into the phase C engine.**
  `futures_paper_market_data.OKXFuturesMarketDataProvider` prices with the
  account view when `OKX_FUTURES_ACCOUNT_READ_ENABLED` (the worker builds the
  read-only account client), and `PAPER_FUTURES_EXECUTION_ENABLED` requires
  that flag. Every OPEN/INCREASE is blocked by a contract blocker when the
  account view is missing (`account_instrument_view_missing`) or unreachable
  (`account_instrument_unavailable:<code>`), when it disagrees with the
  public contract terms (`contract_terms_disagree:<field>`), when its fee
  group is missing (`fee_group_missing`) or its rates cannot be read
  (`account_fee_unavailable:<code>`), or when
  `PAPER_FUTURES_MAKER_FEE_RATE` / `PAPER_FUTURES_TAKER_FEE_RATE` differ from
  the account's fee group (`fee_rates_differ_from_account`). Reduces, closes,
  funding and liquidation are never blocked by these. Set
  `OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES=USDC`; the public `USD` is then
  never a verified settlement. Aggregating USDC into the USD capital base
  keeps the USDC/USD source decision of `docs/multi-venue-inventory.md`
  (P2/P11).
- Funding exists and must be simulated: `OKX_FUTURES_FUNDING_MODEL=periodic`
  is the matching setting.
- Fees: the account's fee group 7 gives maker 2 bps and taker 5 bps
  (`fee_bps_for_group`; the top-level maker/taker fields of the trade-fee
  response are empty for X-Perps). Phase C reads fees from
  `PAPER_FUTURES_MAKER_FEE_RATE` / `PAPER_FUTURES_TAKER_FEE_RATE`. OKX
  reports `-0.0002` / `-0.0005` (negative = paid); in phase C's convention
  (positive = cost, negative = rebate) that is
  `PAPER_FUTURES_MAKER_FEE_RATE=0.0002` and
  `PAPER_FUTURES_TAKER_FEE_RATE=0.0005`. Setting them is part of the
  activation decision, not of this change. Slippage is not verified by this
  report.

## Domain model

`backend/app/domain/trading.py`.

- `MarketType = SPOT | FUTURES`, `PositionSide = LONG | SHORT`,
  `OrderSide = BUY | SELL`, `PositionEffect = OPEN | INCREASE | REDUCE |
  CLOSE`.
- The order side is never chosen freely. `order_side_for(side, effect)` is
  the only mapping, and migration 107 enforces the same rule in SQL:

  | position | OPEN / INCREASE | REDUCE / CLOSE |
  | --- | --- | --- |
  | LONG | BUY | SELL |
  | SHORT | SELL | BUY |

- `reduce_only` is true exactly for REDUCE and CLOSE.
- A position's quantity is absolute (never negative); its direction is
  `position_side`. One agent has at most one position per instrument, which
  matches OKX `net_mode` at agent level.
- `validate_intent` fails closed on: SPOT shorts, OPEN on a non-flat position
  (no implicit reversal), INCREASE/REDUCE of the opposite side, REDUCE larger
  than the position, a partial CLOSE, and mixed market types. Reversal is
  CLOSE first, OPEN later.
- `TradeAction` (BUY/SELL/HOLD/CLOSE) is unchanged and remains the SPOT
  decision vocabulary. Existing SPOT code paths do not use the new types.

### Symbols

Futures have their own internal symbols with a `:KIND` suffix:
`BTC/USD:XPERP` and `ETH/USD:XPERP`. Spot symbols never contain `:`
(`BTC/USD` on Kraken, `BTC/USDC` on OKX spot). Database CHECKs enforce this
on positions, episodes, orders, fills, trades, permissions and snapshots, so
an OKX futures position can never share a row, a price key or a PnL
computation with a Kraken spot position. The OKX instrument id behind a
futures symbol is resolved from OKX's live instrument list, not stored in
code.

## Migration 107

`backend/postgres/migrations/107_futures_market_type_and_trading_permissions.sql`
is additive. Every existing row becomes SPOT/LONG, which is what it already
was; nothing is updated, reclassified or deleted, and `position_effect` stays
NULL for legacy orders, fills and trades instead of being inferred.

| Table | Change |
| --- | --- |
| `paper_positions` | `market_type`, `position_side`, `venue`, `instrument_id`, `contract_quantity`, `contract_size`, `leverage`, `initial_margin_usd`, `maintenance_margin_usd`, `liquidation_price_usd`, `instrument_metadata_fingerprint`. SPOT rows must be LONG with no futures fields; FUTURES rows need all contract and margin fields. |
| `position_episodes` | `market_type`, `position_side`, `venue`, `instrument_id`; immutable after insert (trigger). |
| `execution_orders`, `execution_fills`, `trades` | `market_type`, `position_side`, `position_effect`, `reduce_only`, `venue`, `instrument_id`, `contract_quantity` (orders also `leverage`). The order side must match the side/effect rule above. |
| `paper_accounts` | `reserved_margin_usd` (default 0), `0 <= reserved_margin_usd <= cash_balance_usd`. |
| `agent_trading_permissions` | New, operator-owned permissions (next section). |
| `agent_trading_permission_events` | New, append-only audit of every permissions version. |
| `futures_instrument_snapshots` | New, OKX instrument metadata per metadata fingerprint (idempotent). |
| `futures_market_snapshots` | New, mark/index/bid/ask/funding observations in the instrument's own price currency. |

Capital: futures margin is reserved from the agent's existing PAPER cash
(decision 3). The DB constraint makes reserved margin a part of cash, never an
addition to it, so the same dollar cannot back a spot buy and a futures
margin. Phase C makes SPOT entry sizing, protective exits and reproduction use
free cash (cash minus reserved margin); see "Capital model".

## Agent trading permissions

`backend/app/services/trading_permissions.py`, table
`agent_trading_permissions`.

- Lives outside `agents.genome`. No evolution, mutation, Strategy Advisor,
  AI output, worker or API route writes it; `evaluate_trading_permission`
  takes no genome or AI input.
- No row means today's behaviour: SPOT, LONG, no futures. No existing agent
  gets a row from the migration.
- Fields: `futures_enabled`, `allowed_market_types`, `allowed_directions`,
  `allowed_futures_symbols`, `max_leverage`, `max_position_notional_usd`,
  `max_margin_utilization_pct`, `version`, `updated_by`, `reason`.
- `futures_enabled` requires FUTURES in the market types, at least one
  futures symbol, a notional cap and a margin-utilization cap. SHORT requires
  FUTURES.
- `max_leverage` has a hard ceiling of 3 in both the CHECK and the code
  (`FUTURES_LEVERAGE_HARD_CAP`). Raising it needs a new migration and an
  explicit decision.
- Reducing or closing an existing position is always allowed: a revoked
  permission never traps an agent in a position.
- Every insert/update must step `version` by exactly 1 and writes one
  `agent_trading_permission_events` row (previous and new record). Rows
  cannot be deleted; disabling futures is a new version.
- Production reads go through `PostgresColonyRepository`. The Supabase
  repository always returns the SPOT/LONG default: futures require
  PostgreSQL.

Operator script (read-only by default; a change is a dry run unless
`--operator-approved` is given):

```bash
$PY scripts/agent_trading_permissions.py list
$PY scripts/agent_trading_permissions.py show <agent_id>
$PY scripts/agent_trading_permissions.py set <agent_id> \
    --futures-enabled --market-type SPOT --market-type FUTURES \
    --direction LONG --direction SHORT --futures-symbol BTC/USD:XPERP \
    --max-leverage 1 --max-position-notional-usd 25 \
    --max-margin-utilization-pct 0.25 \
    --expected-version 0 --reason "..." [--operator-approved]
$PY scripts/agent_trading_permissions.py disable-futures <agent_id> \
    --expected-version N --reason "..." [--operator-approved]
```

The values above are an example, not a decision. A permission executes
nothing by itself: futures PAPER execution is phase C behind its own flag.

## OKX futures adapter

`backend/app/services/market_data/okx_futures.py` extends the existing OKX
integration (`market_data/okx.py` keeps its spot USDC identities unchanged).

- **Public client** (`OKXFuturesPublicClient`): FUTURES instruments,
  resolution of an internal symbol to exactly one live instrument with the
  matching `ruleType` (zero or several matches fail closed; an optional pin
  must still be live), mark price, index ticker, futures ticker (bid/ask),
  order book (sizes in contracts), funding rate and position tiers
  (maintenance-margin rates).
- **Read-only account client** (`OKXReadOnlyAccountClient`): signed GET
  requests to `/api/v5/account/config` (only `acctLv`, `posMode`, `perm` are
  kept), `/account/instruments` (with the fee group `groupId`),
  `/account/trade-fee` (`fetch_trade_fee_rows`, fee groups and rates) and the
  count of open FUTURES positions. There is no method for another verb or path; both
  clients refuse any path outside their allow-list. Error messages are
  re-raised with credential values scrubbed and without the original
  exception chain; `OKXReadOnlyCredentials` has a redacted `repr`.
- **User-Agent**: every request sends `OKX_HTTP_USER_AGENT` (default
  `TradingCenter-ConnectivityCheck/1.0`, the agent OKX EEA answered with 200;
  the default `Python-urllib` agent received 403).
- **Errors**: 10 s timeout; HTTP 429 or OKX code `50011` is retried 3 times
  with exponential backoff and then fails with `rate_limited`; other HTTP
  errors, invalid payloads, instrument mismatches and crossed books raise
  `OKXFuturesError` with a stable `code`.
- **Metadata**: contract value/currency/multiplier, settlement currency,
  tick/lot/min size, maximum leverage, listing and expiry are parsed from
  OKX and fingerprinted (`metadata_fingerprint`). Nothing is hard-coded.
- **Account reconciliation** (`reconcile_account_instrument`): settlement
  currency and fee group come from the account instrument view; contract
  type, value, value currency and multiplier must agree between the public
  and the account view, and a missing account view or fee group is a
  blocker. `fee_bps_for_group` turns OKX's signed rates (negative = paid)
  into a cost in bps and raises when the group or rate is missing.
- **Contract model gate** (`contract_model_blockers`): v1 prices only linear
  contracts whose value is in the base asset, settled in a currency listed in
  `OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES`, live, and more than 30 days from
  expiry. Anything else is a blocker until the model is extended explicitly.
- **Contract math**: base quantity = contracts × `ctVal` × `ctMult`;
  contracts for a base quantity round **down** to `lotSz` and return 0 below
  `minSz`, never up to an unapproved size; fill prices round to the tick
  against the trader.
- **Funding** (decision 2): OKX's answer is recorded as `rate_published`,
  `no_rate_published` or `request_failed`. `no_rate_published` is never read
  as "no funding". `resolve_funding_model` combines it with the operator's
  verified contract terms (`OKX_FUTURES_FUNDING_MODEL`): `none` only counts if
  OKX publishes no rate, `periodic` only if it does; any disagreement, a
  failed request or `unverified` is `UNKNOWN`, which phase C treats as a
  blocker for PAPER futures execution.
- **Data quality** (`assess_market_quality`): mark price and bid/ask must be
  present, not older than `OKX_FUTURES_MAX_MARKET_AGE_SECONDS`, not from the
  future beyond 5 s clock skew, mark within 100 bps of mid, and the funding
  request must not have failed. `usable=false` blocks entries in phase C.
- **Currency**: prices stay in the instrument's own price currency
  (`price_currency`, from the instrument family) and the settlement currency
  is a separate fact. Conversion into the USD PAPER ledger reuses the
  fail-closed USDC/USD path in phase C; no 1:1 assumption is made.
- **Persistence**: `PostgresFuturesMarketRepository` writes
  `futures_instrument_snapshots` (idempotent per fingerprint) and
  `futures_market_snapshots`. Phase C's maintenance worker
  (`app.workers.futures_paper`) writes them each cycle; see "Worker".

The SPOT PAPER venue (`PaperExecutionVenue`) still declares
`supported_market_types = {SPOT}` and refuses a FUTURES order with
`ExecutionVenueCapabilityError`. Futures PAPER orders go through the separate
futures PAPER engine (phase C, below), not through `ExecutionVenue`.
`create_execution_venue` still has no LIVE venue.

## Flags and settings

All default off or to the fail-closed value. None is set in
`/etc/tradingcenter/.env` by this change.

| Setting | Default | Meaning |
| --- | --- | --- |
| `OKX_HTTP_USER_AGENT` | `TradingCenter-ConnectivityCheck/1.0` | Sent on every OKX futures REST request; must not be empty. |
| `OKX_FUTURES_MARKET_DATA_ENABLED` | `false` | Allows the public futures client to be used by workers (phase C). Requires PAPER, `EXCHANGE_PROVIDER=paper`, `LIVE_TRADING_ENABLED=false`, https `OKX_API_URL`. |
| `OKX_FUTURES_ACCOUNT_READ_ENABLED` | `false` | Allows the signed read-only account client. Requires the market-data flag and all three credentials. |
| `OKX_FUTURES_SYMBOLS` | `BTC/USD:XPERP,ETH/USD:XPERP` | Internal futures symbols; only known ones are accepted. |
| `OKX_FUTURES_INSTRUMENT_PINS` | empty | Optional `SYMBOL=INSTRUMENT_ID` pins; a pin must still be live. |
| `OKX_FUTURES_MAX_MARKET_AGE_SECONDS` | `10` | Freshness limit for mark price and bid/ask. |
| `OKX_FUTURES_FUNDING_MODEL` | `unverified` | `unverified`, `none` or `periodic`, set only after the contract terms are verified. |
| `OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES` | empty | Settlement currencies verified for valuation in the USD ledger. Empty blocks every instrument. The verified X-Perps settlement for this account is `USDC` (account view). |
| `OKX_READONLY_API_KEY`, `OKX_READONLY_API_SECRET`, `OKX_READONLY_API_PASSPHRASE` | empty | Read-only credentials (`SecretStr`, never rendered). |
| `PAPER_FUTURES_EXECUTION_ENABLED` | `false` | Phase C: allowed, see "Futures PAPER settings". Gates OPEN/INCREASE only. |

## VPS verification

`backend/scripts/verify_okx_xperp_contracts.py` is a standalone, standard
library-only script. It sends GET requests only, to a fixed allow-list of
public endpoints and (with credentials) of read-only account endpoints:

- public: server time, FUTURES instruments, ticker, mark price, index ticker,
  funding rate, price limit, open interest, 5-level order book, position tiers
  (isolated and cross);
- account (signed): account config (`acctLv`, `posMode`, `perm` and a few
  other mode fields only; no uid, label or IP), account instruments, trade
  fee, leverage info, and the **count** of open FUTURES positions.

It never places orders, changes leverage or prints credential values: it
prints the credential variable *names* it used, and every string in the
output is scrubbed for the credential values. It sends the explicit
`User-Agent: TradingCenter-ConnectivityCheck/1.0` (OKX EEA answered 403 to
the default `Python-urllib` agent).

The deploy checkout `/opt/tradingcenter/app` stays on `main`. The script is
read with `git show` into a private temporary directory; the working tree is
not touched. (Before PR #421 was merged the 2026-10-22 run read it from the
feature branch `claude/adoring-pascal-q3ukwk`; since then it is on `main`.)

```bash
cd /opt/tradingcenter/app
git fetch origin main
install -d -m 700 /tmp/okx-xperp-verify
git show FETCH_HEAD:backend/scripts/verify_okx_xperp_contracts.py \
  > /tmp/okx-xperp-verify/verify.py
git status --short   # must print nothing
sudo python3 -I /tmp/okx-xperp-verify/verify.py \
  --env-file /etc/tradingcenter/okx-readonly.env \
  --output /tmp/okx-xperp-verify/report.json
```

The report answers the facts the PAPER contract model depends on: `ctType`
(linear or inverse), `ctVal`/`ctValCcy`/`ctMult`, `settleCcy`, `tickSz`,
`lotSz`, `minSz`, maximum leverage, expiry, maintenance-margin tiers, whether
a funding rate is published, the account's trade fee for the instrument
family, and `acctLv`/`posMode`. A missing funding-rate response is reported
as `no_funding_data`, which is **not** proof that the contract has no
funding; that must be confirmed against OKX's contract terms.

## What phase B does not do

(Historical: phase B scope as merged. Phase C has since added the items
marked "phase C" below, see "Futures PAPER execution (phase C)"; phase D is
partly done, see "Phases".)

- No futures PAPER execution, margin accounting, liquidation simulation,
  funding accrual or futures Risk Guard (phase C).
- No worker polls OKX futures data yet (phase C).
- No change to SPOT execution, Risk Guard, colony decisions, protective exits
  or learning. Agent decisions cannot produce a futures order.
- No research/backtest SHORT support; parked short candidates stay parked
  (phase D).
- No UI (phase E).
- No LIVE venue, no order endpoint, no private write endpoint.

## Futures PAPER execution (phase C)

Phase C adds a futures PAPER execution engine. It is a simulation in the
existing USD PAPER ledger: no OKX order, no private or write endpoint, no
LIVE venue. Nothing in the colony calls it.

| Module | Role |
| --- | --- |
| `app/services/futures_paper_types.py` | Shared types: requests, plans, results, ledger entry types, stable reject codes (`RejectCode`). |
| `app/services/futures_paper_model.py` | Pure, deterministic model (`futures-paper-model-v1`): FX, fill simulation, fees, PnL, margin, maintenance, liquidation price, health, funding amount, the execution plan. No I/O, no clock. |
| `app/services/futures_risk_guard.py` | Pure futures Risk Guard (`futures-risk-guard-v1`) and the valuation of open futures positions for equity and exposure. |
| `app/services/futures_paper_repository.py` | `PostgresFuturesPaperRepository`: row locks, atomic apply, funding, liquidation events, reconciliation. |
| `app/services/futures_paper_engine.py` | `FuturesPaperExecutionEngine`: `execute`, `accrue_funding`, `run_liquidations`. |
| `app/services/futures_paper_market_data.py` | Market inputs: `OKXFuturesMarketDataProvider` (public OKX endpoints through the phase B client, plus the USDC/USD oracle) and `FixtureFuturesMarketDataProvider` (tests). A missing input stays missing; no default is substituted. |
| `app/workers/futures_paper.py` | Maintenance worker (see "Worker"). |
| `scripts/futures_paper_reconcile.py` | Read-only reconciliation (see "Reconciliation"). |

Futures require `DATABASE_BACKEND=postgres`. The Supabase repositories are
unchanged and have no futures path.

### What phase C does not do

- No colony or agent integration: agent decisions cannot produce a futures
  order, and no API route or worker other than the maintenance worker calls
  the engine. The maintenance worker only liquidates existing positions; it
  never opens or increases one.
- No agent gets a futures permission; no automatic activation of anything.
- No LIVE venue, no OKX order endpoint, no private write call.
- No systemd unit for the worker in phase C. P10 (phase E) adds one that
  is installed but never enabled or started by a deploy step (see "Worker
  service (P10)"); installed on the VPS on 2026-10-25, not started.
- No UI (phase E, P9, not done). No research, backtest, walk-forward or
  learning for LONG/SHORT in phase C itself; phase D has since added the OKX
  history import (P7), strategy venue identity (P8a), backtest fees per venue
  (P8b) and a futures backtest engine (P8c1); validation wiring (P8c2) and
  futures learning are not merged.
- No `trades` rows and no `agent_decisions` rows for futures (see "Migration
  108"); SPOT learning, replay and the Strategy Advisor do not see futures.

### Capital model

- `paper_accounts.cash_balance_usd` is one cash pool for SPOT and FUTURES.
- Margin is **isolated per position**. OPEN/INCREASE reserves initial margin
  (notional at the fill prices / leverage) into
  `paper_accounts.reserved_margin_usd`; cash itself does not move.
  `free cash = max(0, cash_balance_usd - reserved_margin_usd -
  insolvency_deficit_usd)`: after an insolvency, later cash (for example a
  SPOT sale) repays the deficit before it can back any SPOT buy, futures
  margin or reproduction. Since P3 this is one function for SPOT and
  FUTURES (`app/services/paper_capital.py`, `free_cash_usd`), which also
  takes `min(0, futures unrealized PnL)`; with nothing reserved, no deficit
  and no futures loss it is exactly `cash_balance_usd`.
- An add needs `initial margin + taker fee <= free cash + min(0, summed
  futures unrealized PnL)`. Unrealized losses reduce what is available;
  unrealized gains are never usable. A maker rebate is never counted in
  advance.
- Fees, realized PnL, funding and the liquidation fee change
  `cash_balance_usd` directly, each as a ledger entry.
- A REDUCE of `f = closed / position contracts` releases
  `f x position initial margin` (rounded down); a CLOSE releases exactly the
  rest. Never more than the position owns.
- USD amounts are rounded to 8 decimals against the trader: cash effects
  down, reserved margin up, released margin down. The repository quantizes
  each ledger amount once, and the account and position deltas are the sums
  of the quantized entries.
- Futures trading fees are added to `cumulative_exchange_fee_usd` (a maker
  rebate adds 0) and slippage to `cumulative_slippage_cost_usd`, both
  informational and already inside cash. Funding goes to
  `paper_accounts.futures_funding_usd` (signed, informational), **not** to
  `cumulative_funding_fee_usd`, which equity refresh subtracts again as an
  external cost. AI costs are untouched.

SPOT uses free cash (identical to today while nothing is reserved):

- the colony Risk Guard context (`colony._risk_context`), the protective-exit
  Risk Guard context (`paper_protective_execution._risk_context`) and
  reproduction (legacy and lifecycle v1: `reproduction_waiting_for_cash`)
  read `cash - reserved` as cash; since P3 a colony entry also subtracts the
  agent's unrealized futures loss, refuses while a futures loss cannot be
  valued (`futures_valuation_unavailable`), counts futures notional on the
  same underlying asset toward `max_position_pct` and applies the agent's
  SPOT + FUTURES cap (`agent_combined_exposure_cap`), all only when the
  agent has futures positions (`docs/multi-venue-inventory.md`,
  "Gemensamt kapital och skydd (P3)");
- `PaperExecutionVenue` refuses a SPOT BUY whose notional plus PAPER fee
  exceeds free cash; with `reserved_margin_usd = 0` the check is skipped;
- the DB CHECK `reserved_margin_usd <= cash_balance_usd` (migration 107) is
  the backstop;
- `apply_fill` (SPOT) applies the fill's cash change to the **locked** cash
  value when it differs from the value the fill was computed from, so a
  concurrent futures fee, PnL or funding entry is not overwritten. Without
  futures the locked value always equals it and the fill's cash is written
  unchanged.

### Insolvency

A reduce, close, liquidation or funding payment can lose more than the
agent's free cash. Other positions' reserved margin is never consumed:

- `realized_pnl_usd` (and the cash ledger entries) record the **full** loss;
- the part not covered is booked as an `insolvency_deficit` ledger entry and
  added to `paper_accounts.insolvency_deficit_usd`;
- cash ends exactly at the reserved margin that remains.

An add that would end with cash below reserved margin is refused
(`insufficient_available_margin`).

### Futures in equity and exposure

`PostgresColonyRepository.get_futures_position_valuations` values each open
futures row at the latest `futures_market_snapshots` mark (LONG
`q x (mark - entry)`, SHORT `q x (entry - mark)`, price -> settle -> USD).
The mark and every FX quote must be no older than
`PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS`.

- `refresh_agent_equity`: `gross = cash + SPOT value + futures unrealized PnL
  - insolvency_deficit_usd`; `net = max(0, gross - external costs)` as
  before. When any open futures position of the agent has no usable mark or
  FX, the refresh is **skipped** and the previous equity stays (logged); a
  position is never valued at its entry price to hide a loss.
- `get_colony_total_exposure_usd` adds every open futures position's
  `conservative_notional_usd`: the fresh |notional at mark|, or when that is
  unavailable the largest of entry notional, margin x leverage and the last
  known (stale) mark notional. Never 0.
- Lifecycle: an agent with an open futures position is not flat; the colony
  does not close futures, so death waits until the position is closed or
  liquidated (`_close_all_positions_for_lifecycle`).
- Protective exits (`execute_paper_protective_exit`) ignore any row whose
  `market_type` is not SPOT.

FX limit: the valuation uses only quotes from
`PostgresColonyRepository.futures_fx_resolver`. `create_colony_repository`
and the futures worker set it (`usdc_fx_resolver`, the independent Kraken
USDC/USD oracle) only when `OKX_FUTURES_MARKET_DATA_ENABLED=true`; it knows
only USDC/USD and USD/USDC. Without it, or for any other currency, only
instruments priced and settled in USD can be valued; anything else fails
closed (equity refresh skipped, conservative notional, and the engine
refuses an add on another symbol while such a position is open,
`market_data_missing`). Marks are matched by symbol **and** instrument id.
For a risk-increasing add the other positions are valued no staler than
`PAPER_FUTURES_FX_MAX_AGE_SECONDS`; equity and exposure use the 120 s
reduce-fallback age.

### SPOT readers of `paper_positions`

Every `paper_positions` query was reviewed. These filter
`market_type = 'SPOT'` (they assume SPOT semantics: quantity x spot price,
long only):

| Reader | Where |
| --- | --- |
| `get_colony_total_exposure_usd` (SPOT part; futures added separately), `get_colony_exposure_by_symbol_usd` (correlation context), `get_position`, `get_open_positions`, `raise_research_atr_trailing_stop` (select and update), `get_realtime_open_positions`, `apply_fill` position lock, `assert_okx_paper_cutover_ready` (positions and unsettled orders, since P1), `assert_spot_positions_venue_compatible` (P1 two-way provider preflight) | `PostgresColonyRepository` |
| `get_overview` open positions | `PostgresDashboardRepository` |
| `_open_positions` | `PostgresAgentAdvisorRepository` |
| `get_timeline_decisions`, `get_open_positions` | `PostgresAgentReplayRepository` |
| `get_paper_parent_epoch_targets` | `PostgresLearningAnalysisRepository` |

These intentionally still count futures rows:

| Reader | Why |
| --- | --- |
| `autonomous_trader_repository._require_flat_and_running` | An open futures position means the agent is not flat. |
| `paper_activation` open-position counts (activation and revocation) | Same: any open position blocks. |
| `apply_fill` SPOT close (`delete ... where agent_id and symbol`) | Unfiltered but cannot match: futures symbols contain `:`. |

### Readers of `trades`, `position_episodes` and `execution_fills` (P6)

Every reader of these tables in `app/` and `scripts/` now either filters
`market_type = 'SPOT'` (learning, replay, the dashboard's trade list, the
advisor's execution view, Agent #1's entry count, the analysis scripts) or
is market-neutral on purpose (one decision's provenance, one order's fills,
trades by id from SPOT-only learning outcomes, the per-agent cooldown).
`backend/tests/test_market_type_readers.py` enforces it for every new
reader. Full list: `docs/multi-venue-inventory.md`, "Marknadstypsfilter för
läsare (P6)".

### Currency

- Prices stay in the instrument's `price_currency`; PnL, fees, funding and
  margin are computed in its `settle_currency` and converted to USD with an
  explicit, timestamped `FxQuote`. Different price and settle currencies need
  an explicit quote (`fx_rate_missing` otherwise).
- Identity conversion only for the same currency code. USD is not USDC.
- Conversion is sign-aware and conservative: direct pair, a gain at the bid
  and a cost at the ask; reverse pair, a gain divided by the ask and a cost
  by the bid. Margin requirements are costs.
- USDC/USD (and its inverse) comes only from the existing independent oracle
  (`paper_usdc_fx.USDCUSDOracle`, Kraken). An unavailable rate, or any
  currency other than USD and USDC, leaves the quote missing.
- FX age: `PAPER_FUTURES_FX_MAX_AGE_SECONDS` for adds and funding;
  `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS` for reduces, closes,
  liquidation and health. Older -> `fx_rate_stale`.
- Every ledger entry stores the FX it used (pair, direction, rate, bid, ask,
  observed_at, source) in `fx`.
- `liquidation_price_usd` and `average_entry_price_usd` are filled from USD
  values only; a non-USD price is never relabelled as USD (CHECK).

### Execution model

- **Market orders walk the book**: asks for a BUY, bids for a SELL, level by
  level up to the requested contracts. Each level is one fill. Liquidity
  beyond the book depth is not assumed.
- **Slippage**: each level price is moved against the trader by
  `PAPER_FUTURES_SLIPPAGE_BPS` and rounded to the tick against the trader.
  `slippage_cost_usd` is informational (already in the price).
- **Lot sizes**: the request must be a positive multiple of `lotSz`; an add
  must be at least `minSz`; a reduce may leave any lot multiple; CLOSE is the
  full position. Each fill is floored to a lot multiple.
- **IOC partial fills**: what the book cannot fill is cancelled, never left
  resting. The order goes `submitted -> partially_filled -> cancelled`
  (`ioc_remainder_not_filled`); a full fill goes `submitted -> filled`.
- **Top-of-book fallback**: for a REDUCE or CLOSE with no usable order book,
  one fill at the fresh ask/bid with slippage, for the full size, when
  `PAPER_FUTURES_ALLOW_TOP_OF_BOOK_FILL` is true. Since P4 (owner's decision
  2026-10-24) an add never uses it: without a fresh order book an add is
  `no_liquidity`.
- **`LIMIT_IOC`**: fills only at levels at or better than the limit (on the
  tick), never worse than the limit; a non-marketable limit is refused
  (`resting_limit_orders_not_simulated`).
- **Reduce fallback** (REDUCE, CLOSE, liquidation): fresh book, else fresh
  top of book, else the mark price if not older than
  `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS` (120 s) with
  `PAPER_FUTURES_REDUCE_FALLBACK_SLIPPAGE_BPS` (25 bps), else
  `reduce_price_unavailable`. A price is never invented.
- **Adds** need a usable market (`assess_market_quality`) and a fresh order
  book with depth.
- **Fees**: every simulated fill is a taker fill. The fee math supports maker
  fills and a negative maker rate (rebate), but the simulator never produces
  one (no resting orders). Fees are required for **every** fill, reduces
  included: unverified fees (`fee_schedule_unverified`) also block a reduce
  and make liquidation health unknown.
- **PnL**: average entry (native) is the contract-weighted average on an add
  and unchanged by a reduce. Realized PnL per closing fill: LONG
  `q x (price - entry)`, SHORT `q x (entry - price)`; `q` = contracts x
  `ctVal` x `ctMult`.
- An add on an existing position must use the same instrument, currencies,
  contract size and metadata fingerprint as the position
  (`contract_model_blocked`); a reduce only needs the same instrument,
  currencies and contract size. INCREASE keeps the position's leverage.

### Futures Risk Guard

Two stages. Risk-reducing operations (REDUCE, CLOSE, liquidation) pass both
whatever the flag, permission, agent status, halt or pause: a position is
never trapped. They still need valid lot sizes, verified fees and a
non-invented price.

Pre-trade (`evaluate_futures_pre_trade`, before the lock), for OPEN/INCREASE
in this order:

1. no LIVE request (`live_futures_not_supported`), FUTURES market type,
   positive contracts, a liquidation only reduces;
2. `PAPER_FUTURES_EXECUTION_ENABLED` (`paper_futures_execution_disabled`);
3. agent `active`, `paper` mode, lifecycle not RETIRED/DEAD
   (`agent_not_active`), not halted (`execution_halted`), PAPER entries not
   paused (`paper_entries_paused`, from `paper_entry_control`; a missing row
   counts as paused);
4. net equity > 0;
5. OPEN has a leverage; the operator permission allows FUTURES, the
   direction (LONG and SHORT separately), the symbol and the leverage;
6. instrument metadata, no contract blockers, published position tiers,
   verified fees, known funding model, a market snapshot;
7. OPEN leverage <= the effective cap;
8. market quality usable.

Plan stage (`evaluate_futures_plan`, inside the agent lock, on the locked
account and positions), in this order:

1. agent gate again, net equity > 0;
2. leverage between 1 and the effective cap;
3. the plan and the locked positions agree (`stale_position_state`); every
   open futures position has a mark (`market_data_missing`);
4. the agent's existing entry protections (P3): the SPOT Risk Guard
   context built as the colony builds it (`entry_protections_missing`
   without it), Agent #1 refused (`autonomous_policy_futures_unsupported`),
   then `risk.evaluate_entry_protections`: recovery lifecycle, colony daily
   loss, drawdown, cooldown (a futures fill counts as a trade), colony
   exposure with its price-age gate, each with the SPOT reason code;
5. operator permission with the resulting position notional
   (`position_notional_cap`);
6. genome `max_position_pct` (same key and default `0.20` as the SPOT Risk
   Guard) x net equity x the recovery sizing cap (PROBATION 0.25, drawdown,
   reactivation; 1 under the legacy policy) >= the resulting position
   **notional** plus the SPOT notional on the same underlying asset
   (`SpotExposure.by_underlying`);
7. initial margin + fee <= free cash + min(0, futures unrealized PnL), and
   reserved after <= cash (`insufficient_available_margin`);
8. margin utilization after (`reserved after / net equity`) <= the
   permission's `max_margin_utilization_pct` (`margin_utilization_cap`);
9. combined gross exposure: SPOT notional + |other futures notional at mark|
   + resulting position notional <= net equity x
   `PAPER_FUTURES_MAX_COMBINED_EXPOSURE_PCT` (`combined_exposure_cap`).

Since P4 the plan stage also applies the market-risk caps
(`FuturesMarketLimits`, `evaluate_market_risk`, right after the entry
protections; `market_limits_missing` without them): spread <= 10 bps
(`spread_above_cap`), planned average fill vs mid <= 20 bps
(`slippage_above_cap`), the funding rate the position's side pays <= 0.1 %
per period (`funding_rate_above_cap`; a `periodic_verified` model without a
published rate is `funding_rate_unknown`) and the liquidation price at least
15 % from mark (`position_below_maintenance_margin`; an unknown price fails
closed except for a LONG at leverage <= 1, which cannot be liquidated). The
approved decision (pre-trade, plan, entry protections, market risk) is
stored on the order's `submitted` event under `risk.risk_guard`. Contract and
values: `docs/multi-venue-inventory.md`, "Marknadsrisk på futures-ökningar
(P4)".

The combined cap is checked on futures adds. A SPOT buy is bounded by the
existing colony total-exposure cap, whose `colony_total_exposure_usd` now
includes the futures notional (see "Futures in equity and exposure"), and
since P3 also by the agent's own combined cap whenever the agent has futures
positions (`agent_combined_exposure_cap`).

Every cap applies to **notional, never to margin**: leverage never enlarges
an exposure limit, it only reduces the capital tied up. The effective
leverage cap is `min(3, permission max_leverage, instrument max leverage,
tier max leverage when published)`; 3 is `FUTURES_LEVERAGE_HARD_CAP`.

The model adds its own checks inside the lock (identity, linear contract,
lot sizes, fees, funding model, tiers, FX, liquidity, margin). Every refusal
has a stable code from `RejectCode`.

### Idempotency, transactions and restart

- `lock_agent` opens one connection and one transaction and locks the
  agent's `paper_accounts` row, then every FUTURES `paper_positions` row of
  the agent, `FOR UPDATE`. The SPOT `apply_fill` also locks the account row
  first, so the two paths serialize and never deadlock.
- The plan is computed **inside** the lock from the locked state, then the
  plan-level Risk Guard, then `apply`. `apply` re-checks that the locked
  position (side, contracts, episode, margin) equals the plan's
  `position_before` (`stale_position_state`) and that the ledger sums match
  the plan.
- One request has one `idempotency_key`; `client_order_id =
  paper-futures:<key>`, unique per `exchange = 'paper_futures'`. The same key
  replays the stored result without writing; the same key with a different
  request (`request_fingerprint`, sha256 of the canonical request; the free
  text `reason` is excluded) is `idempotency_key_reused_with_different_request`.
- An exception rolls back everything. A crash before commit leaves nothing;
  a retry executes cleanly. A crash after commit replays.
- Order events (`execution_order_events`, source `paper_futures_execution`,
  `source_event_id = <client_order_id>:<status>`) pass
  `validate_execution_order_status_transition`.
- A refused request is stored as a `rejected` execution order with a
  `rejected` event (`details.code`) only when it has a decision identity (or
  is a liquidation) and its instrument, leverage and contract size are known;
  otherwise nothing is written and the result has an empty `order_id`. A
  stored rejection is replayed for the same key, also when its cause (for
  example stale data) has passed: a new attempt needs a new key.
- DB backstops map to codes: the `PAPER_ENTRY_PAUSED` trigger to
  `paper_entries_paused`, the cash/reserved CHECKs to
  `insufficient_available_margin`.

### Funding

- Accrues only when `OKX_FUTURES_FUNDING_MODEL=periodic` and the resolved
  model is `periodic_verified`. `none` accrues nothing; `unknown` blocks adds
  (`funding_model_unknown`) but not reduces.
- Per futures position episode (open, or closed within the last 7 days,
  `list_funding_targets`), every funding time OKX announced
  (`next_funding_at` of a `rate_published` snapshot) after the latest
  settled funding time of the episode (or its open time) and not after its
  close (or now), in order. A position closed after a funding time but
  before the worker settled it still pays or receives that funding.
- Amount: `-sign x q(T) x mark(T) x rate`, sign +1 LONG, -1 SHORT (a positive
  rate makes LONG pay and SHORT receive). `q(T)` is rebuilt from the
  episode's fills with `filled_at <= T`; `mark(T)` is the latest stored mark
  in `[T - PAPER_FUTURES_FUNDING_MARK_MAX_GAP_SECONDS, T]`; the rate is from
  the latest snapshot observed no later than `T` that announced `T`. A
  missing mark or rate is reported and retried later; the remaining times of
  that position wait (funding stays in order).
- Idempotency: ledger `event_key = funding:<episode>:<T in UTC>` (unique, insert on
  conflict do nothing) and `unique (position_episode_id, funding_time)` in
  `futures_paper_funding_events`. Applying twice is a no-op.
- A payment beyond free cash follows "Insolvency" (entry
  `<event_key>:insolvency`).
- Funding does not depend on `PAPER_FUTURES_EXECUTION_ENABLED`.

### Liquidation

- Health (`position_health`): `position equity = initial margin + unrealized
  PnL at mark`; maintenance margin = notional at mark x the tier's
  maintenance-margin rate. Liquidatable when `equity <= maintenance + the
  estimated taker fee to close`. The mark must be within
  `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS`; a missing mark, metadata,
  tiers, fees or FX makes health `unknown`, reported and never treated as
  healthy or liquidated.
- **Full** liquidation by default. **Partial** only when the position is
  above the lowest tier and cutting it (lot-floored) into a lower tier leaves
  a remainder whose proportional equity exceeds its maintenance margin plus
  close fee at that tier. When the book fills less than the whole position,
  the event is recorded as `partial` (what happened) and the rest is
  liquidated in a later cycle with the next sequence.
- A failure on one position (rolled back) is reported as `failed` and never
  stops the check of the other positions.
- Executed as CLOSE/REDUCE with `origin = 'liquidation'`, no decision, the
  idempotency key `liquidation:<episode>:<n>` (`n` = earlier liquidations of
  the episode), through the same apply path, in the same transaction as its
  `futures_paper_liquidations` row (`unique (position_episode_id,
  sequence)`). The decision is re-made inside the lock from the locked
  position. A restart cannot liquidate twice.
- `PAPER_FUTURES_LIQUIDATION_FEE_RATE` (default 0) adds a `liquidation_fee`
  entry.
- The stored `liquidation_price_native` (LONG `(qE - M) / (q(1 - mmr))`,
  SHORT `(M + qE) / (q(1 + mmr))`, `M` = margin in the price currency) is
  informational; the monitor decides on health, not on that price.
- Liquidation does not depend on the flag or on a permission.

### Stop-loss and take-profit (P5)

Migration 110. Contract and tests: `docs/multi-venue-inventory.md`,
"Stop-loss och take-profit för futures (P5)".

- An OPEN must carry a stop-loss (`stop_loss_required`); the levels are
  `FuturesOrderRequest.stop_loss_price_native` / `take_profit_price_native`
  in the price currency and are stored on the position
  (`paper_positions.stop_loss_price_native`, `take_profit_price_native`).
  The plan stage checks LONG `liquidation < stop-loss < mark < take-profit`,
  SHORT mirrored (`protective_levels_invalid`; take-profit optional). An
  INCREASE without levels keeps the position's, with levels replaces them; a
  REDUCE/CLOSE never carries levels (`invalid_intent`) and keeps them.
- `run_protective_exits` (worker, before the liquidation monitor, isolated
  from it) closes the whole position when **mark** reaches the stop-loss or
  take-profit: `origin = 'protective_exit'`, no decision, idempotency key
  `protective_exit:<episode>:<contracts>`, trigger re-checked inside the
  agent lock, the trigger stored on the order (`risk.protective_exit`). It
  needs no flag, permission or decision. A mark missing or older than
  `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS` is reported `unknown` and
  never triggers. Callers cannot submit a protective exit.
- Every futures fill stores the `futures_market_snapshots.id` it was priced
  from (`execution_fills.futures_market_snapshot_id`), when the provider
  stored one.

### Worker

`python -m app.workers.futures_paper` (from `backend/`). Requires
`DATABASE_BACKEND=postgres` and `OKX_FUTURES_MARKET_DATA_ENABLED=true` (which
itself requires PAPER, `EXCHANGE_PROVIDER=paper` and LIVE off). Each cycle
(15 s pause between cycles) it records an OKX instrument snapshot (the
account view when `OKX_FUTURES_ACCOUNT_READ_ENABLED`, else the public one)
and a public market snapshot per
`OKX_FUTURES_SYMBOLS` symbol (funding and equity valuation read those rows);
it then runs funding accrual (also for episodes closed within the funding
look-back, so it runs even when nothing is open) and, when futures positions
are open, the stop-loss/take-profit monitor (P5) and then the liquidation
monitor, whatever `PAPER_FUTURES_EXECUTION_ENABLED`
says, so an open position is never left unmonitored. The two steps are
isolated: a failing funding run never skips the liquidation check. It opens and increases nothing. It also
refuses to start without `PAPER_FUTURES_WORKER_ENABLED=true`. As of
2026-10-25 its unit is installed on the VPS but not enabled or started; an open position is
monitored only while this worker runs.

### Worker service (P10)

P10 makes the worker a pinned, watched service without starting it.

| Part | What it does |
| --- | --- |
| `PAPER_FUTURES_WORKER_ENABLED` (default `false`) | The worker refuses to start without it, before it builds a client, engine or repository. It requires `OKX_FUTURES_MARKET_DATA_ENABLED=true` (which itself requires simulated PAPER and LIVE off). `PAPER_FUTURES_EXECUTION_ENABLED` now requires it: no futures add without the worker that settles funding and runs the stop-loss/take-profit and liquidation monitors. It gates no reduce, close, funding or liquidation. |
| `deploy/systemd/tradingcenter-futures-paper.service` | `python -m app.workers.futures_paper` as `andre`, `Restart=always`, `RestartSec=5`; like every worker the base unit points at the app checkout and the release drop-in wins. |
| `sudo bash deploy/setup-futures-paper-worker.sh <40-hex-sha>` | Root. Refuses an unstaged release and a running unit (that moves with `worker_release_switch.py`). Installs the unit, writes `tradingcenter-futures-paper.service.d/90-tradingcenter-release.conf` pinning the release (`WorkingDirectory`, `PYTHONPATH`, `ExecStart`), runs `daemon-reload` and prints `FUTURES_WORKER_INSTALLED <sha> (not enabled, not started)`. It never enables or starts the unit and changes no migration, `.env`, flag or permission (`backend/tests/test_futures_paper_activation_guards.py`). |
| Worker watchdog (`app.workers.watchdog`) | Watches and restarts `tradingcenter-futures-paper.service` only while `PAPER_FUTURES_WORKER_ENABLED` is set (`configured_worker_units`), so it never starts the installed unit on its own. With the flag it also reports each `OKX_FUTURES_SYMBOLS` symbol's latest `futures_market_snapshots` row as `futures_market_snapshot` freshness (stale after 180 s, i.e. twelve missed 15 s cycles); a stale snapshot fails the watchdog run without a restart, like the SPOT freshness checks. |
| `deploy/bootstrap-vps.sh` | The unit is in the versioned manifest: a fresh bootstrap installs it and `--verify-only` checks an installed copy for drift, but it is never in the `enable --now` list. |
| `deploy/worker_release_switch.py` | `tradingcenter-futures-paper` is on the allow-list; it switches the unit once it runs (the switch requires a running, pinned unit). The root-owned copy `/usr/local/sbin/tradingcenter-worker-switch` must be reinstalled after this change (`docs/worker-release-operations.md`). |

Starting the worker is not part of P10 and needs the owner's decision: set
`OKX_FUTURES_MARKET_DATA_ENABLED=true` and `PAPER_FUTURES_WORKER_ENABLED=true`
in `/etc/tradingcenter/.env` (optionally `OKX_FUTURES_ACCOUNT_READ_ENABLED`
with the read-only credentials), restart the services that read the changed
`.env` values, then `sudo systemctl enable --now
tradingcenter-futures-paper.service` and check the journal for `started
… live_authority=false`. With no futures position it only records OKX
snapshots and finds no funding to settle. Stopping it: `sudo systemctl
disable --now tradingcenter-futures-paper.service`, then remove the flag so
the watchdog stops restarting it.

### Reconciliation

```bash
$PY scripts/futures_paper_reconcile.py [--agent-id <agent_id>]
```

Read-only; prints `{"discrepancies": [...], "ok": ...}` as JSON and exits 1
when there are discrepancies. It never writes, repairs or resets. Kinds:

| Kind | Meaning |
| --- | --- |
| `reserved_margin_mismatch` | `reserved_margin_usd` != sum of the agent's open futures `initial_margin_usd`. |
| `position_fills_mismatch` | An open position's contracts or base quantity != the signed sum of its episode's fills. |
| `position_margin_ledger_mismatch` | An open position's `initial_margin_usd` != its margin ledger sum. |
| `position_on_closed_episode` | An open position row points at a closed episode. |
| `closed_episode_residual_margin` | A closed futures episode's margin ledger does not sum to 0. |
| `open_episode_without_position` | An open futures episode has no position row. |

### Migration 108

`backend/postgres/migrations/108_futures_paper_execution.sql`, additive; every
existing row satisfies every new CHECK as it is. Applied on the VPS on
2026-10-24 with the owner's approval (ledger `applied`).

| Table | Change |
| --- | --- |
| `paper_accounts` | `insolvency_deficit_usd` (>= 0), `futures_funding_usd` (signed, informational). |
| `paper_positions` | `price_currency`, `settle_currency`, `average_entry_price_native`, `liquidation_price_native`, `last_funding_at`. SPOT rows keep them NULL; FUTURES rows need the currencies and a positive native entry price. `liquidation_price_usd` only when the price currency is USD and equal to the native price. For FUTURES rows `quantity` is the base quantity. |
| `execution_orders` | `origin` (`agent_decision` or `liquidation`; a liquidation is FUTURES and reduce-only), `request_fingerprint` (64 hex for FUTURES, NULL for SPOT). `decision_id` nullable **only** for FUTURES liquidation orders (CHECK). |
| `execution_fills` | `origin`, `liquidity_role`, `price_currency`, `settle_currency`, `fill_price_native`, `fee_native`; NULL for SPOT, required for FUTURES. `decision_id` nullable only for FUTURES liquidations. A trigger requires a futures fill to carry its order's identity. |
| `futures_paper_ledger_entries` | New, append-only. `trading_fee`, `realized_pnl`, `funding`, `liquidation_fee` (cash), `margin_reserve` (> 0), `margin_release` (< 0), `insolvency_deficit` (> 0). Unique `event_key`; `fx` and `details` jsonb. |
| `futures_paper_funding_events` | New, append-only; `unique (position_episode_id, funding_time)`, one ledger entry each. |
| `futures_paper_liquidations` | New, append-only; `unique (position_episode_id, sequence)`; `full` liquidates all contracts. |

Decisions:

- A maker rebate is stored as `execution_fills.exchange_fee_usd = 0` (its
  `>= 0` CHECK is kept); the signed fee lives in `fee_native` and in a
  `trading_fee` ledger entry, which may be positive only for a maker fill.
- No `trades` rows for futures in phase C: `trades` feed SPOT learning;
  futures learning is phase D. No `agent_decisions` rows either.
- Position episodes for futures are `FUTURES`, venue `okx`, with the
  instrument id; futures orders and fills use `exchange = 'paper_futures'`.

It was applied with the ledger-safe command (`docs/migration-ledger-legacy.md`):

```bash
--apply-explicit 108_futures_paper_execution.sql --acknowledge-legacy-ledger
```

### Migration 110

`backend/postgres/migrations/110_futures_protective_exits.sql` (P5),
additive; every existing row satisfies every new CHECK as it is.

| Table | Change |
| --- | --- |
| `paper_positions` | `stop_loss_price_native`, `take_profit_price_native` (> 0, FUTURES only). |
| `execution_orders` | `origin` also `protective_exit` (FUTURES, reduce-only); `decision_id` nullable for FUTURES `liquidation` and `protective_exit`. |
| `execution_fills` | Same `origin` and `decision_id` rules; `futures_market_snapshot_id` (FK `futures_market_snapshots`, FUTURES only). |

Applied on the VPS on 2026-10-24 19:21 CEST (= 17:21:10Z, ledger `applied`, confirmed by inventory #90) with the owner's
approval and
`--apply-explicit 110_futures_protective_exits.sql --acknowledge-legacy-ledger`,
before the futures engine has a caller (it still has none).

### Futures PAPER settings

All off or fail-closed by default; none is set in `/etc/tradingcenter/.env`
by this change. Current (2026-10-25, inventory #90): only the two fee rates
are set in production (maker 0.0002, taker 0.0005, owner-approved);
`PAPER_FUTURES_EXECUTION_ENABLED` and `PAPER_FUTURES_SLIPPAGE_BPS` are
unset. Validated at startup (`Settings._validate_paper_futures_execution`).

| Setting | Default | Bounds / meaning |
| --- | --- | --- |
| `PAPER_FUTURES_EXECUTION_ENABLED` | `false` | Allowed only with `EXECUTION_MODE=paper`, `EXCHANGE_PROVIDER=paper`, `LIVE_TRADING_ENABLED=false`, `OKX_FUTURES_MARKET_DATA_ENABLED=true` and `OKX_FUTURES_ACCOUNT_READ_ENABLED=true` (settlement currency and fee group come from the account view). Gates OPEN/INCREASE only; reduces, closes, funding and liquidation never depend on it. |
| `PAPER_FUTURES_MAKER_FEE_RATE` | unset | -0.001..0.01, fraction of notional; negative = rebate. Unset = unverified. |
| `PAPER_FUTURES_TAKER_FEE_RATE` | unset | 0..0.01. Unset (or maker unset) = `fee_schedule_unverified`, which blocks every futures fill. Since P8b also the fee of OKX FUTURES research backtests; unset refuses them (`app/services/backtest_fees.py`). |
| `PAPER_FUTURES_SLIPPAGE_BPS` | `5` | 0..500. |
| `PAPER_FUTURES_REDUCE_FALLBACK_SLIPPAGE_BPS` | `25` | 0..500. |
| `PAPER_FUTURES_REDUCE_FALLBACK_MAX_AGE_SECONDS` | `120` | > 0, <= 86400. Mark/FX age for reduces, liquidation health and equity valuation. |
| `PAPER_FUTURES_FX_MAX_AGE_SECONDS` | `30` | > 0, <= 86400. FX age for adds and funding. |
| `PAPER_FUTURES_FUNDING_MARK_MAX_GAP_SECONDS` | `300` | > 0, <= 86400. |
| `PAPER_FUTURES_LIQUIDATION_FEE_RATE` | `0` | 0..0.05. |
| `PAPER_FUTURES_ALLOW_TOP_OF_BOOK_FILL` | `true` | Top-of-book fill for a reduce or close when no order book is available. Adds always need a book (P4). |
| `PAPER_FUTURES_MAX_SPREAD_BPS` | `10` | > 0, <= 10 (P4; can only tighten). |
| `PAPER_FUTURES_MAX_SLIPPAGE_BPS` | `20` | > 0, <= 20: planned average fill vs mid, against the trader. |
| `PAPER_FUTURES_MAX_PAYING_FUNDING_RATE` | `0.001` | 0..0.001 per funding period, for the side that pays. |
| `PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT` | `0.15` | >= 0.15, < 1: liquidation price vs mark after the add. |
| `PAPER_FUTURES_MAX_COMBINED_EXPOSURE_PCT` | `1.0` | > 0, <= 1. Can only tighten; leverage never enlarges exposure. |

Enabling the flag does not let any agent trade futures: that also needs an
operator permission (`--operator-approved`), verified fees, a verified
funding model and settle currency, and a caller, which phase C does not have
(still none on 2026-10-25).

### Limitations vs real OKX

- No insurance fund and no auto-deleveraging (ADL); a loss beyond the
  position's margin becomes an insolvency deficit instead.
- Isolated margin per position only; no cross margin, no margin transfer
  between positions, no margin add/remove.
- One position per agent and instrument (net mode at agent level); no
  hedge mode.
- The stored liquidation price is informational; the simulated liquidation
  fills at the book/quote/mark fallback price with slippage, which is not
  guaranteed to equal OKX's liquidation or bankruptcy price.
- Liquidation runs only when the worker runs (15 s pause between cycles) and with fresh
  data; between cycles, or while health is unknown, a position can fall
  further than OKX would allow.
- Funding is converted with the FX available at accrual time, not at the
  funding time. Funding that fell due before a close is settled after the
  close only within 7 days of it (`FUNDING_SETTLEMENT_LOOKBACK_DAYS`).
- No resting orders: every simulated fill is taker; `LIMIT_IOC` only.
- Book depth is the 5-level snapshot the worker/provider reads; size beyond
  it is not filled. The top-of-book fallback (reduces only) fills the full
  size at one price.
- Fee rates are operator settings, not read per order from OKX; no VIP
  tiers.
- Maintenance-margin tiers, contract terms and leverage limits come from the
  latest OKX read, not from the time the position was opened.
- Valuation without a FX resolver covers only USD-priced, USD-settled
  instruments (see "Futures in equity and exposure").
- Risk caps use `agents.net_equity_usd`, which stays at its previous value
  while an equity refresh is skipped.

The research backtest engine (`app/services/futures_backtest.py`, P8c1,
`docs/multi-venue-inventory.md`, "Futures- och SHORT-backtest (P8c1)")
reuses the same contract math but is not the PAPER engine: it fills at the
signal candle's close with adverse slippage (no order book), decides
stop-loss, take-profit and liquidation on mark candles, loses the isolated
margin on liquidation and reports in the price currency without settlement
FX (`assumptions.settlement_fx = not_applied`; the X-Perps settlement is
USDC, which is not USD). The engine reads no database; wiring it into
candidate validation, walk-forward and checkpoints is P8c2 (PR #451,
merged, a manual script, not a deployed service). Historical (until
2026-10-24): no OKX history had been imported and no real OKX futures
backtest had run. Current (2026-10-25): the P7 history is imported (each
import the owner's decision per run) and P8c2 has run twice on candidate
`37cb374d` (gate not passed; see the status section at the top).

Since P8a (migration 112) every strategy version carries a venue and market
type, and the Promotion Gate and a `champion_history` trigger refuse a
futures Champion (`futures_champion_requires_owner_decision`) and a Champion
of another venue or market type (`champion_market_mismatch`)
(`docs/architecture.md`, Promotion Gate v2; `docs/multi-venue-inventory.md`,
"Börs och marknadstyp på strategier (P8a)").

## Future LIVE design (documented, not activated)

OKX keeps one net position per instrument (`net_mode`) while TradingCenter
keeps one virtual position per agent. A future LIVE path needs a central
position manager that nets agent intents into one exchange order, checks
conflicts before submission, reconciles against the exchange's actual net
position, and attributes fills and costs back to agents so that one agent's
order never closes another agent's position. None of this is implemented or
enabled; LIVE remains locked.
