-- Futures PAPER execution (docs/okx-futures-long-short.md, phase C).
--
-- Additive only. No existing row is updated or deleted; every existing
-- PAPER account, SPOT position, order and fill satisfies every new CHECK
-- as it is (the new columns are NULL or take a default that is what the
-- row already was).
--
-- * paper_accounts: insolvency_deficit_usd (a futures loss or funding
--   payment that exceeds the agent's free cash is booked here instead of
--   consuming other positions' reserved margin) and futures_funding_usd
--   (signed cumulative futures funding, informational, already inside cash;
--   kept apart from cumulative_funding_fee_usd, which equity refresh
--   subtracts again).
-- * paper_positions: price/settle currency, the native average entry price,
--   the native liquidation price and the last applied funding time of a
--   FUTURES row. SPOT rows keep them NULL. liquidation_price_usd (107) is
--   filled only when the price currency is USD itself; a USDC price is never
--   relabelled as USD.
-- * execution_orders / execution_fills: origin ('agent_decision' or
--   'liquidation'), request_fingerprint for idempotency conflicts, and the
--   native fill price / fee / currencies / liquidity role of futures fills.
--   decision_id becomes nullable ONLY for FUTURES liquidation orders and
--   their fills (CHECK); every other row still needs its decision.
--   execution_fills.exchange_fee_usd keeps its ">= 0" CHECK: a maker rebate
--   is stored as exchange_fee_usd = 0 and the signed fee is kept in
--   fee_native and in the futures ledger (trading_fee > 0).
-- * futures_paper_ledger_entries, futures_paper_funding_events,
--   futures_paper_liquidations: append-only, with unique idempotency keys.
--
-- Nothing here enables futures execution, writes trades rows, changes Risk
-- Guard, SPOT PAPER or LIVE.
begin;

-- Accounts --------------------------------------------------------------------

alter table public.paper_accounts
  add column if not exists insolvency_deficit_usd numeric(20, 8)
    not null default 0,
  add column if not exists futures_funding_usd numeric(20, 8)
    not null default 0;

alter table public.paper_accounts
  drop constraint if exists paper_accounts_insolvency_deficit_check,
  add constraint paper_accounts_insolvency_deficit_check
    check (insolvency_deficit_usd >= 0);

-- Positions -------------------------------------------------------------------

alter table public.paper_positions
  add column if not exists price_currency text,
  add column if not exists settle_currency text,
  add column if not exists average_entry_price_native numeric(30, 12),
  add column if not exists liquidation_price_native numeric(30, 12),
  add column if not exists last_funding_at timestamptz;

alter table public.paper_positions
  drop constraint if exists paper_positions_spot_futures_columns_check,
  add constraint paper_positions_spot_futures_columns_check
    check (
      market_type <> 'SPOT'
      or (
        price_currency is null
        and settle_currency is null
        and average_entry_price_native is null
        and liquidation_price_native is null
        and last_funding_at is null
      )
    ),
  drop constraint if exists paper_positions_futures_currency_check,
  add constraint paper_positions_futures_currency_check
    check (
      market_type <> 'FUTURES'
      or (
        price_currency is not null and btrim(price_currency) <> ''
        and settle_currency is not null and btrim(settle_currency) <> ''
        and average_entry_price_native is not null
        and average_entry_price_native > 0
        and (
          liquidation_price_native is null
          or liquidation_price_native > 0
        )
        -- liquidation_price_usd is never a relabelled non-USD price.
        and (
          liquidation_price_usd is null
          or (
            price_currency = 'USD'
            and liquidation_price_native is not null
            and liquidation_price_usd = liquidation_price_native
          )
        )
      )
    );

-- Orders ----------------------------------------------------------------------

alter table public.execution_orders
  add column if not exists origin text not null default 'agent_decision',
  add column if not exists request_fingerprint text;

alter table public.execution_orders
  alter column decision_id drop not null;

alter table public.execution_orders
  drop constraint if exists execution_orders_origin_check,
  add constraint execution_orders_origin_check
    check (
      origin in ('agent_decision', 'liquidation')
      and (
        origin = 'agent_decision'
        or (market_type = 'FUTURES' and reduce_only)
      )
    ),
  drop constraint if exists execution_orders_decision_identity_check,
  add constraint execution_orders_decision_identity_check
    check (
      decision_id is not null
      or (market_type = 'FUTURES' and origin = 'liquidation')
    ),
  drop constraint if exists execution_orders_request_fingerprint_check,
  add constraint execution_orders_request_fingerprint_check
    check (
      (market_type = 'SPOT' and request_fingerprint is null)
      or (
        market_type = 'FUTURES'
        and request_fingerprint is not null
        and length(request_fingerprint) = 64
      )
    );

-- Fills -----------------------------------------------------------------------

alter table public.execution_fills
  add column if not exists origin text not null default 'agent_decision',
  add column if not exists liquidity_role text,
  add column if not exists price_currency text,
  add column if not exists settle_currency text,
  add column if not exists fill_price_native numeric(30, 12),
  add column if not exists fee_native numeric(30, 12);

alter table public.execution_fills
  alter column decision_id drop not null;

alter table public.execution_fills
  drop constraint if exists execution_fills_origin_check,
  add constraint execution_fills_origin_check
    check (
      origin in ('agent_decision', 'liquidation')
      and (
        origin = 'agent_decision'
        or (market_type = 'FUTURES' and reduce_only)
      )
    ),
  drop constraint if exists execution_fills_decision_identity_check,
  add constraint execution_fills_decision_identity_check
    check (
      decision_id is not null
      or (market_type = 'FUTURES' and origin = 'liquidation')
    ),
  drop constraint if exists execution_fills_native_columns_check,
  add constraint execution_fills_native_columns_check
    check (
      (
        market_type = 'SPOT'
        and liquidity_role is null
        and price_currency is null
        and settle_currency is null
        and fill_price_native is null
        and fee_native is null
      )
      or (
        market_type = 'FUTURES'
        and liquidity_role in ('maker', 'taker')
        and price_currency is not null and btrim(price_currency) <> ''
        and settle_currency is not null and btrim(settle_currency) <> ''
        and fill_price_native is not null and fill_price_native > 0
        and fee_native is not null
        -- A rebate (fee_native < 0) is never shown as a USD fee.
        and (fee_native >= 0 or exchange_fee_usd = 0)
        -- Only a maker fill can carry a rebate.
        and (fee_native >= 0 or liquidity_role = 'maker')
      )
    );

-- A futures fill must carry its order's identity.
create or replace function public.enforce_futures_fill_order_identity()
returns trigger
language plpgsql
as $$
declare
  ord public.execution_orders%rowtype;
begin
  if new.market_type <> 'FUTURES' then
    return new;
  end if;
  select * into ord from public.execution_orders where id = new.order_id;
  if not found
     or ord.market_type <> 'FUTURES'
     or ord.agent_id is distinct from new.agent_id
     or ord.decision_id is distinct from new.decision_id
     or ord.origin is distinct from new.origin
     or ord.exchange is distinct from new.exchange
     or ord.symbol is distinct from new.symbol
     or ord.side is distinct from new.side
     or ord.position_side is distinct from new.position_side
     or ord.position_effect is distinct from new.position_effect
     or ord.instrument_id is distinct from new.instrument_id
     or ord.position_episode_id is distinct from new.position_episode_id then
    raise exception
      'futures fill identity does not match its execution order';
  end if;
  return new;
end;
$$;

drop trigger if exists execution_fills_futures_order_identity
  on public.execution_fills;
create trigger execution_fills_futures_order_identity
  before insert or update on public.execution_fills
  for each row execute function public.enforce_futures_fill_order_identity();

-- Futures ledger ----------------------------------------------------------------
--
-- amount_usd is the signed effect on paper_accounts.cash_balance_usd for the
-- cash types, on reserved_margin_usd for the margin types and on
-- insolvency_deficit_usd for insolvency_deficit.

create table if not exists public.futures_paper_ledger_entries (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  symbol text not null check (strpos(symbol, ':') > 0),
  entry_type text not null
    check (
      entry_type in (
        'trading_fee',
        'realized_pnl',
        'funding',
        'liquidation_fee',
        'margin_reserve',
        'margin_release',
        'insolvency_deficit'
      )
    ),
  amount_usd numeric(20, 8) not null,
  amount_native numeric(30, 12) not null,
  currency text not null check (btrim(currency) <> ''),
  event_key text not null unique check (btrim(event_key) <> ''),
  order_id uuid references public.execution_orders(id) on delete restrict,
  fill_id uuid references public.execution_fills(id) on delete restrict,
  fx jsonb not null default '{}'::jsonb check (jsonb_typeof(fx) = 'object'),
  details jsonb not null default '{}'::jsonb
    check (jsonb_typeof(details) = 'object'),
  occurred_at timestamptz not null,
  created_at timestamptz not null default now(),
  check (
    case entry_type
      when 'trading_fee' then
        amount_usd <= 0
        or coalesce(details->>'liquidity_role', '') = 'maker'
      when 'liquidation_fee' then amount_usd <= 0
      when 'margin_reserve' then amount_usd > 0
      when 'margin_release' then amount_usd < 0
      when 'insolvency_deficit' then amount_usd > 0
      else true
    end is true
  ),
  -- A funding entry is never tied to an order.
  check (entry_type <> 'funding' or (order_id is null and fill_id is null))
);

create index if not exists futures_paper_ledger_agent_idx
  on public.futures_paper_ledger_entries (agent_id, occurred_at, id);

create index if not exists futures_paper_ledger_episode_idx
  on public.futures_paper_ledger_entries (position_episode_id, entry_type);

create index if not exists futures_paper_ledger_order_idx
  on public.futures_paper_ledger_entries (order_id)
  where order_id is not null;

-- Funding events ------------------------------------------------------------------

create table if not exists public.futures_paper_funding_events (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  symbol text not null check (strpos(symbol, ':') > 0),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  funding_time timestamptz not null,
  side text not null check (side in ('LONG', 'SHORT')),
  base_quantity numeric(30, 12) not null check (base_quantity > 0),
  mark_price_native numeric(30, 12) not null check (mark_price_native > 0),
  funding_rate numeric(20, 12) not null,
  amount_settle numeric(30, 12) not null,
  amount_usd numeric(20, 8) not null,
  settle_currency text not null check (btrim(settle_currency) <> ''),
  ledger_entry_id uuid not null unique
    references public.futures_paper_ledger_entries(id) on delete restrict,
  created_at timestamptz not null default now(),
  unique (position_episode_id, funding_time)
);

create index if not exists futures_paper_funding_agent_idx
  on public.futures_paper_funding_events (agent_id, funding_time);

-- Liquidations --------------------------------------------------------------------

create table if not exists public.futures_paper_liquidations (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  symbol text not null check (strpos(symbol, ':') > 0),
  sequence integer not null check (sequence >= 0),
  kind text not null check (kind in ('full', 'partial')),
  trigger_mark_price_native numeric(30, 12) not null
    check (trigger_mark_price_native > 0),
  position_equity_usd numeric(20, 8) not null,
  maintenance_margin_usd numeric(20, 8) not null
    check (maintenance_margin_usd >= 0),
  contracts_before numeric(30, 12) not null check (contracts_before > 0),
  contracts_liquidated numeric(30, 12) not null
    check (contracts_liquidated > 0),
  order_id uuid not null
    references public.execution_orders(id) on delete restrict,
  details jsonb not null default '{}'::jsonb
    check (jsonb_typeof(details) = 'object'),
  created_at timestamptz not null default now(),
  unique (position_episode_id, sequence),
  check (contracts_liquidated <= contracts_before),
  check (kind <> 'full' or contracts_liquidated = contracts_before)
);

-- Append-only -----------------------------------------------------------------------

create or replace function public.prevent_futures_paper_record_change()
returns trigger
language plpgsql
as $$
begin
  raise exception '% is append-only and cannot be updated or deleted',
    tg_table_name;
end;
$$;

drop trigger if exists futures_paper_ledger_entries_append_only
  on public.futures_paper_ledger_entries;
create trigger futures_paper_ledger_entries_append_only
  before update or delete on public.futures_paper_ledger_entries
  for each row execute function public.prevent_futures_paper_record_change();

drop trigger if exists futures_paper_funding_events_append_only
  on public.futures_paper_funding_events;
create trigger futures_paper_funding_events_append_only
  before update or delete on public.futures_paper_funding_events
  for each row execute function public.prevent_futures_paper_record_change();

drop trigger if exists futures_paper_liquidations_append_only
  on public.futures_paper_liquidations;
create trigger futures_paper_liquidations_append_only
  before update or delete on public.futures_paper_liquidations
  for each row execute function public.prevent_futures_paper_record_change();

commit;
