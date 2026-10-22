-- FUTURES market type, position side and agent trading permissions
-- (docs/okx-futures-long-short.md, phase B).
--
-- Additive only. Every existing row is SPOT/LONG, which is what it already
-- was: the PAPER broker has only ever held long spot positions. Nothing is
-- reclassified, no row is updated, and position_effect stays NULL for legacy
-- orders/fills/trades instead of being inferred.
--
-- * market_type / position_side / position_effect / reduce_only / venue /
--   instrument_id / contract columns on positions, position episodes,
--   execution orders, fills and trades. CHECKs keep SPOT rows long-only with
--   no futures fields, and keep futures symbols (``BASE/QUOTE:KIND``) apart
--   from spot symbols so an OKX futures position can never share a row or a
--   price key with a Kraken spot position.
-- * paper_accounts.reserved_margin_usd: futures margin is reserved from the
--   agent's existing PAPER cash, never added to it; reserved margin can never
--   exceed cash.
-- * agent_trading_permissions: operator-owned, outside agents.genome, so no
--   evolution, mutation or AI output can change it. No row means today's
--   behaviour (SPOT, LONG, no futures). Every change writes an append-only
--   agent_trading_permission_events row; rows cannot be deleted.
-- * futures_instrument_snapshots / futures_market_snapshots: OKX metadata and
--   mark/index/funding observations, in the instrument's own price currency.
--
-- Nothing here enables futures execution, changes Risk Guard, PAPER or LIVE.
begin;

-- Positions -----------------------------------------------------------------

alter table public.paper_positions
  add column if not exists market_type text not null default 'SPOT',
  add column if not exists position_side text not null default 'LONG',
  add column if not exists venue text,
  add column if not exists instrument_id text,
  add column if not exists contract_quantity numeric(30, 12),
  add column if not exists contract_size numeric(30, 12),
  add column if not exists leverage numeric(10, 4),
  add column if not exists initial_margin_usd numeric(20, 8),
  add column if not exists maintenance_margin_usd numeric(20, 8),
  add column if not exists liquidation_price_usd numeric(30, 12),
  add column if not exists instrument_metadata_fingerprint text;

alter table public.paper_positions
  drop constraint if exists paper_positions_market_type_check,
  add constraint paper_positions_market_type_check
    check (market_type in ('SPOT', 'FUTURES')),
  drop constraint if exists paper_positions_position_side_check,
  add constraint paper_positions_position_side_check
    check (position_side in ('LONG', 'SHORT')),
  drop constraint if exists paper_positions_spot_shape_check,
  add constraint paper_positions_spot_shape_check
    check (
      market_type <> 'SPOT'
      or (
        position_side = 'LONG'
        and strpos(symbol, ':') = 0
        and venue is null
        and instrument_id is null
        and contract_quantity is null
        and contract_size is null
        and leverage is null
        and initial_margin_usd is null
        and maintenance_margin_usd is null
        and liquidation_price_usd is null
        and instrument_metadata_fingerprint is null
      )
    ),
  drop constraint if exists paper_positions_futures_shape_check,
  add constraint paper_positions_futures_shape_check
    check (
      market_type <> 'FUTURES'
      or (
        strpos(symbol, ':') > 0
        and venue is not null and btrim(venue) <> ''
        and instrument_id is not null and btrim(instrument_id) <> ''
        and contract_quantity is not null and contract_quantity > 0
        and contract_size is not null and contract_size > 0
        and leverage is not null and leverage >= 1
        and initial_margin_usd is not null and initial_margin_usd >= 0
        and maintenance_margin_usd is not null
        and maintenance_margin_usd >= 0
        and (liquidation_price_usd is null or liquidation_price_usd > 0)
        and instrument_metadata_fingerprint is not null
      )
    );

alter table public.position_episodes
  add column if not exists market_type text not null default 'SPOT',
  add column if not exists position_side text not null default 'LONG',
  add column if not exists venue text,
  add column if not exists instrument_id text;

alter table public.position_episodes
  drop constraint if exists position_episodes_market_shape_check,
  add constraint position_episodes_market_shape_check
    check (
      (
        market_type = 'SPOT'
        and position_side = 'LONG'
        and strpos(symbol, ':') = 0
        and venue is null
        and instrument_id is null
      )
      or (
        market_type = 'FUTURES'
        and position_side in ('LONG', 'SHORT')
        and strpos(symbol, ':') > 0
        and venue is not null
        and instrument_id is not null
      )
    );

