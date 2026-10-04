begin;

alter table public.agents
  add column lifecycle_state text,
  add column lifecycle_policy_version text not null
    default 'legacy-lifecycle-v0',
  add column risk_policy_version text not null
    default 'legacy-risk-v0',
  add column probation_started_at timestamptz,
  add column probation_start_completed_episode_count integer,
  add column probation_start_net_equity_usd numeric(20, 8),
  add column probation_start_peak_equity_usd numeric(20, 8),
  add column probation_start_drawdown_pct numeric(12, 10),
  add column probation_trigger_reason text,
  add column probation_trigger_metrics jsonb not null default '{}'::jsonb,
  add column probation_evidence_status text,
  add column retired_at timestamptz,
  add column death_reason text,
  add column lifecycle_updated_at timestamptz,
  add column reactivated_at timestamptz,
  add column reactivation_start_completed_episode_count integer,
  add column execution_halted boolean not null default false,
  add column execution_halt_reason text;

alter table public.agents
  add constraint agents_lifecycle_state_check
    check (
      lifecycle_state is null
      or lifecycle_state in ('ACTIVE', 'PROBATION', 'RETIRED', 'DEAD')
    ),
  add constraint agents_lifecycle_assignment_check
    check (
      (
        lifecycle_policy_version = 'legacy-lifecycle-v0'
        and lifecycle_state is null
      )
      or (
        lifecycle_policy_version <> 'legacy-lifecycle-v0'
        and lifecycle_state is not null
      )
    ),
  add constraint agents_probation_start_episode_count_check
    check (
      probation_start_completed_episode_count is null
      or probation_start_completed_episode_count >= 0
    ),
  add constraint agents_probation_start_net_equity_check
    check (
      probation_start_net_equity_usd is null
      or probation_start_net_equity_usd >= 0
    ),
  add constraint agents_probation_start_peak_equity_check
    check (
      probation_start_peak_equity_usd is null
      or probation_start_peak_equity_usd >= 0
    ),
  add constraint agents_probation_start_drawdown_check
    check (
      probation_start_drawdown_pct is null
      or probation_start_drawdown_pct between 0 and 1
    ),
  add constraint agents_probation_evidence_status_check
    check (
      probation_evidence_status is null
      or probation_evidence_status in (
        'COLLECTING',
        'SUFFICIENT',
        'STALLED'
      )
    ),
  add constraint agents_death_reason_check
    check (
      death_reason is null
      or death_reason in (
        'CAPITAL_FLOOR_BREACH',
        'MANUAL_PERMANENT_KILL'
      )
    ),
  add constraint agents_dead_metadata_check
    check (
      lifecycle_state is distinct from 'DEAD'
      or (
        died_at is not null
        and death_reason is not null
      )
    ),
  add constraint agents_retired_metadata_check
    check (
      lifecycle_state is distinct from 'RETIRED'
      or retired_at is not null
    ),
  add constraint agents_reactivation_episode_count_check
    check (
      reactivation_start_completed_episode_count is null
      or reactivation_start_completed_episode_count >= 0
    ),
  add constraint agents_execution_halt_reason_check
    check (
      execution_halt_reason is null
      or execution_halt_reason in (
        'TECHNICAL_FAILURE',
        'DATA_INTEGRITY_FAILURE',
        'MANUAL_SAFETY_STOP'
      )
    ),
  add constraint agents_execution_halt_consistency_check
    check (
      (
        execution_halted = false
        and execution_halt_reason is null
      )
      or (
        execution_halted = true
        and execution_halt_reason is not null
      )
    );

create index agents_lifecycle_state_idx
  on public.agents(lifecycle_policy_version, lifecycle_state)
  where lifecycle_state is not null;

create index agents_risk_policy_version_idx
  on public.agents(risk_policy_version);

alter table public.trade_learning_outcomes
  add column lifecycle_planned_risk_usd numeric(20, 8),
  add column lifecycle_pnl_usd numeric(20, 8),
  add column lifecycle_r numeric(20, 10),
  add column lifecycle_metric_version text,
  add column lifecycle_evidence_reliable boolean not null default false,
  add column lifecycle_evidence_block_reason text
    default 'R_NOT_COMPUTED',
  add column lifecycle_evidence_snapshot jsonb not null default '{}'::jsonb;

