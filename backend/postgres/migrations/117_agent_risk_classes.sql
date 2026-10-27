-- Risk classes chosen by the system (S2, owner decision 2026-10-27).
-- docs/self-improving-system-plan.md, "S2. Stäng sidodörrarna";
-- docs/architecture.md, "Risk classes"; app/services/risk_classes.py.
--
-- Additive: two new tables and their triggers. No existing table, row,
-- PAPER behaviour, Risk Guard limit or LIVE setting changes. The colony
-- reads and writes them only while PAPER_RISK_CLASSES_ENABLED is true.
--
-- * agent_risk_class_events: every class an agent gets (initial LOW, a
--   changed strategy version, promotion, demotion), with the baseline net
--   equity the class started from. Append-only: UPDATE, DELETE and TRUNCATE
--   are refused, so the history of who traded at which risk cannot be
--   rewritten. The latest row per agent is its current class.
-- * agent_risk_class_peaks: the highest net equity since the agent's latest
--   class event (the drawdown reference for demotion and death). One row
--   per agent; the peak may only rise for the same event and is reset only
--   by a newer event of that agent.
begin;

create table if not exists public.agent_risk_class_events (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  risk_class text not null check (risk_class in ('LOW', 'NORMAL', 'HIGH')),
  previous_class text check (
    previous_class is null or previous_class in ('LOW', 'NORMAL', 'HIGH')
  ),
  reason text not null check (
    reason in ('initial', 'strategy_changed', 'promoted', 'demoted')
  ),
  policy_version text not null check (btrim(policy_version) <> ''),
  strategy_version_id uuid references public.strategy_versions(id) on delete restrict,
  baseline_net_equity_usd numeric(20, 8) not null check (baseline_net_equity_usd > 0),
  evidence jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now()
);

create index if not exists agent_risk_class_events_agent_idx
  on public.agent_risk_class_events (agent_id, id desc);

create or replace function public.agent_risk_class_events_append_only()
returns trigger
language plpgsql
as $$
begin
  raise exception 'agent_risk_class_events is append-only (% refused)', tg_op;
end
$$;

drop trigger if exists agent_risk_class_events_no_update_delete
  on public.agent_risk_class_events;
create trigger agent_risk_class_events_no_update_delete
  before update or delete on public.agent_risk_class_events
  for each row execute function public.agent_risk_class_events_append_only();

drop trigger if exists agent_risk_class_events_no_truncate
  on public.agent_risk_class_events;
create trigger agent_risk_class_events_no_truncate
  before truncate on public.agent_risk_class_events
  for each statement execute function public.agent_risk_class_events_append_only();

create table if not exists public.agent_risk_class_peaks (
  agent_id uuid primary key references public.agents(id) on delete restrict,
  class_event_id bigint not null
    references public.agent_risk_class_events(id) on delete restrict,
  peak_net_equity_usd numeric(20, 8) not null check (peak_net_equity_usd > 0),
  updated_at timestamptz not null default now()
);

create or replace function public.agent_risk_class_peaks_guard()
returns trigger
language plpgsql
as $$
declare
  event_agent uuid;
begin
  select agent_id into event_agent
    from public.agent_risk_class_events
   where id = new.class_event_id;
  if event_agent is distinct from new.agent_id then
    raise exception 'agent_risk_class_peaks: event % is not agent %',
      new.class_event_id, new.agent_id;
  end if;
  if tg_op = 'UPDATE' then
    if new.class_event_id < old.class_event_id then
      raise exception 'agent_risk_class_peaks: event may not go back';
    end if;
    if new.class_event_id = old.class_event_id
       and new.peak_net_equity_usd < old.peak_net_equity_usd then
      raise exception 'agent_risk_class_peaks: peak may only rise';
    end if;
  end if;
  return new;
end
$$;

drop trigger if exists agent_risk_class_peaks_guard on public.agent_risk_class_peaks;
create trigger agent_risk_class_peaks_guard
  before insert or update on public.agent_risk_class_peaks
  for each row execute function public.agent_risk_class_peaks_guard();

create or replace function public.agent_risk_class_peaks_no_delete()
returns trigger
language plpgsql
as $$
begin
  raise exception 'agent_risk_class_peaks rows are never removed (% refused)', tg_op;
end
$$;

drop trigger if exists agent_risk_class_peaks_no_delete on public.agent_risk_class_peaks;
create trigger agent_risk_class_peaks_no_delete
  before delete on public.agent_risk_class_peaks
  for each row execute function public.agent_risk_class_peaks_no_delete();

commit;