-- The episode's market and direction are part of its identity.
create or replace function public.enforce_position_episode_market_identity()
returns trigger
language plpgsql
as $$
begin
  if new.market_type is distinct from old.market_type
     or new.position_side is distinct from old.position_side
     or new.venue is distinct from old.venue
     or new.instrument_id is distinct from old.instrument_id then
    raise exception
      'position episode market identity is immutable';
  end if;
  return new;
end;
$$;

drop trigger if exists position_episodes_market_identity_immutable
  on public.position_episodes;
create trigger position_episodes_market_identity_immutable
  before update on public.position_episodes
  for each row execute function public.enforce_position_episode_market_identity();

-- Orders, fills and trades ------------------------------------------------
--
-- ``side`` keeps meaning the order side (buy/sell). The position the order
-- acts on is (market_type, position_side, position_effect). For a row with a
-- position_effect the order side must be the one derived from it:
--   LONG  OPEN/INCREASE -> buy,  LONG  REDUCE/CLOSE -> sell
--   SHORT OPEN/INCREASE -> sell, SHORT REDUCE/CLOSE -> buy

alter table public.execution_orders
  add column if not exists market_type text not null default 'SPOT',
  add column if not exists position_side text not null default 'LONG',
  add column if not exists position_effect text,
  add column if not exists reduce_only boolean not null default false,
  add column if not exists venue text,
  add column if not exists instrument_id text,
  add column if not exists contract_quantity numeric(30, 12),
  add column if not exists leverage numeric(10, 4);

alter table public.execution_fills
  add column if not exists market_type text not null default 'SPOT',
  add column if not exists position_side text not null default 'LONG',
  add column if not exists position_effect text,
  add column if not exists reduce_only boolean not null default false,
  add column if not exists venue text,
  add column if not exists instrument_id text,
  add column if not exists contract_quantity numeric(30, 12);

alter table public.trades
  add column if not exists market_type text not null default 'SPOT',
  add column if not exists position_side text not null default 'LONG',
  add column if not exists position_effect text,
  add column if not exists reduce_only boolean not null default false,
  add column if not exists venue text,
  add column if not exists instrument_id text,
  add column if not exists contract_quantity numeric(30, 12);

do $$
declare
  table_name text;
begin
  foreach table_name in array array[
    'execution_orders', 'execution_fills', 'trades'
  ] loop
    execute format(
      'alter table public.%1$I
         drop constraint if exists %1$s_market_type_check,
         add constraint %1$s_market_type_check
           check (market_type in (''SPOT'', ''FUTURES'')),
         drop constraint if exists %1$s_position_side_check,
         add constraint %1$s_position_side_check
           check (position_side in (''LONG'', ''SHORT'')),
         drop constraint if exists %1$s_position_effect_check,
         add constraint %1$s_position_effect_check
           check (
             position_effect is null
             or position_effect in (''OPEN'', ''INCREASE'', ''REDUCE'', ''CLOSE'')
           ),
         drop constraint if exists %1$s_order_side_derivation_check,
         add constraint %1$s_order_side_derivation_check
           check (
             position_effect is null
             or side = case
               when (position_side = ''LONG'')
                 = (position_effect in (''OPEN'', ''INCREASE''))
               then ''buy''
               else ''sell''
             end
           ),
         drop constraint if exists %1$s_spot_shape_check,
         add constraint %1$s_spot_shape_check
           check (
             market_type <> ''SPOT''
             or (
               position_side = ''LONG''
               and reduce_only = false
               and strpos(symbol, '':'') = 0
               and venue is null
               and instrument_id is null
               and contract_quantity is null
             )
           ),
         drop constraint if exists %1$s_futures_shape_check,
         add constraint %1$s_futures_shape_check
           check (
             market_type <> ''FUTURES''
             or (
               position_effect is not null
               and reduce_only = (position_effect in (''REDUCE'', ''CLOSE''))
               and strpos(symbol, '':'') > 0
               and venue is not null
               and instrument_id is not null
               and contract_quantity is not null
               and contract_quantity > 0
             )
           )',
      table_name
    );
  end loop;
end;
$$;

alter table public.execution_orders
  drop constraint if exists execution_orders_leverage_check,
  add constraint execution_orders_leverage_check
    check (
      (market_type = 'SPOT' and leverage is null)
      or (market_type = 'FUTURES' and leverage is not null and leverage >= 1)
    );

