begin;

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
    parent_id, generation, lineage, model_provider, model_name,
    birth_capital_usd, gross_equity_usd, net_equity_usd,
    peak_net_equity_usd, status, genome, execution_mode,
    trading_style, max_holding_minutes,
    lifecycle_state, lifecycle_policy_version,
    risk_policy_version, lifecycle_updated_at
  )
  values (
    parent_row.id, parent_row.generation + 1, parent_row.lineage,
    parent_row.model_provider, parent_row.model_name, child_capital,
    child_capital, child_capital, child_capital, 'active',
    p_child_genome, parent_row.execution_mode,
    parent_row.trading_style, parent_row.max_holding_minutes,
    child_lifecycle_state,
    parent_row.lifecycle_policy_version,
    parent_row.risk_policy_version,
    case
      when child_lifecycle_state is null then null
      else now()
    end
  )
  returning id into child_id;

  insert into public.paper_accounts (
    agent_id, cash_balance_usd
  )
  values (child_id, child_capital);

  update public.agents
     set reproduction_count = reproduction_count + 1,
         reproduced_at = now(),
         last_reproduction_at = now(),
         updated_at = now()
   where id = p_parent_id;

  insert into public.agent_ledger (
    agent_id, category, amount_usd, reference_id, metadata
  )
  values
  (
    p_parent_id, 'capital_allocation', -child_capital,
    child_id::text,
    jsonb_build_object(
      'event', 'reproduction',
      'direction', 'parent_to_child',
      'lifecycle_policy_version',
      parent_row.lifecycle_policy_version,
      'risk_policy_version',
      parent_row.risk_policy_version
    )
  ),
  (
    child_id, 'capital_allocation', child_capital,
    p_parent_id::text,
    jsonb_build_object(
      'event', 'birth',
      'direction', 'parent_to_child',
      'lifecycle_policy_version',
      parent_row.lifecycle_policy_version,
      'risk_policy_version',
      parent_row.risk_policy_version
    )
  );

  return child_id;
end;
$$;

commit;
