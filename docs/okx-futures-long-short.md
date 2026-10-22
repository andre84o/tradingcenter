# OKX EEA X-Perps: FUTURES LONG/SHORT

Status: **phase B merged and deployed (migration 107 applied); phase C
implemented on branch `claude/adoring-pascal-q3ukwk`, in review, not merged
and not deployed.** Nothing in this document enables futures trading: every futures
flag is off by default, no agent has a futures permission, and LIVE stays
locked.

This document is the contract for extending TradingCenter from long-only spot
to `SPOT | FUTURES` with `LONG | SHORT` positions on OKX EEA X-Perps. It is an
extension of the existing colony, Risk Guard, research and learning stack,
not a separate trading system.

## Phases

| Phase | Scope | Status |
| --- | --- | --- |
| A | Architecture review and plan | Done (approved 2026-10-22) |
| B | Domain model, migration 107, agent trading permissions, OKX futures read-only adapter, VPS verification script | Merged (PR #421) and deployed; contract terms verified from the VPS 2026-10-22 |
| C | Futures PAPER execution, margin/PnL, funding, liquidation, futures Risk Guard, shared capital base, SPOT isolation, maintenance worker (migration 108) | Implemented on branch, in review; not merged, not deployed |
| D | Research/backtest/walk-forward and learning for LONG/SHORT | Not started |
| E | UI, regression tests, deployment plan | Not started |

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
  The account view is authoritative (`reconcile_account_instrument`); the USD
  PAPER ledger must therefore value USDC through the existing fail-closed
  USDC/USD path, never 1:1. Without the account view, settlement is
  unverified and futures stay blocked.
- Funding exists and must be simulated: `OKX_FUTURES_FUNDING_MODEL=periodic`
  is the matching setting for phase C.
- The fee comes from the instrument's fee group (`fee_bps_for_group`); the
  top-level maker/taker fields of the trade-fee response are empty for
  X-Perps. Slippage is not verified by this report and will come from the
  order book in phase C, not from an assumed figure.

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

Capital: futures margin will be reserved from the agent's existing PAPER cash
(decision 3). The DB constraint makes reserved margin a part of cash, never an
addition to it, so the same dollar cannot back a spot buy and a futures
margin. Phase C makes the spot entry sizing subtract reserved margin; until
then it is always 0.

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
  `futures_market_snapshots`. No worker writes them yet (phase C).

The PAPER venue (`PaperExecutionVenue`) declares `supported_market_types =
{SPOT}`, so a FUTURES order fails with `ExecutionVenueCapabilityError` until
phase C adds futures execution. `create_execution_venue` still has no LIVE
venue.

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
| `PAPER_FUTURES_EXECUTION_ENABLED` | `false` | Allows risk-increasing futures PAPER orders. Refused at startup unless PostgreSQL, simulated PAPER with LIVE off, both OKX futures flags, `PAPER_FUTURES_MAINTENANCE_ENABLED`, a verified `OKX_FUTURES_FUNDING_MODEL` and `OKX_FUTURES_VERIFIED_SETTLE_CURRENCIES` are set. Even then an agent needs a permission row. Exits, funding and liquidation of open positions do not depend on it. |
| `PAPER_FUTURES_MAINTENANCE_ENABLED` | `false` | Runs `tradingcenter-futures-paper.service` (mark-to-market, funding, liquidation). Requires `OKX_FUTURES_MARKET_DATA_ENABLED`. Must stay on while any futures PAPER position is open. |
| `PAPER_FUTURES_MAINTENANCE_INTERVAL_SECONDS` | `15` | Maintenance cycle (≥ 5). |
| `PAPER_FUTURES_MAX_GROSS_EXPOSURE_MULTIPLE` | `1.0` | Σ spot value + Σ futures notional ≤ multiple × agent equity; range [1, 3]. |
| `PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT` | `0.20` | Estimated liquidation price at least this far from mark for an entry. |
| `PAPER_FUTURES_STRESS_MOVE_PCT` | `0.15` | An adverse move of this size must not make the resulting position liquidatable. |
| `PAPER_FUTURES_REDUCE_MAX_QUOTE_AGE_SECONDS` | `30` | Oldest book/quote a REDUCE/CLOSE or liquidation may use; older defers. |
| `PAPER_FUTURES_FX_MAX_AGE_SECONDS` | `30` | Oldest USDC/USD quote any futures booking may use. |
| `PAPER_FUTURES_MAX_BOOK_PARTICIPATION` | `0.25` | Share of each book level an order may take (liquidation: whole level). |
| `PAPER_FUTURES_EXTRA_SLIPPAGE_BPS` | `0` | Extra adverse slippage on top of the book walk. |
| `PAPER_FUTURES_BOOK_LEVELS` | `20` | Order book depth read from OKX. |
| `OKX_FUTURES_TERMS_REFRESH_SECONDS` | `600` | How long verified contract terms are reused before re-reading OKX. |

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
read from the branch with `git show` into a private temporary directory; the
working tree is not touched:

```bash
cd /opt/tradingcenter/app
git fetch origin claude/adoring-pascal-q3ukwk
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

## Phase C: execution model

Status: **implemented on branch `claude/adoring-pascal-q3ukwk`, in review;
not merged, not deployed** (migration `108_futures_paper_execution.sql` not
applied on the VPS). Phase B (migration 107) is merged and deployed. Phase C builds the futures PAPER execution capability; it does not
give any agent the right to use it.

### Units and currencies

- Prices (`entry_price`, fills, mark, index, book) are in the instrument's
  price currency (`USD` for X-Perps).
- One contract is `contract_value × contract_multiplier` units of the base
  asset. `base = contracts × ctVal × ctMult`.
- PnL, fees and funding arise in the settlement currency (`USDC` for this
  account): `amount_settle = price_difference × base` (OKX settles a
  USD-quoted linear contract 1 price unit = 1 settlement unit).
- The PAPER ledger is USD. Every settlement amount is converted with an
  explicit `FxQuote` (USD per settlement unit), recorded on the fill or
  funding row (`fx_rate_to_usd`, `fx_side`, `fx_observed_at`, `fx_source`):
  - a credit to the agent (positive amount) uses the FX **bid**;
  - a debit (negative amount, every fee, every margin requirement) uses the
    FX **ask**;
  - `settle_currency = USD` uses the identity quote (rate 1,
    `fx_side = identity`); any other currency needs a real, fresh quote.
    USD and USDC are never treated as identical.
- Notional for margin: `notional_usd = to_usd_debit(price × base)`.

### Isolated margin and cash

- `paper_accounts.cash_balance_usd` is total PAPER cash and includes all
  isolated margins. `reserved_margin_usd = Σ initial_margin_usd` of open
  futures positions. `available_usd = cash − reserved` is what a spot buy or
  a new futures margin may use (decision 3: no double counting). The DB
  enforces `0 ≤ reserved ≤ cash`.
- `paper_positions.initial_margin_usd` is the position's **isolated margin
  balance** (changes with INCREASE, REDUCE, funding).
- Leverage `L`: `1 ≤ L ≤ min(3, permission max_leverage, instrument max,
  tier max)`. Initial margin rate `imr = max(1/L, tier imr)`;
  `margin_add = notional_usd × imr`. INCREASE must use the position's
  leverage (no leverage change on an open position in v1).
- Agent equity (common capital base for Risk Guard):
  `cash − futures_deficit + Σ spot market value + Σ futures unrealized PnL`.
  Futures notional is never added to equity.

### Orders

- Explicit `(PositionSide, PositionEffect)`; the order side is derived
  (`order_side_for`). OPEN needs a flat position; INCREASE/REDUCE/CLOSE need
  the same side; REDUCE/CLOSE never exceed the open contracts and never
  increase exposure; no implicit reversal (CLOSE first, OPEN later).
- Quantities are contracts: a whole multiple of `lot_size`, at least
  `min_size` for OPEN/INCREASE; a REDUCE that would leave less than
  `min_size` must be a CLOSE.
- Every order is IOC against the stored order book snapshot: BUY walks the
  asks, SELL the bids, taking at most `max_book_participation` of each
  level, in whole lots. Fewer contracts available ⇒ partial fill (order
  `partially_filled`, remainder cancelled); none ⇒ refused
  (`no_liquidity`), nothing booked.
- Fill price = VWAP of the consumed levels, plus `extra_slippage_bps`
  adverse, rounded to the tick against the trader (BUY up, SELL down).
- Fee = `fee_bps × notional_settle` (taker for market/IOC; maker only if a
  later order type rests). Slippage cost = `|fill − mid| × base` in USD.
- OPEN/INCREASE: `cash −= fee_usd`; `reserved += margin_add`;
  position `margin += margin_add`; entry becomes the base-weighted average.
  Refused with `insufficient_margin` unless
  `available_usd ≥ margin_add + fee_usd`. Refused with `insolvent` while
  `futures_deficit_usd > 0`.
- REDUCE/CLOSE of fraction `f = closed/contracts`:
  `pnl_settle = sign × (fill − entry) × base_closed` (`sign = +1` LONG,
  `−1` SHORT); `net_usd = to_usd(pnl_settle) − fee_usd`;
  `margin_release = margin × f`. The position's isolated margin pays its own
  losses: a loss larger than `margin_release` is taken from the remaining
  position margin, and a loss larger than the whole position margin is
  recorded as `deficit` (cash never pays more than the position owns, and
  never goes below what other positions reserve).
  `cash += max(net_usd, −margin_total)`; `reserved −= margin_release +
  extra_taken`; `deficit += max(0, −net_usd − margin_total)`.
- Realized PnL, fees and funding are booked to the position (cumulative
  columns), the account (`realized_pnl_usd`, `cumulative_exchange_fee_usd`,
  `cumulative_slippage_cost_usd`) and `agent_ledger` (`trading_pnl`,
  `exchange_fee`, `funding_fee`). Funding is settled in cash and is **not**
  added to `cumulative_funding_fee_usd` (which `refresh_agent_equity`
  subtracts again). AI costs never enter any of this.

### Maintenance margin and liquidation

- `maintenance_usd = mmr(tier for contracts) × to_usd_debit(mark × base)
  + estimated close fee` (taker).
- `unrealized_usd = to_usd(sign × (mark − entry) × base)`;
  `position equity = margin + unrealized`; liquidatable when
  `equity ≤ maintenance`; `health = equity / maintenance`.
- Estimated liquidation price (settlement-currency terms, `m = mmr`, `f`
  = taker fee rate, `M` = margin in settlement units):
  LONG `P = (E·b − M) / (b·(1 − m − f))`, SHORT
  `P = (E·b + M) / (b·(1 + m + f))`.
- PAPER liquidation model (v1): when the trigger holds on a **fresh** mark,
  the whole position is closed with a taker IOC against the stored book
  (`liquidation = true`). If the book cannot absorb everything, the filled
  part is booked, `liquidation_pending` stays true and the next cycle
  continues with the next `sequence`. Losses beyond the isolated margin go
  to `futures_deficit_usd`. Each step is one `futures_liquidation_events`
  row, unique per `(episode, sequence)`, so a restart cannot liquidate
  twice. This is a simulation: OKX liquidates by its own engine, tiers,
  insurance fund and ADL; a simulated liquidation price does not guarantee
  the exchange outcome.

### Funding

- `funding_model = periodic` (verified, 8-hourly). For each funding time `t`
  after the position's `last_funding_at` (or its open time) up to now, with
  the published rate `r` for `t`: `notional_settle = mark_t × base`;
  `amount_settle = −r × notional` for LONG, `+r × notional` for SHORT
  (positive rate: longs pay shorts). Paid funding comes out of the
  position's isolated margin (cash and reserved fall together); received
  funding is added to it (cash and reserved rise together). Funding that
  exceeds the margin is recorded as deficit.
- Idempotency: `futures_funding_events` is unique per
  `(position_episode_id, funding_time)` and `last_funding_at` advances in the
  same transaction; a retry or restart cannot book a period twice.
- `funding_model = none` books nothing; an unknown model blocks execution.

### Persistence and concurrency

- One PostgreSQL transaction per economic event (order fill, funding
  period, liquidation step): lock `paper_accounts` `FOR UPDATE`, then the
  `paper_positions` row (same order as SPOT `apply_fill`), run the pure
  engine on the **locked** state, write order, order events, fills, trades,
  position, episode, account and ledger rows, commit. Nothing economic lives
  only in memory.
- Idempotency: an order's `client_order_id` is
  `paper-futures:{decision_id}` (unique per exchange); re-running the same
  decision returns the stored result and books nothing. Funding and
  liquidation are idempotent through their unique keys.
- Two concurrent orders of one agent serialize on the account lock and each
  is evaluated against the state the previous one committed, so together
  they cannot exceed available cash or the position size.
- `reconcile_futures_paper_state(agent)` recomputes `reserved_margin_usd`
  from the open positions and position quantities from fills and reports
  any difference (never silently repairs it).

### Risk Guard (futures)

`app.services.futures_risk.evaluate_futures_risk` runs before every order
and is pure. Risk-increasing orders (OPEN/INCREASE) must pass all of:
`PAPER_FUTURES_EXECUTION_ENABLED`; agent permission (phase B, separately for
LONG and SHORT); agent active and not halted; no deficit; contract terms
complete (no `contract_model_blockers`, fee and funding model known); fresh
mark and book (`OKX_FUTURES_MAX_MARKET_AGE_SECONDS`) and fresh FX; leverage
limits; notional ≤ permission cap; margin utilization
`(reserved + margin_add) / equity ≤ permission cap`; combined gross exposure
`Σ spot value + Σ futures notional + new notional ≤
PAPER_FUTURES_MAX_GROSS_EXPOSURE_MULTIPLE × equity` (default 1.0: leverage
saves margin, it does not raise exposure above the spot limit); the colony's
total exposure and daily-loss guards counting futures notional; liquidation
distance from mark ≥ `PAPER_FUTURES_MIN_LIQUIDATION_DISTANCE_PCT`; a stress
move of `PAPER_FUTURES_STRESS_MOVE_PCT` against the position must not make
it liquidatable; enough book depth to close the whole resulting position.

Risk-reducing orders (REDUCE/CLOSE, liquidation) are never blocked by
permissions, flags, deficit or exposure. They still need a real bid/ask
book no older than `PAPER_FUTURES_REDUCE_MAX_QUOTE_AGE_SECONDS` and a real
FX quote; without one the order is deferred (retried next cycle), never
filled at an invented price.

### Implementation (phase C)

| Part | Where |
| --- | --- |
| Shared types | `backend/app/domain/futures_paper.py` |
| Pure engine (FX, terms, book walk, margin, PnL, funding, liquidation) | `backend/app/services/paper_futures.py` |
| Futures Risk Guard | `backend/app/services/futures_risk.py` |
| Persistence, locking, idempotency, reconciliation | `backend/app/services/futures_paper_repository.py` (`PostgresFuturesPaperMixin`, part of `PostgresColonyRepository`) |
| Service and market data (OKX or fixtures) | `backend/app/services/futures_paper_service.py` |
| Maintenance worker | `backend/app/workers/futures_paper.py`, unit `deploy/systemd/tradingcenter-futures-paper.service` (enabled by `bootstrap-vps.sh` only with `PAPER_FUTURES_MAINTENANCE_ENABLED=true`) |
| SPOT isolation helpers | `backend/app/services/market_type_isolation.py` |

Nothing calls `FuturesPaperService.place_order` in production: the colony's
decision loop does not produce futures orders, no API route or script places
one, and no permission row exists. Phase C is the capability only.

Conventions the code follows:

- `paper_positions.quantity` is the base quantity; contracts are in
  `contract_quantity`; `average_entry_price_usd` is the entry price in the
  instrument's price currency, so only USD-priced instruments are accepted
  (`price_currency_not_usd`).
- Futures positions have no time exit in v1: `max_exit_at` is the sentinel
  `9999-12-31 UTC`, which also keeps SPOT time-exit readers away from them.
- Every order is IOC. A partial fill books the filled contracts and the order
  ends `cancelled` (events submitted → partially_filled → cancelled); the
  service reports `partially_filled`.
- OPEN sets `last_funding_at` to the open time, so no period before the
  position existed is ever charged. The funding mark must be within 300 s of
  the funding time; a missing published rate defers that period and every
  later one (periods are booked in order), it is never guessed.
- Fills and trades carry realized PnL net of the fill's fee (as SPOT);
  the position's `realized_pnl_usd` and the ledger's `trading_pnl` are gross,
  with fees in `fees_paid_usd` / `exchange_fee`. Amounts are rounded to the
  database scale against the agent (credits down, costs and margins up).
- Idempotency is per decision id: a decision that was executed or refused is
  never evaluated again, so a retry of a refused order needs a new decision
  id. Funding is unique per (episode, funding time), liquidation per
  (episode, sequence).
- A REDUCE/CLOSE or the maintenance of an open position builds contract terms
  in reduce-only mode: only "near expiry" and "unknown funding" are tolerated,
  so a position can always be exited; entries still need complete terms.
- `reconcile_futures_paper_state(agent_id)` reports reserved margin vs Σ open
  margins, contracts vs fills, base quantity, episode identity, closed
  episodes that are not flat and open episodes without a position. It never
  repairs anything.

SPOT isolation (no FUTURES row reaches SPOT logic):

- SPOT readers filter `market_type = 'SPOT'`: open positions (protective and
  time exits, ATR trail, lifecycle close, portfolio heat), realtime position
  refresh, portfolio PnL replay, OKX spot cutover preflight, learning episode
  reconstruction (so `trade_learning_outcomes`, champion health, lifecycle
  outcomes, confidence calibration, knowledge and shadows stay SPOT), learning
  analysis, Strategy Advisor, agent replay, Agent #1 entry counts, and four
  analysis scripts.
- `apply_fill`, `PaperOrderRequest` and `PaperExecutionVenue` refuse futures
  symbols. A SPOT BUY may spend only `cash − reserved_margin_usd`
  (`insufficient_available_cash_reserved_margin`); exits are never blocked.
  `apply_fill` now applies the fill's cash change to the locked balance
  instead of overwriting it, so a concurrent futures fee or funding booking
  is never lost (identical result when nothing else moved cash).
- `refresh_agent_equity`: gross = cash + spot value + futures unrealized PnL;
  net = max(0, gross − funding fee − data cost − futures deficit).
- Colony total and per-symbol exposure include futures notional
  (|base| × last mark, or entry price before the first mark).
- Dashboard overview: `positions` and `recent_trades` stay SPOT; new
  `futures_positions`; agent rows include `reserved_margin_usd` and
  `futures_deficit_usd`. The UI does not show them yet (phase E).

### Known limitations of phase C

- **Simulation, not the exchange.** Fills walk a stored book snapshot with a
  participation cap; queue position, latency, hidden liquidity and market
  impact are not modelled. Liquidation is a full taker close at the first
  fresh trigger; OKX's own engine, tier step-downs, insurance fund and ADL are
  not modelled, and an estimated liquidation price does not guarantee the
  exchange outcome.
- **Funding** uses OKX's published rate for each settlement, observed by the
  maintenance worker before the settlement; the ±0.75 % cap is not
  re-enforced. If the worker was down across a settlement the period waits
  until a rate for it exists (never guessed).
- **Unmarked positions** count 0 unrealized PnL in equity until the
  maintenance worker marks them (a warning is logged).
- **Lifecycle:** the SPOT lifecycle does not close futures positions. An agent
  that should die or retire while it holds a futures position stays in
  `death_close_pending` / `retirement_close_pending` until the position is
  closed. The safe direction (no loss is hidden), but an automatic futures
  close on lifecycle exit is not implemented.
- A futures trade starts the SPOT cooldown (`get_last_trade_at`).
- Correlated exposure and portfolio heat stay SPOT-only; futures notional
  counts in total and per-symbol exposure.
- Maker fills are not simulated (every order is an IOC taker).
- PROBATION agents may not open futures (no PROBATION cap for futures yet).

## What phase C does not do

- No agent has permission, no flag is on, nothing places futures orders in
  production; no automatic activation after merge, migration or deploy.
- No research/backtest SHORT support; parked short candidates stay parked
  (phase D).
- No UI (phase E).
- No LIVE venue, no order endpoint, no private write endpoint.

## Future LIVE design (documented, not activated)

OKX keeps one net position per instrument (`net_mode`) while TradingCenter
keeps one virtual position per agent. A future LIVE path needs a central
position manager that nets agent intents into one exchange order, checks
conflicts before submission, reconciles against the exchange's actual net
position, and attributes fills and costs back to agents so that one agent's
order never closes another agent's position. None of this is implemented or
enabled; LIVE remains locked.
