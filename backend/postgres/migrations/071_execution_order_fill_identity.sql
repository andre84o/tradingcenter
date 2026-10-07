begin;

create table public.execution_orders (
  id uuid primary key default gen_random_uuid(),
  decision_id uuid not null
    references public.agent_decisions(id) on delete restrict,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  position_episode_id uuid
    references public.position_episodes(id) on delete restrict,
  exchange text not null,
  symbol text not null,
  side text not null check (side in ('buy', 'sell')),
  execution_mode public.execution_mode not null,
  simulated boolean not null,
  client_order_id text,
  exchange_order_id text,
  requested_quantity numeric(30, 12) not null
    check (requested_quantity > 0),
  requested_notional_usd numeric(20, 8) not null
    check (requested_notional_usd >= 0),
  status text not null
    check (
      status in (
        'submitted',
        'partially_filled',
        'filled',
        'cancelled',
        'rejected'
      )
    ),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index execution_orders_decision_idx
  on public.execution_orders(decision_id, created_at, id);

create index execution_orders_position_episode_idx
  on public.execution_orders(position_episode_id, created_at, id)
  where position_episode_id is not null;

create unique index execution_orders_client_order_unique
  on public.execution_orders(exchange, client_order_id)
  where client_order_id is not null;

create unique index execution_orders_exchange_order_unique
  on public.execution_orders(exchange, exchange_order_id)
  where exchange_order_id is not null;

create table public.execution_fills (
  id uuid primary key default gen_random_uuid(),
  order_id uuid not null
    references public.execution_orders(id) on delete restrict,
  decision_id uuid not null
    references public.agent_decisions(id) on delete restrict,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  position_episode_id uuid not null
    references public.position_episodes(id) on delete restrict,
  exchange text not null,
  symbol text not null,
  side text not null check (side in ('buy', 'sell')),
  quantity numeric(30, 12) not null check (quantity > 0),
  fill_price_usd numeric(30, 12) not null check (fill_price_usd > 0),
  gross_notional_usd numeric(20, 8) not null
    check (gross_notional_usd >= 0),
  exchange_fee_usd numeric(20, 8) not null default 0
    check (exchange_fee_usd >= 0),
  slippage_cost_usd numeric(20, 8) not null default 0
    check (slippage_cost_usd >= 0),
  realized_pnl_usd numeric(20, 8) not null default 0,
  exchange_trade_id text,
  market_observation_id bigint
    references public.realtime_market_observations(id) on delete restrict,
  filled_at timestamptz not null,
  created_at timestamptz not null default now()
);

create index execution_fills_order_idx
  on public.execution_fills(order_id, filled_at, id);

create index execution_fills_decision_idx
  on public.execution_fills(decision_id, filled_at, id);

create index execution_fills_position_episode_idx
  on public.execution_fills(position_episode_id, filled_at, id);

create unique index execution_fills_exchange_trade_unique
  on public.execution_fills(exchange, exchange_trade_id)
  where exchange_trade_id is not null;

alter table public.trades
  add column if not exists execution_order_id uuid
    references public.execution_orders(id) on delete restrict,
  add column if not exists execution_fill_id uuid
    references public.execution_fills(id) on delete restrict;

with legacy as (
  select
    tr.*,
    count(*) over (
      partition by tr.exchange, tr.exchange_order_id
    ) as exchange_order_id_count
  from public.trades tr
  where tr.decision_id is not null
    and tr.position_episode_id is not null
    and tr.average_price is not null
)
insert into public.execution_orders (
  id,
  decision_id,
  agent_id,
  position_episode_id,
  exchange,
  symbol,
  side,
  execution_mode,
  simulated,
  client_order_id,
  exchange_order_id,
  requested_quantity,
  requested_notional_usd,
  status,
  created_at,
  updated_at
)
select
  id,
  decision_id,
  agent_id,
  position_episode_id,
  exchange,
  symbol,
  side,
  execution_mode,
  simulated,
  'legacy-trade:' || id::text,
  case
    when exchange_order_id is not null
     and exchange_order_id_count = 1
    then exchange_order_id
    else null
  end,
  quantity,
  gross_notional_usd,
  'filled',
  created_at,
  created_at
from legacy
on conflict (id) do nothing;

insert into public.execution_fills (
  id,
  order_id,
  decision_id,
  agent_id,
  position_episode_id,
  exchange,
  symbol,
  side,
  quantity,
  fill_price_usd,
  gross_notional_usd,
  exchange_fee_usd,
  slippage_cost_usd,
  realized_pnl_usd,
  exchange_trade_id,
  market_observation_id,
  filled_at,
  created_at
)
select
  tr.id,
  tr.id,
  tr.decision_id,
  tr.agent_id,
  tr.position_episode_id,
  tr.exchange,
  tr.symbol,
  tr.side,
  tr.quantity,
  tr.average_price,
  tr.gross_notional_usd,
  tr.exchange_fee_usd,
  tr.slippage_cost_usd,
  tr.realized_pnl_usd,
  null,
  tr.market_observation_id,
  tr.created_at,
  tr.created_at
from public.trades tr
join public.execution_orders eo
  on eo.id = tr.id
where tr.average_price is not null
on conflict (id) do nothing;

update public.trades tr
set
  execution_order_id = ef.order_id,
  execution_fill_id = ef.id
from public.execution_fills ef
where ef.id = tr.id
  and tr.execution_order_id is null
  and tr.execution_fill_id is null;

drop index if exists public.trades_decision_unique;

create index if not exists trades_decision_idx
  on public.trades(decision_id, created_at, id)
  where decision_id is not null;

create unique index if not exists trades_execution_fill_unique
  on public.trades(execution_fill_id)
  where execution_fill_id is not null;

commit;
