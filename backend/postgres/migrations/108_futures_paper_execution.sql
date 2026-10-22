-- Futures PAPER execution: isolated margin, funding, liquidation, FX
-- provenance and insolvency (docs/okx-futures-long-short.md, phase C).
--
-- Additive only and inert for SPOT: every new column is NULL or has a
-- default that existing SPOT rows already satisfy, and no row is updated.
--
-- * paper_positions: isolated-margin bookkeeping per FUTURES position
--   (``initial_margin_usd`` from 107 is the position's isolated margin
--   balance), cumulative realized PnL/fees/funding, last mark, the funding
--   watermark and a row version for optimistic checks.
-- * paper_accounts.futures_deficit_usd: simulated loss that exceeded the
--   isolated margin backing it (insolvency). Cash never goes negative and the
--   loss is never hidden: equity = cash - deficit + spot value + futures
--   unrealized PnL.
-- * execution_orders / execution_fills / trades: time-in-force, liquidity
--   role, fee rate and the explicit settlement-currency -> USD conversion
--   (rate, side, timestamp, source) of every FUTURES fill.
-- * futures_funding_events: one row per (position episode, funding time);
--   the unique key is what makes funding impossible to book twice.
-- * futures_liquidation_events: one row per liquidation attempt sequence of
--   an episode; the unique key prevents a second liquidation after restart.
begin;

alter table public.paper_positions
  add column if not exists price_currency text,
  add column if not exists settle_currency text,
  add column if not exists realized_pnl_usd numeric(20, 8) not null default 0,
  add column if not exists fees_paid_usd numeric(20, 8) not null default 0,
  -- Signed: positive = funding received, negative = funding paid.
  add column if not exists funding_net_usd numeric(20, 8) not null default 0,
  add column if not exists last_funding_at timestamptz,
  add column if not exists last_mark_price numeric(30, 12),
  add column if not exists last_marked_at timestamptz,
  add column if not exists unrealized_pnl_usd numeric(20, 8),
  add column if not exists liquidation_pending boolean not null default false,
  add column if not exists futures_version bigint not null default 0;

alter table public.paper_positions
  drop constraint if exists paper_positions_futures_bookkeeping_check,
  add constraint paper_positions_futures_bookkeeping_check
    check (
      (
        market_type = 'SPOT'
        and price_currency is null
        and settle_currency is null
        and realized_pnl_usd = 0
        and fees_paid_usd = 0
        and funding_net_usd = 0
        and last_funding_at is null
        and last_mark_price is null
        and last_marked_at is null
        and unrealized_pnl_usd is null
        and liquidation_pending = false
      )
      or (
        market_type = 'FUTURES'
        and price_currency is not null and btrim(price_currency) <> ''
        and settle_currency is not null and btrim(settle_currency) <> ''
        and fees_paid_usd >= 0
        and (last_mark_price is null or last_mark_price > 0)
        and (last_mark_price is null) = (last_marked_at is null)
      )
    );

alter table public.paper_accounts
  add column if not exists futures_deficit_usd numeric(20, 8)
    not null default 0;

alter table public.paper_accounts
  drop constraint if exists paper_accounts_futures_deficit_check,
  add constraint paper_accounts_futures_deficit_check
    check (futures_deficit_usd >= 0);

-- Fill-level FX and fee provenance --------------------------------------------

alter table public.execution_orders
  add column if not exists time_in_force text;

alter table public.execution_orders
  drop constraint if exists execution_orders_time_in_force_check,
  add constraint execution_orders_time_in_force_check
    check (
      (market_type = 'SPOT' and time_in_force is null)
      or (market_type = 'FUTURES' and time_in_force = 'IOC')
    );

do $$
declare
  table_name text;
