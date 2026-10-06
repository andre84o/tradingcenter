begin;

-- Agent Strategy Upgrade / Lifecycle v1.
-- A promoted Champion upgrades the existing PAPER agent in place instead of
-- provisioning a replacement agent with fresh capital.
--
-- Activation history remains immutable. One long-lived agent may therefore
-- appear in multiple immutable activation bindings over time.
alter table public.paper_strategy_activation_agents
  drop constraint if exists paper_strategy_activation_agents_agent_id_key;

create index if not exists
  paper_strategy_activation_agents_agent_created_idx
  on public.paper_strategy_activation_agents(
    agent_id,
    created_at desc,
    activation_id desc
  );

create table public.agent_strategy_assignments (
  id bigserial primary key,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  activation_id bigint not null unique
    references public.paper_strategy_activations(id) on delete restrict,
  champion_history_id bigint not null,
  previous_strategy_version_id uuid
    references public.strategy_versions(id) on delete restrict,
  strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  assignment_kind text not null
    check (
      assignment_kind in (
        'CHAMPION_UPGRADE',
        'ROLLBACK_RESTORE'
      )
    ),
  identity_snapshot jsonb not null
    check (jsonb_typeof(identity_snapshot) = 'object'),
  previous_genome jsonb not null
    check (jsonb_typeof(previous_genome) = 'object'),
  strategy_config_snapshot jsonb not null
    check (jsonb_typeof(strategy_config_snapshot) = 'object'),
  provenance jsonb not null default '{}'::jsonb
    check (jsonb_typeof(provenance) = 'object'),
  created_at timestamptz not null default now(),
  foreign key (activation_id, strategy_version_id)
    references public.paper_strategy_activations(
      id,
      strategy_version_id
    )
    on delete restrict,
  foreign key (champion_history_id, strategy_version_id)
    references public.champion_history(
      id,
      strategy_version_id
    )
    on delete restrict,
  unique (agent_id, activation_id, strategy_version_id)
);

create index
  agent_strategy_assignments_agent_created_idx
  on public.agent_strategy_assignments(
    agent_id,
    created_at desc,
    id desc
  );

create index
  agent_strategy_assignments_strategy_created_idx
  on public.agent_strategy_assignments(
    strategy_version_id,
    created_at desc,
    id desc
  );

create trigger agent_strategy_assignments_append_only
before update or delete on public.agent_strategy_assignments
for each row execute function public.reject_strategy_history_mutation();

commit;
