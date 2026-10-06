begin;

alter table public.paper_strategy_activations
  add column if not exists source_seed_champion_history_id bigint;

do $$
declare
  constraint_name text;
begin
  for constraint_name in
    select c.conname
    from pg_constraint c
    join pg_class t on t.oid = c.conrelid
    join pg_namespace n on n.oid = t.relnamespace
    where n.nspname = 'public'
      and t.relname = 'paper_strategy_activations'
      and c.contype = 'c'
      and pg_get_constraintdef(c.oid)
          ilike '%source_activation_id%'
      and pg_get_constraintdef(c.oid)
          ilike '%activation_reason%'
  loop
    execute format(
      'alter table public.paper_strategy_activations '
      'drop constraint %I',
      constraint_name
    );
  end loop;
end
$$;

alter table public.paper_strategy_activations
  add constraint
    paper_strategy_activations_source_seed_champion_history_id_fkey
  foreign key (source_seed_champion_history_id)
  references public.champion_history(id)
  on delete restrict;

alter table public.paper_strategy_activations
  add constraint paper_strategy_activations_source_seed_version_fkey
  foreign key (
    source_seed_champion_history_id,
    strategy_version_id
  )
  references public.champion_history(
    id,
    strategy_version_id
  )
  on delete restrict;

alter table public.paper_strategy_activations
  add constraint paper_strategy_activations_source_check
  check (
    (
      activation_reason = 'PROMOTION_GATE_PROMOTED'
      and promotion_gate_decision_id is not null
      and source_activation_id is null
      and source_seed_champion_history_id is null
    )
    or (
      activation_reason = 'ROLLBACK'
      and (
        (
          source_activation_id is not null
          and source_seed_champion_history_id is null
        )
        or (
          source_activation_id is null
          and source_seed_champion_history_id is not null
        )
      )
    )
  );

create index if not exists
  paper_strategy_activations_seed_source_idx
  on public.paper_strategy_activations(
    source_seed_champion_history_id
  )
  where source_seed_champion_history_id is not null;

create or replace view public.current_paper_strategy_activations as
select
  a.id as activation_id,
  a.champion_history_id,
  a.promotion_gate_decision_id,
  a.strategy_version_id,
  a.source_activation_id,
  a.activation_reason,
  a.activation_evidence_fingerprint,
  a.provenance,
  a.created_at as activation_created_at,
  e.id as latest_event_id,
  e.from_status,
  e.to_status as execution_authority_status,
  e.reason_code as latest_reason_code,
  e.state_machine_version,
  e.actor as latest_actor,
  e.evidence as latest_evidence,
  e.created_at as latest_event_at,
  aa.agent_id,
  a.source_seed_champion_history_id
from public.paper_strategy_activations a
join lateral (
  select event.*
  from public.paper_strategy_activation_events event
  where event.activation_id = a.id
  order by event.created_at desc, event.id desc
  limit 1
) e on true
left join public.paper_strategy_activation_agents aa
  on aa.activation_id = a.id;

commit;
