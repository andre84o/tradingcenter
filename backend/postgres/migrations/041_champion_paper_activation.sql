begin;

-- Champion -> PAPER Activation v1.
-- Activation identity is immutable. Authority state is append-only in events.
-- No row in this migration grants execution authority by itself.

create unique index if not exists
  champion_history_id_strategy_version_unique_idx
  on public.champion_history(id, strategy_version_id);

create unique index if not exists
  promotion_gate_decisions_id_strategy_version_unique_idx
  on public.promotion_gate_decisions(
    id,
    challenger_strategy_version_id
  );

create table public.paper_strategy_activations (
  id bigserial primary key,
  champion_history_id bigint not null unique
    references public.champion_history(id) on delete restrict,
  promotion_gate_decision_id bigint
    references public.promotion_gate_decisions(id) on delete restrict,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  source_activation_id bigint
    references public.paper_strategy_activations(id) on delete restrict,
  activation_reason text not null
    check (
      activation_reason in (
        'PROMOTION_GATE_PROMOTED',
        'ROLLBACK'
      )
    ),
  activation_evidence_fingerprint text not null
    check (length(activation_evidence_fingerprint) = 64),
  provenance jsonb not null default '{}'::jsonb
    check (jsonb_typeof(provenance) = 'object'),
  created_at timestamptz not null default now(),
  unique (id, strategy_version_id),
  foreign key (champion_history_id, strategy_version_id)
    references public.champion_history(id, strategy_version_id)
    on delete restrict,
  foreign key (promotion_gate_decision_id, strategy_version_id)
    references public.promotion_gate_decisions(
      id,
      challenger_strategy_version_id
    )
    on delete restrict,
  foreign key (source_activation_id, strategy_version_id)
    references public.paper_strategy_activations(
      id,
      strategy_version_id
    )
    on delete restrict,
  check (
    (
      activation_reason = 'PROMOTION_GATE_PROMOTED'
      and promotion_gate_decision_id is not null
      and source_activation_id is null
    )
    or (
      activation_reason = 'ROLLBACK'
      and source_activation_id is not null
    )
  )
);

create index paper_strategy_activations_strategy_idx
  on public.paper_strategy_activations(
    strategy_version_id,
    created_at desc,
    id desc
  );

create table public.paper_strategy_activation_events (
  id bigserial primary key,
  activation_id bigint not null
    references public.paper_strategy_activations(id) on delete restrict,
  from_status text,
  to_status text not null,
  reason_code text not null
    check (btrim(reason_code) <> ''),
  state_machine_version text not null
    check (btrim(state_machine_version) <> ''),
  actor text not null
    check (btrim(actor) <> ''),
  evidence jsonb not null default '{}'::jsonb
    check (jsonb_typeof(evidence) = 'object'),
  created_at timestamptz not null default now(),
  check (
    from_status is null
    or from_status in (
      'PENDING',
      'ACTIVE',
      'DRAINING',
      'SUSPENDED',
      'REVOKED'
    )
  ),
  check (
    to_status in (
      'PENDING',
      'ACTIVE',
      'DRAINING',
      'SUSPENDED',
      'REVOKED'
    )
  )
);

create index paper_strategy_activation_events_activation_idx
  on public.paper_strategy_activation_events(
    activation_id,
    created_at desc,
    id desc
  );

-- A canonical PAPER agent is provisioned only when an activation is allowed
-- to become ACTIVE. Keeping the link separate preserves activation immutability.
create table public.paper_strategy_activation_agents (
  activation_id bigint primary key
    references public.paper_strategy_activations(id) on delete restrict,
  agent_id uuid not null unique
    references public.agents(id) on delete restrict,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  created_at timestamptz not null default now(),
  foreign key (activation_id, strategy_version_id)
    references public.paper_strategy_activations(
      id,
      strategy_version_id
    )
    on delete restrict
);

alter table public.agents
  add column if not exists execution_role text not null
    default 'evolution',
  add column if not exists strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict;

alter table public.agents
  drop constraint if exists agents_execution_role_check;

alter table public.agents
  add constraint agents_execution_role_check
  check (execution_role in ('evolution', 'champion'));

create index if not exists agents_execution_role_idx
  on public.agents(execution_role, status)
  where execution_mode = 'paper';

create index if not exists
  agents_champion_strategy_version_idx
  on public.agents(strategy_version_id, born_at desc)
  where execution_role = 'champion'
    and strategy_version_id is not null;

create or replace function public.enforce_paper_activation_event_transition()
returns trigger
language plpgsql
as $$
declare
  previous_status text;
begin
  -- Serialize transitions per immutable activation.
  perform 1
    from public.paper_strategy_activations
   where id = new.activation_id
   for update;

  if new.state_machine_version <> 'activation-state-machine-v1' then
    raise exception 'unsupported activation state machine version: %',
      new.state_machine_version;
  end if;

  select e.to_status
    into previous_status
    from public.paper_strategy_activation_events e
   where e.activation_id = new.activation_id
   order by e.created_at desc, e.id desc
   limit 1;

  if previous_status is null then
    if new.from_status is not null or new.to_status <> 'PENDING' then
      raise exception
        'activation must start with NULL -> PENDING';
    end if;
    return new;
  end if;

  if new.from_status is distinct from previous_status then
    raise exception
      'activation from_status % does not match current status %',
      new.from_status,
      previous_status;
  end if;

  if previous_status = 'PENDING' and new.to_status = 'ACTIVE' then
    return new;
  elsif previous_status = 'ACTIVE'
    and new.to_status in ('DRAINING', 'SUSPENDED', 'REVOKED') then
    return new;
  elsif previous_status = 'SUSPENDED'
    and new.to_status in ('ACTIVE', 'REVOKED') then
    return new;
  elsif previous_status = 'DRAINING' and new.to_status = 'REVOKED' then
    return new;
  end if;

  raise exception
    'invalid activation transition % -> % for %',
    previous_status,
    new.to_status,
    new.state_machine_version;
end;
$$;

create trigger paper_strategy_activation_event_transition_guard
before insert on public.paper_strategy_activation_events
for each row
execute function public.enforce_paper_activation_event_transition();

create trigger paper_strategy_activations_immutable
before update or delete on public.paper_strategy_activations
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_strategy_activation_events_append_only
before update or delete on public.paper_strategy_activation_events
for each row execute function public.reject_strategy_history_mutation();

create trigger paper_strategy_activation_agents_immutable
before update or delete on public.paper_strategy_activation_agents
for each row execute function public.reject_strategy_history_mutation();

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
  aa.agent_id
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
