begin;

-- Clone/Colony Child provenance v1.
--
-- Research Children remain research-only artifacts inside the existing
-- D4 -> E1 -> E2 -> E3 -> E4 closed-learning pipeline. They are not agents,
-- do not receive capital, and do not enter colony lifecycle.
--
-- Clone Children are real PAPER agents. This migration records exactly which
-- immutable strategy version the parent was running when a clone was born,
-- without granting the child Champion execution authority.

create table if not exists public.reproduction_events (
  id uuid primary key default gen_random_uuid(),
  parent_agent_id uuid not null
    references public.agents(id) on delete restrict,
  child_agent_id uuid not null unique
    references public.agents(id) on delete restrict,
  parent_strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  parent_lifecycle_state text,
  parent_execution_role text not null
    check (parent_execution_role in ('evolution', 'champion')),
  parent_net_equity_usd numeric(20, 8) not null
    check (parent_net_equity_usd >= 0),
  child_birth_capital_usd numeric(20, 8) not null
    check (child_birth_capital_usd > 0),
  occurred_at timestamptz not null default now()
);

create index if not exists reproduction_events_parent_idx
  on public.reproduction_events(parent_agent_id, occurred_at);

create index if not exists reproduction_events_parent_strategy_idx
  on public.reproduction_events(
    parent_strategy_version_id,
    occurred_at
  )
  where parent_strategy_version_id is not null;

drop trigger if exists reproduction_events_append_only
  on public.reproduction_events;
create trigger reproduction_events_append_only
before update or delete on public.reproduction_events
for each row execute function public.reject_strategy_history_mutation();

alter table public.agents
  add column if not exists strategy_version_id_at_birth uuid
    references public.strategy_versions(id) on delete restrict;

create index if not exists agents_strategy_version_at_birth_idx
  on public.agents(strategy_version_id_at_birth)
  where strategy_version_id_at_birth is not null;

create or replace function public.enforce_agent_birth_strategy_immutable()
returns trigger
language plpgsql
as $birth_strategy$
begin
  if NEW.strategy_version_id_at_birth
     is distinct from OLD.strategy_version_id_at_birth then
    raise exception
      'agents.strategy_version_id_at_birth is immutable after birth';
  end if;
  return NEW;
end;
$birth_strategy$;

drop trigger if exists agents_birth_strategy_immutable
  on public.agents;
create trigger agents_birth_strategy_immutable
before update of strategy_version_id_at_birth on public.agents
for each row execute function public.enforce_agent_birth_strategy_immutable();

-- Keep the exact existing two-argument function signature. PostgreSQL overloads
-- functions by argument types; adding a third defaulted parameter would create
-- a second function instead of replacing the runtime function used by Colony.
create or replace function public.clone_paper_agent(
  p_parent_id uuid,
  p_child_genome jsonb
)
returns uuid
language plpgsql
as $$
declare
  parent_row public.agents%rowtype;
  account_row public.paper_accounts%rowtype;
  child_id uuid;
  child_capital numeric(20, 8);
  child_lifecycle_state text;
begin
  select *
    into parent_row
    from public.agents
   where id = p_parent_id
   for update;

  if parent_row.id is null then
    raise exception 'parent agent not found';
  end if;

  if parent_row.status <> 'active' then
    return null;
  end if;

  if parent_row.execution_halted then
    return null;
  end if;

  if (
    parent_row.lifecycle_policy_version <> 'legacy-lifecycle-v0'
    and parent_row.lifecycle_state is distinct from 'ACTIVE'
  ) then
    return null;
  end if;

  -- Do not reject execution_role='champion' here. The runtime lifecycle gate
  -- permits reproduction only for an exactly ACTIVE Champion activation.
  -- The child itself is explicitly born as execution_role='evolution'.

  child_capital := parent_row.birth_capital_usd;

  if parent_row.net_equity_usd < child_capital * 3 then
    return null;
  end if;

  select *
    into account_row
    from public.paper_accounts
   where agent_id = p_parent_id
   for update;

  if account_row.agent_id is null
     or account_row.cash_balance_usd < child_capital then
    return null;
  end if;

  update public.paper_accounts
     set cash_balance_usd = cash_balance_usd - child_capital,
         updated_at = now()
   where agent_id = p_parent_id;

  child_lifecycle_state := case
    when parent_row.lifecycle_policy_version = 'legacy-lifecycle-v0'
      then null
    else 'ACTIVE'
  end;

  insert into public.agents (
    parent_id,
    generation,
    lineage,
    model_provider,
    model_name,
    birth_capital_usd,
    gross_equity_usd,
    net_equity_usd,
    peak_net_equity_usd,
    status,
    genome,
    execution_mode,
    trading_style,
    max_holding_minutes,
    lifecycle_state,
    lifecycle_policy_version,
    risk_policy_version,
    lifecycle_updated_at,
    execution_role,
    strategy_version_id,
    strategy_version_id_at_birth
  )
  values (
    parent_row.id,
    parent_row.generation + 1,
    parent_row.lineage,
    parent_row.model_provider,
    parent_row.model_name,
    child_capital,
    child_capital,
    child_capital,
    child_capital,
    'active',
    p_child_genome,
    parent_row.execution_mode,
    parent_row.trading_style,
    parent_row.max_holding_minutes,
    child_lifecycle_state,
    parent_row.lifecycle_policy_version,
    parent_row.risk_policy_version,
    case
      when child_lifecycle_state is null then null
      else now()
    end,
    'evolution',
    null,
    parent_row.strategy_version_id
  )
  returning id into child_id;

  insert into public.paper_accounts (
    agent_id,
    cash_balance_usd
  )
  values (child_id, child_capital);

  update public.agents
     set reproduction_count = reproduction_count + 1,
         reproduced_at = now(),
         last_reproduction_at = now(),
         updated_at = now()
   where id = p_parent_id;

  insert into public.agent_ledger (
    agent_id,
    category,
    amount_usd,
    reference_id,
    metadata
  )
  values
  (
    p_parent_id,
    'capital_allocation',
    -child_capital,
    child_id::text,
    jsonb_build_object(
      'event', 'reproduction',
      'direction', 'parent_to_child',
      'lifecycle_policy_version',
      parent_row.lifecycle_policy_version,
      'risk_policy_version',
      parent_row.risk_policy_version,
      'parent_execution_role',
      coalesce(parent_row.execution_role, 'evolution'),
      'parent_strategy_version_id',
      parent_row.strategy_version_id
    )
  ),
  (
    child_id,
    'capital_allocation',
    child_capital,
    p_parent_id::text,
    jsonb_build_object(
      'event', 'birth',
      'direction', 'parent_to_child',
      'lifecycle_policy_version',
      parent_row.lifecycle_policy_version,
      'risk_policy_version',
      parent_row.risk_policy_version,
      'execution_role',
      'evolution',
      'strategy_version_id_at_birth',
      parent_row.strategy_version_id
    )
  );

  insert into public.reproduction_events (
    parent_agent_id,
    child_agent_id,
    parent_strategy_version_id,
    parent_lifecycle_state,
    parent_execution_role,
    parent_net_equity_usd,
    child_birth_capital_usd
  )
  values (
    parent_row.id,
    child_id,
    parent_row.strategy_version_id,
    parent_row.lifecycle_state,
    coalesce(parent_row.execution_role, 'evolution'),
    parent_row.net_equity_usd,
    child_capital
  );

  return child_id;
end;
$$;

commit;
