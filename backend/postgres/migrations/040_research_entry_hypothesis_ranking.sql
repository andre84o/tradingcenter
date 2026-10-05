begin;

create table if not exists public.research_entry_hypothesis_rankings (
  id uuid primary key default gen_random_uuid(),
  candidate_id uuid not null
    references public.strategy_candidates(id) on delete cascade,
  backfill_run_id uuid not null
    references public.research_entry_backfill_runs(id) on delete cascade,
  source_input_fingerprint text not null,
  ranking_version text not null,
  policy_version text not null,
  result_fingerprint text not null,
  status text not null default 'completed'
    check (status in ('completed', 'failed')),
  selected_failure_family text,
  summary jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (
    backfill_run_id,
    ranking_version,
    source_input_fingerprint
  )
);

create index if not exists research_entry_hypothesis_rankings_candidate_idx
  on public.research_entry_hypothesis_rankings(
    candidate_id,
    updated_at desc
  );

create table if not exists public.research_entry_hypothesis_ranking_items (
  ranking_run_id uuid not null
    references public.research_entry_hypothesis_rankings(id)
    on delete cascade,
  failure_family text not null,
  rank integer check (rank is null or rank > 0),
  hypothesis_eligible boolean not null default false,
  coverage_gate_passed boolean not null default false,
  eligible_trades integer not null check (eligible_trades >= 0),
  covered_trades integer not null check (covered_trades >= 0),
  tagged_trades integer not null check (tagged_trades >= 0),
  primary_trades integer not null check (primary_trades >= 0),
  coverage_rate numeric(12, 8) not null
    check (coverage_rate >= 0 and coverage_rate <= 1),
  tag_rate numeric(12, 8) not null
    check (tag_rate >= 0 and tag_rate <= 1),
  primary_rate numeric(12, 8) not null
    check (primary_rate >= 0 and primary_rate <= 1),
  symbol_replication_rate numeric(12, 8) not null
    check (
      symbol_replication_rate >= 0
      and symbol_replication_rate <= 1
    ),
  window_replication_rate numeric(12, 8) not null
    check (
      window_replication_rate >= 0
      and window_replication_rate <= 1
    ),
  cross_symbol_replicated boolean not null default false,
  hypothesis text not null,
  proposed_test jsonb not null default '{}'::jsonb,
  replication jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  primary key (ranking_run_id, failure_family),
  check (covered_trades <= eligible_trades),
  check (tagged_trades <= covered_trades),
  check (primary_trades <= covered_trades)
);

create unique index if not exists
  research_entry_hypothesis_ranking_items_rank_idx
  on public.research_entry_hypothesis_ranking_items(
    ranking_run_id,
    rank
  )
  where rank is not null;

commit;
