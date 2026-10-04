begin;

create table if not exists public.research_validation_checkpoints (
  id bigserial primary key,
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  validation_fingerprint text not null,
  symbol text not null,
  checkpoint_kind text not null
    check (checkpoint_kind in ('preflight', 'walk_forward')),
  window_index integer not null default 0
    check (window_index >= 0),
  payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (
    candidate_id,
    validation_fingerprint,
    symbol,
    checkpoint_kind,
    window_index
  )
);

create index if not exists
  research_validation_checkpoints_candidate_idx
on public.research_validation_checkpoints (
  candidate_id,
  validation_fingerprint,
  symbol,
  checkpoint_kind,
  window_index
);

commit;
