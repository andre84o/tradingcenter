-- Autonomous replacement of a paused agent (owner decision 2026-10-27: the
-- whole chain is self-running). docs/architecture.md, "Autonomous
-- replacement"; app/services/autonomous_replacement.py.
--
-- Additive. When the risk classes (v2, migration 118) pause an agent whose
-- strategy failed in PAPER, the colony gives it the next validated strategy
-- through the operator assignment path, with the system as the writer:
--
-- * operator_strategy_assignments.status gains 'replaced': the failed
--   strategy's assignment is closed by the replacement (reverted_at and
--   reverted_by record when and by whom), never deleted.
-- * agent_strategy_replacements: one row per pause that waits for, or got,
--   a replacement. 'waiting' (at most one per agent) is the dashboard's
--   signal that no validated strategy is available; 'replaced' records the
--   assignment it ended in. Written only by the colony while
--   PAPER_AUTONOMOUS_REPLACEMENT_ENABLED is true.
--
-- Nothing here changes Risk Guard, a Champion, a risk class limit, LIVE,
-- futures or SHORT. The replaced agent starts again in LOW (a new risk class
-- event on its first cycle) and trades only while
-- PAPER_OPERATOR_STRATEGY_EXECUTION_ENABLED is true, as every operator agent.
begin;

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
       and rel.relname = 'operator_strategy_assignments'
       and con.contype = 'c'
       and pg_get_constraintdef(con.oid) like '%status%'
  loop
    execute format('alter table public.operator_strategy_assignments drop constraint %I', name);
  end loop;
end $$;

alter table public.operator_strategy_assignments
  add constraint operator_strategy_assignments_status_check
  check (status in ('active', 'reverted', 'replaced'));

alter table public.operator_strategy_assignments
  add constraint operator_strategy_assignments_closed_check
  check ((status <> 'active') = (reverted_at is not null));

create table if not exists public.agent_strategy_replacements (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  failed_strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  status text not null default 'waiting' check (status in ('waiting', 'replaced')),
  policy_version text not null check (btrim(policy_version) <> ''),
  replacement_strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  replacement_candidate_id uuid,
  assignment_id bigint
    references public.operator_strategy_assignments(id) on delete restrict,
  checks integer not null default 0,
  last_checked_at timestamptz,
  last_reason text,
  evidence jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  replaced_at timestamptz,
  check ((status = 'replaced') = (replaced_at is not null)),
  check ((status = 'replaced') = (assignment_id is not null))
);

create unique index if not exists agent_strategy_replacements_one_waiting
  on public.agent_strategy_replacements(agent_id)
  where status = 'waiting';

create index if not exists agent_strategy_replacements_agent_idx
  on public.agent_strategy_replacements(agent_id, id desc);

commit;
