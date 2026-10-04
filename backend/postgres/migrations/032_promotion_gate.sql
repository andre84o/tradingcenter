begin;

create table public.promotion_gate_decisions (
  id bigserial primary key,
  paper_shadow_run_id uuid not null
    references public.paper_shadow_runs(id) on delete restrict,
  shadow_result_id bigint not null
    references public.paper_shadow_results(id) on delete restrict,
  challenger_id uuid not null unique
    references public.challengers(id) on delete restrict,
  champion_strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  challenger_strategy_version_id uuid not null
    references public.strategy_versions(id) on delete restrict,
  policy_version text not null,
  policy_fingerprint text not null,
  evidence_fingerprint text not null,
  decision text not null
    check (decision in ('PROMOTED', 'REJECTED')),
  reason_code text not null,
  execution_authority boolean not null default false
    check (execution_authority = false),
  policy_snapshot jsonb not null default '{}'::jsonb,
  metrics_snapshot jsonb not null default '{}'::jsonb,
  provenance jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (paper_shadow_run_id, policy_version)
);

create index promotion_gate_decisions_created_idx
  on public.promotion_gate_decisions(created_at desc, id desc);

create index promotion_gate_decisions_shadow_result_idx
  on public.promotion_gate_decisions(shadow_result_id);

create trigger promotion_gate_decisions_append_only
before update or delete on public.promotion_gate_decisions
for each row execute function public.reject_strategy_history_mutation();

commit;