-- Margin ------------------------------------------------------------------

alter table public.paper_accounts
  add column if not exists reserved_margin_usd numeric(20, 8)
    not null default 0;

alter table public.paper_accounts
  drop constraint if exists paper_accounts_reserved_margin_check,
  add constraint paper_accounts_reserved_margin_check
    check (
      reserved_margin_usd >= 0
      and reserved_margin_usd <= cash_balance_usd
    );

-- Agent trading permissions -------------------------------------------------

-- Futures symbols carry a ``:KIND`` suffix (``BTC/USD:XPERP``); spot
-- symbols never do.
create or replace function public.are_futures_symbols(symbols text[])
returns boolean
language sql
immutable
as $$
  select coalesce(
    bool_and(strpos(item, ':') > 0 and btrim(item) = item and item <> ''),
    true
  )
  from unnest(symbols) as item
$$;

create table if not exists public.agent_trading_permissions (
  agent_id uuid primary key
    references public.agents(id) on delete restrict,
  futures_enabled boolean not null default false,
  allowed_market_types text[] not null default array['SPOT']::text[],
  allowed_directions text[] not null default array['LONG']::text[],
  allowed_futures_symbols text[] not null default array[]::text[],
  -- Structural ceiling. Raising it needs a new migration and an explicit
  -- decision; the application enforces the same ceiling
  -- (app.services.trading_permissions.FUTURES_LEVERAGE_HARD_CAP).
  max_leverage numeric(6, 3) not null default 1
    check (max_leverage >= 1 and max_leverage <= 3),
  max_position_notional_usd numeric(20, 8)
    check (max_position_notional_usd is null or max_position_notional_usd > 0),
  max_margin_utilization_pct numeric(8, 6)
    check (
      max_margin_utilization_pct is null
      or (max_margin_utilization_pct > 0 and max_margin_utilization_pct <= 1)
    ),
  version integer not null default 1 check (version >= 1),
  updated_by text not null check (btrim(updated_by) <> ''),
  reason text not null check (btrim(reason) <> ''),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  check (
    cardinality(allowed_market_types) >= 1
    and allowed_market_types <@ array['SPOT', 'FUTURES']::text[]
  ),
  check (
    cardinality(allowed_directions) >= 1
    and allowed_directions <@ array['LONG', 'SHORT']::text[]
  ),
  -- SHORT exists only on FUTURES.
  check (
    not ('SHORT' = any(allowed_directions))
    or 'FUTURES' = any(allowed_market_types)
  ),
  check (
    not futures_enabled
    or (
      'FUTURES' = any(allowed_market_types)
      and cardinality(allowed_futures_symbols) >= 1
      and max_position_notional_usd is not null
      and max_margin_utilization_pct is not null
    )
  ),
  check (public.are_futures_symbols(allowed_futures_symbols))
);

create table if not exists public.agent_trading_permission_events (
  id bigserial primary key,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  version integer not null check (version >= 1),
  actor text not null check (btrim(actor) <> ''),
  reason text not null check (btrim(reason) <> ''),
  previous jsonb,
  current jsonb not null check (jsonb_typeof(current) = 'object'),
  created_at timestamptz not null default now(),
  unique (agent_id, version)
);

-- BEFORE: shape and versioning. AFTER: the audit row, so a write that is
-- skipped (e.g. ``on conflict do nothing``) leaves no event behind.
create or replace function public.guard_agent_trading_permissions()
returns trigger
language plpgsql
as $$
begin
  if tg_op = 'DELETE' then
    raise exception
      'agent_trading_permissions rows cannot be deleted; disable futures instead';
  end if;
  if tg_op = 'INSERT' then
    if new.version <> 1 then
      raise exception 'agent_trading_permissions must start at version 1';
    end if;
  else
    if new.agent_id is distinct from old.agent_id then
      raise exception 'agent_trading_permissions agent_id is immutable';
    end if;
    if new.version <> old.version + 1 then
      raise exception
        'agent_trading_permissions version must increase by exactly 1';
    end if;
    new.created_at := old.created_at;
  end if;
  new.updated_at := now();
  return new;
end;
$$;

drop trigger if exists agent_trading_permissions_guard
  on public.agent_trading_permissions;
create trigger agent_trading_permissions_guard
  before insert or update or delete on public.agent_trading_permissions
  for each row execute function public.guard_agent_trading_permissions();