begin
  foreach table_name in array array['execution_fills', 'trades'] loop
    execute format(
      'alter table public.%1$I
         add column if not exists liquidity text,
         add column if not exists fee_bps numeric(12, 6),
         add column if not exists settle_currency text,
         add column if not exists settle_realized_pnl numeric(30, 12),
         add column if not exists settle_fee numeric(30, 12),
         add column if not exists fx_rate_to_usd numeric(30, 12),
         add column if not exists fx_side text,
         add column if not exists fx_observed_at timestamptz,
         add column if not exists fx_source text,
         add column if not exists liquidation boolean not null default false',
      table_name
    );
    execute format(
      'alter table public.%1$I
         drop constraint if exists %1$s_futures_fx_check,
         add constraint %1$s_futures_fx_check
           check (
             (
               market_type = ''SPOT''
               and liquidity is null
               and fee_bps is null
               and settle_currency is null
               and settle_realized_pnl is null
               and settle_fee is null
               and fx_rate_to_usd is null
               and fx_side is null
               and fx_observed_at is null
               and fx_source is null
               and liquidation = false
             )
             or (
               market_type = ''FUTURES''
               and liquidity in (''taker'', ''maker'')
               and fee_bps is not null
               and settle_currency is not null
               and settle_realized_pnl is not null
               and settle_fee is not null and settle_fee >= 0
               and fx_rate_to_usd is not null and fx_rate_to_usd > 0
               and fx_side in (''bid'', ''ask'', ''identity'')
               and (fx_side <> ''identity'' or settle_currency = ''USD'')
               and fx_observed_at is not null
               and fx_source is not null and btrim(fx_source) <> ''''
             )
           )',
      table_name
    );
  end loop;
end;
$$;

-- Funding ---------------------------------------------------------------------

create table if not exists public.futures_funding_events (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  symbol text not null check (strpos(symbol, ':') > 0),
  venue text not null check (venue = 'okx'),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  position_side text not null check (position_side in ('LONG', 'SHORT')),
  funding_time timestamptz not null,
  funding_rate numeric(20, 12) not null,
  contracts numeric(30, 12) not null check (contracts > 0),
  mark_price numeric(30, 12) not null check (mark_price > 0),
  mark_observed_at timestamptz not null,
  settle_currency text not null check (btrim(settle_currency) <> ''),
  notional_settle numeric(30, 12) not null check (notional_settle > 0),
  -- Signed: positive = received by the position, negative = paid.
  amount_settle numeric(30, 12) not null,
  fx_rate_to_usd numeric(30, 12) not null check (fx_rate_to_usd > 0),
  fx_side text not null check (fx_side in ('bid', 'ask', 'identity')),
  fx_observed_at timestamptz not null,
  fx_source text not null check (btrim(fx_source) <> ''),
  amount_usd numeric(20, 8) not null,
  margin_before_usd numeric(20, 8) not null,
  margin_after_usd numeric(20, 8) not null,
  deficit_usd numeric(20, 8) not null default 0 check (deficit_usd >= 0),
  model_version text not null check (btrim(model_version) <> ''),
  created_at timestamptz not null default now(),
  unique (position_episode_id, funding_time),
  -- A tiny settlement amount may round to 0 USD; otherwise signs agree.
  check (amount_usd = 0 or sign(amount_usd) = sign(amount_settle))
);

create index if not exists futures_funding_events_agent_idx
  on public.futures_funding_events (agent_id, funding_time desc);

-- Liquidation -----------------------------------------------------------------

create table if not exists public.futures_liquidation_events (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  -- 1 for the first liquidation fill of the episode; a further fill (book
  -- too thin for the whole position) gets the next number.
  sequence integer not null check (sequence >= 1),
  decision_id uuid not null
    references public.agent_decisions(id) on delete restrict,
  order_id uuid references public.execution_orders(id) on delete restrict,
  symbol text not null check (strpos(symbol, ':') > 0),
  instrument_id text not null,
  position_side text not null check (position_side in ('LONG', 'SHORT')),
  trigger_mark_price numeric(30, 12) not null check (trigger_mark_price > 0),
  trigger_mark_observed_at timestamptz not null,
  margin_balance_usd numeric(20, 8) not null,
  unrealized_pnl_usd numeric(20, 8) not null,
  maintenance_margin_usd numeric(20, 8) not null check (maintenance_margin_usd >= 0),
  estimated_liquidation_price numeric(30, 12),
  contracts_before numeric(30, 12) not null check (contracts_before > 0),
  contracts_liquidated numeric(30, 12) not null check (contracts_liquidated >= 0),
  realized_pnl_usd numeric(20, 8) not null default 0,
  fee_usd numeric(20, 8) not null default 0 check (fee_usd >= 0),
  deficit_usd numeric(20, 8) not null default 0 check (deficit_usd >= 0),
  status text not null
    check (status in ('filled', 'partially_filled', 'deferred_no_liquidity')),
  model_version text not null check (btrim(model_version) <> ''),
  details jsonb not null default '{}'::jsonb check (jsonb_typeof(details) = 'object'),
  created_at timestamptz not null default now(),
  unique (position_episode_id, sequence),
  check (contracts_liquidated <= contracts_before),
  check ((status = 'deferred_no_liquidity') = (order_id is null))
);

create index if not exists futures_liquidation_events_agent_idx
  on public.futures_liquidation_events (agent_id, created_at desc);

create or replace function public.prevent_futures_event_change()
returns trigger
language plpgsql
as $$
begin
  raise exception '% is append-only and cannot be updated or deleted',
    tg_table_name;
end;
$$;

drop trigger if exists futures_funding_events_append_only
  on public.futures_funding_events;
create trigger futures_funding_events_append_only
  before update or delete on public.futures_funding_events
  for each row execute function public.prevent_futures_event_change();

drop trigger if exists futures_liquidation_events_append_only
  on public.futures_liquidation_events;
create trigger futures_liquidation_events_append_only
  before update or delete on public.futures_liquidation_events
  for each row execute function public.prevent_futures_event_change();

commit;
