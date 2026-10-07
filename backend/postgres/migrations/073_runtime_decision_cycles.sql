alter table public.agent_cycles
  add column if not exists decision_context_fingerprint text;

update public.agent_cycles
   set decision_context_fingerprint =
       'intelligence:' || intelligence_run_id::text
 where decision_context_fingerprint is null;

alter table public.agent_cycles
  alter column decision_context_fingerprint set not null;

alter table public.agent_cycles
  drop constraint if exists agent_cycles_agent_id_intelligence_run_id_key;

create unique index if not exists agent_cycles_agent_context_uidx
  on public.agent_cycles(agent_id, decision_context_fingerprint);

create index if not exists agent_cycles_agent_intelligence_idx
  on public.agent_cycles(agent_id, intelligence_run_id);
