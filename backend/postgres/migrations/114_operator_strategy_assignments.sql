-- Operator strategy assignments (docs/architecture.md, "Operator strategy
-- assignment"). Owner decision 2026-10-25: in PAPER the operator may give an
-- agent a validated research strategy directly, without the Champion path
-- (Promotion Gate, PAPER Shadow, activation), to see how it trades on live
-- prices.
--
-- Additive. One new table and two widened role checks:
--
-- * operator_strategy_assignments: one row per assignment, written only by
--   backend/scripts/assign_agent_strategy.py --operator-approved; at most one
--   active row per agent. It keeps the agent's previous genome, strategy
--   version and role so --revert restores them exactly.
-- * agents.execution_role gains 'operator' (an agent running its assigned
--   strategy); reproduction_events.parent_execution_role gains it too, so an
--   operator agent that reproduces records its role like a Champion does.
--
-- Nothing here grants LIVE, futures or SHORT permission, changes Risk Guard
-- or a Champion. PAPER lets an 'operator' agent run its assigned strategy only
-- while PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED is true and the agent's
-- strategy_version_id equals its active assignment (fail closed otherwise).
begin;

create table if not exists public.operator_strategy_assignments (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  candidate_id uuid,
  status text not null default 'active' check (status in ('active', 'reverted')),
  operator text not null check (btrim(operator) <> ''),
  motivation text not null check (length(btrim(motivation)) >= 10),
  previous_genome jsonb not null,
  previous_strategy_version_id uuid,
  previous_execution_role text not null,
  previous_trading_style text,
  previous_max_holding_minutes integer,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  reverted_at timestamptz,
  reverted_by text,
  check ((status = 'reverted') = (reverted_at is not null))
);

create unique index if not exists operator_strategy_assignments_one_active
  on public.operator_strategy_assignments(agent_id)
  where status = 'active';

alter table public.agents
  drop constraint if exists agents_execution_role_check;

alter table public.agents
  add constraint agents_execution_role_check
  check (execution_role in ('evolution', 'champion', 'operator'));

do $$
declare
  name text;
begin
  for name in
    select con.conname
      from pg_constraint con
      join pg_class rel on rel.oid = con.conrelid
      join pg_namespace nsp on nsp.oid = rel.relnamespace
     where nsp.nspname = 'public'
       and rel.relname = 'reproduction_events'
       and con.contype = 'c'
       and pg_get_constraintdef(con.oid) like '%parent_execution_role%'
  loop
    execute format('alter table public.reproduction_events drop constraint %I', name);
  end loop;
end $$;

alter table public.reproduction_events
  add constraint reproduction_events_parent_execution_role_check
  check (parent_execution_role in ('evolution', 'champion', 'operator'));

commit;
