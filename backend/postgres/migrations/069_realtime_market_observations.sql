begin;

create table public.realtime_market_observations (
  id bigserial primary key,
  exchange text not null,
  symbol text not null,
  observed_at timestamptz not null,
  last_price numeric(30, 12) not null
    check (last_price > 0),
  bid_price numeric(30, 12) not null
    check (bid_price > 0),
  ask_price numeric(30, 12) not null
    check (ask_price > 0),
  source text not null default 'kraken_ws_v2',
  created_at timestamptz not null default now(),
  check (ask_price >= bid_price),
  unique (exchange, symbol, observed_at)
);

create index realtime_market_observations_lookup_idx
  on public.realtime_market_observations(
    exchange,
    symbol,
    observed_at desc,
    id desc
  );

create index realtime_market_observations_created_idx
  on public.realtime_market_observations(created_at desc);

alter table public.agent_decisions
  add column if not exists market_observation_id bigint
    references public.realtime_market_observations(id) on delete restrict;

create index if not exists agent_decisions_market_observation_idx
  on public.agent_decisions(market_observation_id)
  where market_observation_id is not null;

alter table public.trades
  add column if not exists market_observation_id bigint
    references public.realtime_market_observations(id) on delete restrict;

create index if not exists trades_market_observation_idx
  on public.trades(market_observation_id)
  where market_observation_id is not null;

create or replace function public.reject_realtime_market_observation_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception 'realtime_market_observations is append-only';
end;
$$;

create trigger realtime_market_observations_append_only
before update or delete on public.realtime_market_observations
for each row execute function public.reject_realtime_market_observation_mutation();

commit;
