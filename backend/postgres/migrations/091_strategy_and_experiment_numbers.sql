-- Run numbers shown in Strategy Lab (presentation identity only), as
-- agents.agent_number in 056: strategy_candidates.strategy_number and
-- research_experiments.experiment_number. Existing rows are numbered in
-- creation order (created_at, id); new rows get the next number from a
-- counter in a BEFORE INSERT trigger, so every insert path and every worker
-- release is covered without code changes. Numbers are unique and never
-- reused; an insert that is rolled back or ends in ON CONFLICT leaves a gap.
-- id stays the technical identity; no other column changes.
begin;

alter table public.strategy_candidates
  add column strategy_number bigint;

with numbered as (
  select
    id,
    row_number() over (order by created_at asc, id asc)::bigint as strategy_number
  from public.strategy_candidates
)
update public.strategy_candidates t
set strategy_number = numbered.strategy_number
from numbered
where t.id = numbered.id;

alter table public.strategy_candidates
  alter column strategy_number set not null;

alter table public.strategy_candidates
  add constraint strategy_candidates_strategy_number_positive
  check (strategy_number > 0);

create unique index strategy_candidates_strategy_number_unique
  on public.strategy_candidates(strategy_number);

create table public.strategy_number_counter (
  singleton boolean primary key default true
    check (singleton),
  last_number bigint not null
    check (last_number >= 0)
);

insert into public.strategy_number_counter (singleton, last_number)
select true, coalesce(max(strategy_number), 0)
from public.strategy_candidates;

create or replace function public.assign_strategy_number()
returns trigger
language plpgsql
as $$
begin
  if new.strategy_number is null then
    update public.strategy_number_counter
    set last_number = last_number + 1
    where singleton = true
    returning last_number into new.strategy_number;

    if new.strategy_number is null then
      raise exception 'strategy_number counter is unavailable';
    end if;
  else
    update public.strategy_number_counter
    set last_number = greatest(last_number, new.strategy_number)
    where singleton = true;
  end if;

  return new;
end;
$$;

create trigger strategy_candidates_assign_strategy_number
before insert on public.strategy_candidates
for each row execute function public.assign_strategy_number();

alter table public.research_experiments
  add column experiment_number bigint;

with numbered as (
  select
    id,
    row_number() over (order by created_at asc, id asc)::bigint as experiment_number
  from public.research_experiments
)
update public.research_experiments t
set experiment_number = numbered.experiment_number
from numbered
where t.id = numbered.id;

alter table public.research_experiments
  alter column experiment_number set not null;

alter table public.research_experiments
  add constraint research_experiments_experiment_number_positive
  check (experiment_number > 0);

create unique index research_experiments_experiment_number_unique
  on public.research_experiments(experiment_number);

create table public.experiment_number_counter (
  singleton boolean primary key default true
    check (singleton),
  last_number bigint not null
    check (last_number >= 0)
);

insert into public.experiment_number_counter (singleton, last_number)
select true, coalesce(max(experiment_number), 0)
from public.research_experiments;

create or replace function public.assign_experiment_number()
returns trigger
language plpgsql
as $$
begin
  if new.experiment_number is null then
    update public.experiment_number_counter
    set last_number = last_number + 1
    where singleton = true
    returning last_number into new.experiment_number;

    if new.experiment_number is null then
      raise exception 'experiment_number counter is unavailable';
    end if;
  else
    update public.experiment_number_counter
    set last_number = greatest(last_number, new.experiment_number)
    where singleton = true;
  end if;

  return new;
end;
$$;

create trigger research_experiments_assign_experiment_number
before insert on public.research_experiments
for each row execute function public.assign_experiment_number();

commit;
