begin;

create table if not exists public.knowledge_maintenance_runs (
  id bigserial primary key,
  run_key text not null unique
    check (length(run_key) = 64),
  run_kind text not null
    check (
      run_kind in (
        'daily_consolidation',
        'weekly_reevaluation'
      )
    ),
  window_start timestamptz,
  window_end timestamptz not null,
  status text not null
    check (status in ('completed', 'failed')),
  item_count integer not null default 0
    check (item_count >= 0),
  relation_count integer not null default 0
    check (relation_count >= 0),
  trigger_count integer not null default 0
    check (trigger_count >= 0),
  summary jsonb not null default '{}'::jsonb
    check (jsonb_typeof(summary) = 'object'),
  error text,
  completed_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  check (
    window_start is null
    or window_end >= window_start
  ),
  check (
    (status = 'completed' and error is null)
    or (status = 'failed' and error is not null)
  )
);

create index if not exists knowledge_maintenance_runs_kind_window_idx
  on public.knowledge_maintenance_runs(
    run_kind,
    window_end desc,
    id desc
  );

drop trigger if exists knowledge_maintenance_runs_append_only
  on public.knowledge_maintenance_runs;

create trigger knowledge_maintenance_runs_append_only
before update or delete on public.knowledge_maintenance_runs
for each row execute function public.reject_knowledge_history_mutation();

commit;
