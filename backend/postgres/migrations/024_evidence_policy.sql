begin;

create table public.learning_evidence_policy_evaluations (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now(),
  learning_analysis_run_id uuid not null
    references public.learning_analysis_runs(id) on delete restrict,
  evidence_policy_version text not null,
  evidence_set_fingerprint text not null
    check (length(evidence_set_fingerprint) = 64),
  status text not null
    check (
      status in (
        'NOT_ENOUGH_EVIDENCE',
        'EVIDENCE_SUPPORTED',
        'DATA_QUALITY_BLOCKED'
      )
    ),
  lineage text,
  strategy_version text,
  primary_symbol text,
  analysis_run_ids jsonb not null default '[]'::jsonb
    check (jsonb_typeof(analysis_run_ids) = 'array'),
  policy_snapshot jsonb not null default '{}'::jsonb,
  result_json jsonb not null default '{}'::jsonb,
  unique (
    learning_analysis_run_id,
    evidence_policy_version,
    evidence_set_fingerprint
  )
);

create index learning_evidence_policy_run_created_idx
  on public.learning_evidence_policy_evaluations(
    learning_analysis_run_id,
    created_at desc
  );

create index learning_evidence_policy_lineage_created_idx
  on public.learning_evidence_policy_evaluations(
    lineage,
    created_at desc
  );

create trigger learning_evidence_policy_evaluations_append_only
before update or delete on public.learning_evidence_policy_evaluations
for each row execute function public.reject_strategy_history_mutation();

commit;
