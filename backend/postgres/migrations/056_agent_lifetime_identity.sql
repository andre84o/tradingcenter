begin;

alter table public.agents
  add column agent_number bigint;

with numbered as (
  select
    id,
    row_number() over (
      order by born_at asc, created_at asc, id asc
    )::bigint as agent_number
  from public.agents
)
update public.agents a
set agent_number = numbered.agent_number
from numbered
where a.id = numbered.id;

alter table public.agents
  alter column agent_number set not null;

alter table public.agents
  add constraint agents_agent_number_positive
  check (agent_number > 0);

create unique index agents_agent_number_unique
  on public.agents(agent_number);

create table public.agent_number_counter (
  singleton boolean primary key default true
    check (singleton),
  last_number bigint not null
    check (last_number >= 0)
);

insert into public.agent_number_counter (
  singleton,
  last_number
)
select
  true,
  coalesce(max(agent_number), 0)
from public.agents;

create or replace function public.assign_agent_number()
returns trigger
language plpgsql
as $$
begin
  if new.agent_number is null then
    update public.agent_number_counter
    set last_number = last_number + 1
    where singleton = true
    returning last_number into new.agent_number;

    if new.agent_number is null then
      raise exception 'agent number counter is unavailable';
    end if;
  else
    update public.agent_number_counter
    set last_number = greatest(last_number, new.agent_number)
    where singleton = true;
  end if;

  return new;
end;
$$;

create trigger agents_assign_agent_number
before insert on public.agents
for each row execute function public.assign_agent_number();

commit;
