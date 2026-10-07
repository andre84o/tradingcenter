begin;

create table public.execution_order_events (
  id uuid primary key default gen_random_uuid(),
  event_sequence bigint generated always as identity,
  order_id uuid not null
    references public.execution_orders(id) on delete restrict,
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
  source text not null check (length(btrim(source)) > 0),
  source_event_id text,
  details jsonb not null default '{}'::jsonb,
  occurred_at timestamptz not null,
  created_at timestamptz not null default now()
);

create unique index execution_order_events_sequence_unique
  on public.execution_order_events(event_sequence);

create index execution_order_events_order_idx
  on public.execution_order_events(order_id, event_sequence);

create unique index execution_order_events_source_event_unique
  on public.execution_order_events(order_id, source, source_event_id)
  where source_event_id is not null;

create or replace function public.prevent_execution_order_event_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception 'execution_order_events is append-only';
end;
$$;

create trigger execution_order_events_append_only
before update or delete on public.execution_order_events
for each row
execute function public.prevent_execution_order_event_mutation();

insert into public.execution_order_events (
  order_id,
  status,
  source,
  source_event_id,
  details,
  occurred_at,
  created_at
)
select
  eo.id,
  eo.status,
  'migration_072_backfill',
  'backfill:' || eo.id::text || ':' || eo.status,
  jsonb_build_object('backfilled', true),
  eo.updated_at,
  now()
from public.execution_orders eo
where not exists (
  select 1
  from public.execution_order_events eoe
  where eoe.order_id = eo.id
);

create or replace view public.execution_order_aggregates as
select
  eo.id as order_id,
  eo.decision_id,
  eo.agent_id,
  eo.position_episode_id,
  eo.exchange,
  eo.symbol,
  eo.side,
  eo.execution_mode,
  eo.simulated,
  eo.status,
  eo.requested_quantity,
  coalesce(sum(ef.quantity), 0::numeric) as filled_quantity,
  greatest(
    eo.requested_quantity - coalesce(sum(ef.quantity), 0::numeric),
    0::numeric
  ) as remaining_quantity,
  case
    when coalesce(sum(ef.quantity), 0::numeric) > 0
    then (
      sum(ef.quantity * ef.fill_price_usd)
      / sum(ef.quantity)
    )
    else null
  end as average_fill_price_usd,
  count(ef.id)::bigint as fill_count,
  min(ef.filled_at) as first_fill_at,
  max(ef.filled_at) as latest_fill_at,
  eo.created_at,
  eo.updated_at
from public.execution_orders eo
left join public.execution_fills ef
  on ef.order_id = eo.id
group by
  eo.id,
  eo.decision_id,
  eo.agent_id,
  eo.position_episode_id,
  eo.exchange,
  eo.symbol,
  eo.side,
  eo.execution_mode,
  eo.simulated,
  eo.status,
  eo.requested_quantity,
  eo.created_at,
  eo.updated_at;

commit;
