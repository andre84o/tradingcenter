begin;

create table public.position_episodes (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  symbol text not null,
  opened_at timestamptz not null,
  closed_at timestamptz,
  created_at timestamptz not null default now(),
  check (closed_at is null or closed_at >= opened_at)
);

create unique index position_episodes_one_open_per_symbol_idx
  on public.position_episodes(agent_id, symbol)
  where closed_at is null;

create index position_episodes_agent_symbol_time_idx
  on public.position_episodes(
    agent_id,
    symbol,
    opened_at desc
  );

insert into public.position_episodes (
  id,
  agent_id,
  symbol,
  opened_at,
  closed_at
)
select
  tlo.id,
  tlo.agent_id,
  tlo.symbol,
  tlo.opened_at,
  tlo.closed_at
from public.trade_learning_outcomes tlo
on conflict (id) do nothing;

alter table public.trade_learning_outcomes
  add column if not exists position_episode_id uuid
    references public.position_episodes(id) on delete restrict;

update public.trade_learning_outcomes
set position_episode_id = id
where position_episode_id is null;

alter table public.trade_learning_outcomes
  alter column position_episode_id set not null;

create unique index if not exists
  trade_learning_outcomes_position_episode_unique
  on public.trade_learning_outcomes(position_episode_id);

insert into public.position_episodes (
  agent_id,
  symbol,
  opened_at,
  closed_at
)
select
  p.agent_id,
  p.symbol,
  p.opened_at,
  null
from public.paper_positions p
where not exists (
  select 1
  from public.position_episodes pe
  where pe.agent_id = p.agent_id
    and pe.symbol = p.symbol
    and pe.closed_at is null
);

alter table public.paper_positions
  add column if not exists position_episode_id uuid
    references public.position_episodes(id) on delete restrict;

update public.paper_positions p
set position_episode_id = pe.id
from public.position_episodes pe
where p.position_episode_id is null
  and pe.agent_id = p.agent_id
  and pe.symbol = p.symbol
  and pe.closed_at is null;

alter table public.paper_positions
  alter column position_episode_id set not null;

create unique index if not exists
  paper_positions_position_episode_unique
  on public.paper_positions(position_episode_id);

alter table public.trades
  add column if not exists position_episode_id uuid
    references public.position_episodes(id) on delete restrict;

update public.trades tr
set position_episode_id = tlo.position_episode_id
from public.trade_learning_outcomes tlo
where tr.position_episode_id is null
  and (
    tr.id = any(tlo.entry_trade_ids)
    or tr.id = any(tlo.exit_trade_ids)
  );

update public.trades tr
set position_episode_id = p.position_episode_id
from public.paper_positions p
where tr.position_episode_id is null
  and tr.agent_id = p.agent_id
  and tr.symbol = p.symbol
  and tr.execution_mode = 'paper'
  and tr.simulated = true
  and tr.created_at >= p.opened_at;

create index if not exists trades_position_episode_idx
  on public.trades(position_episode_id, created_at, id)
  where position_episode_id is not null;

create or replace function public.enforce_position_episode_integrity()
returns trigger
language plpgsql
as $$
begin
  if tg_op = 'DELETE' then
    raise exception 'position_episodes is append-preserving and cannot be deleted';
  end if;

  if new.id is distinct from old.id
     or new.agent_id is distinct from old.agent_id
     or new.symbol is distinct from old.symbol
     or new.opened_at is distinct from old.opened_at
     or new.created_at is distinct from old.created_at then
    raise exception 'position episode identity/provenance is immutable';
  end if;

  if old.closed_at is not null
     and new.closed_at is distinct from old.closed_at then
    raise exception 'closed position episode cannot be reopened or rewritten';
  end if;

  return new;
end;
$$;

create trigger position_episodes_integrity
before update or delete on public.position_episodes
for each row execute function public.enforce_position_episode_integrity();

commit;