alter table public.trade_learning_outcomes
  add constraint trade_learning_lifecycle_planned_risk_check
    check (
      lifecycle_planned_risk_usd is null
      or lifecycle_planned_risk_usd > 0
    ),
  add constraint trade_learning_lifecycle_reliable_check
    check (
      (
        lifecycle_evidence_reliable = false
        and lifecycle_evidence_block_reason is not null
      )
      or (
        lifecycle_evidence_reliable = true
        and lifecycle_planned_risk_usd is not null
        and lifecycle_pnl_usd is not null
        and lifecycle_r is not null
        and lifecycle_metric_version is not null
        and lifecycle_evidence_block_reason is null
      )
    );

create index trade_learning_lifecycle_evidence_idx
  on public.trade_learning_outcomes(
    agent_id,
    lifecycle_evidence_reliable,
    closed_at desc,
    id desc
  );

create table public.lifecycle_decisions (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  from_state text,
  to_state text,
  transition_applied boolean not null default false,
  decision text not null,
  reason text not null,
  policy_version text not null,
  evaluation_window_start_outcome_id uuid
    references public.trade_learning_outcomes(id) on delete restrict,
  evaluation_window_end_outcome_id uuid
    references public.trade_learning_outcomes(id) on delete restrict,
  evaluation_window_start_at timestamptz,
  evaluation_window_end_at timestamptz,
  metrics_snapshot jsonb not null default '{}'::jsonb,
  evidence_quality text not null,
  evidence_block_reason text,
  created_at timestamptz not null default now(),
  check (
    from_state is null
    or from_state in ('ACTIVE', 'PROBATION', 'RETIRED', 'DEAD')
  ),
  check (
    to_state is null
    or to_state in ('ACTIVE', 'PROBATION', 'RETIRED', 'DEAD')
  ),
  check (
    evidence_quality in ('RELIABLE', 'BLOCKED', 'NOT_APPLICABLE')
  ),
  check (
    transition_applied = false
    or (
      from_state is not null
      and to_state is not null
      and from_state <> to_state
    )
  ),
  check (
    evidence_quality <> 'BLOCKED'
    or evidence_block_reason is not null
  ),
  check (
    (
      evaluation_window_start_outcome_id is null
      and evaluation_window_end_outcome_id is null
    )
    or (
      evaluation_window_start_outcome_id is not null
      and evaluation_window_end_outcome_id is not null
    )
  ),
  check (
    (
      evaluation_window_start_at is null
      and evaluation_window_end_at is null
    )
    or (
      evaluation_window_start_at is not null
      and evaluation_window_end_at is not null
      and evaluation_window_end_at >= evaluation_window_start_at
    )
  )
);

create index lifecycle_decisions_agent_created_idx
  on public.lifecycle_decisions(agent_id, created_at desc, id desc);

create index lifecycle_decisions_policy_idx
  on public.lifecycle_decisions(policy_version, created_at desc);

create table public.agent_policy_migrations (
  id bigserial primary key,
  agent_id uuid not null
    references public.agents(id) on delete restrict,
  policy_domain text not null
    check (policy_domain in ('lifecycle', 'risk_guard')),
  from_policy_version text not null,
  to_policy_version text not null,
  migrated_at timestamptz not null default now(),
  migrated_by text not null,
  reason text not null,
  lifecycle_state_at_migration text,
  snapshot jsonb not null default '{}'::jsonb,
  check (from_policy_version <> to_policy_version),
  check (
    lifecycle_state_at_migration is null
    or lifecycle_state_at_migration in (
      'ACTIVE',
      'PROBATION',
      'RETIRED',
      'DEAD'
    )
  )
);

create index agent_policy_migrations_agent_idx
  on public.agent_policy_migrations(
    agent_id,
    migrated_at desc,
    id desc
  );

create or replace function public.reject_lifecycle_audit_mutation()
returns trigger
language plpgsql
as $$
begin
  raise exception '% is append-only and cannot be updated or deleted',
    tg_table_name;
end;
$$;

create trigger lifecycle_decisions_append_only
before update or delete on public.lifecycle_decisions
for each row
execute function public.reject_lifecycle_audit_mutation();

create trigger agent_policy_migrations_append_only
before update or delete on public.agent_policy_migrations
for each row
execute function public.reject_lifecycle_audit_mutation();

commit;