create or replace function public.audit_agent_trading_permissions()
returns trigger
language plpgsql
as $$
begin
  insert into public.agent_trading_permission_events (
    agent_id, version, actor, reason, previous, current
  ) values (
    new.agent_id,
    new.version,
    new.updated_by,
    new.reason,
    case when tg_op = 'UPDATE' then to_jsonb(old) else null end,
    to_jsonb(new)
  );
  return null;
end;
$$;

drop trigger if exists agent_trading_permissions_audit
  on public.agent_trading_permissions;
create trigger agent_trading_permissions_audit
  after insert or update on public.agent_trading_permissions
  for each row execute function public.audit_agent_trading_permissions();

create or replace function public.prevent_agent_trading_permission_event_change()
returns trigger
language plpgsql
as $$
begin
  raise exception
    'agent_trading_permission_events is append-only and cannot be updated or deleted';
end;
$$;

drop trigger if exists agent_trading_permission_events_append_only
  on public.agent_trading_permission_events;
create trigger agent_trading_permission_events_append_only
  before update or delete on public.agent_trading_permission_events
  for each row execute function public.prevent_agent_trading_permission_event_change();

-- OKX futures metadata and market observations -----------------------------

create table if not exists public.futures_instrument_snapshots (
  id bigserial primary key,
  venue text not null check (venue = 'okx'),
  internal_symbol text not null check (strpos(internal_symbol, ':') > 0),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  instrument_family text,
  rule_type text not null check (btrim(rule_type) <> ''),
  state text not null check (btrim(state) <> ''),
  contract_type text not null check (contract_type in ('linear', 'inverse')),
  contract_value numeric(30, 12) not null check (contract_value > 0),
  contract_value_currency text not null check (btrim(contract_value_currency) <> ''),
  contract_multiplier numeric(30, 12) not null check (contract_multiplier > 0),
  settle_currency text not null check (btrim(settle_currency) <> ''),
  tick_size numeric(30, 12) not null check (tick_size > 0),
  lot_size numeric(30, 12) not null check (lot_size > 0),
  min_size numeric(30, 12) not null check (min_size > 0),
  max_leverage numeric(10, 4) check (max_leverage is null or max_leverage >= 1),
  listed_at timestamptz,
  expires_at timestamptz,
  metadata_fingerprint text not null check (length(metadata_fingerprint) = 64),
  raw jsonb not null check (jsonb_typeof(raw) = 'object'),
  observed_at timestamptz not null,
  created_at timestamptz not null default now(),
  unique (venue, instrument_id, metadata_fingerprint)
);

create index if not exists futures_instrument_snapshots_lookup_idx
  on public.futures_instrument_snapshots (venue, internal_symbol, observed_at desc);

create table if not exists public.futures_market_snapshots (
  id bigserial primary key,
  venue text not null check (venue = 'okx'),
  internal_symbol text not null check (strpos(internal_symbol, ':') > 0),
  instrument_id text not null check (btrim(instrument_id) <> ''),
  -- Prices are in the instrument's own price currency, never relabelled.
  price_currency text not null check (btrim(price_currency) <> ''),
  mark_price numeric(30, 12) not null check (mark_price > 0),
  mark_observed_at timestamptz not null,
  index_price numeric(30, 12) check (index_price is null or index_price > 0),
  index_observed_at timestamptz,
  last_price numeric(30, 12) check (last_price is null or last_price > 0),
  bid_price numeric(30, 12) check (bid_price is null or bid_price > 0),
  ask_price numeric(30, 12) check (ask_price is null or ask_price > 0),
  quote_observed_at timestamptz,
  funding_status text not null
    check (
      funding_status in (
        'rate_published',
        'no_rate_published',
        'request_failed'
      )
    ),
  funding_rate numeric(20, 12),
  next_funding_at timestamptz,
  source text not null check (btrim(source) <> ''),
  quality jsonb not null default '{}'::jsonb
    check (jsonb_typeof(quality) = 'object'),
  observed_at timestamptz not null,
  created_at timestamptz not null default now(),
  check (bid_price is null or ask_price is null or bid_price <= ask_price),
  check ((funding_status = 'rate_published') = (funding_rate is not null))
);

create index if not exists futures_market_snapshots_lookup_idx
  on public.futures_market_snapshots (venue, internal_symbol, observed_at desc);

commit;
