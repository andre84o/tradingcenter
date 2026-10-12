begin;

-- Historical Research Hypothesis Discovery v1. Append-only, research-only.
-- A hypothesis is a falsifiable QUESTION selected from retrospectively labeled
-- walk-forward results, not an executable candidate or an OOS validation.
create table if not exists public.historical_research_hypotheses (
  id bigint generated always as identity primary key,
  identity_fingerprint text not null unique,
  source_experiment_id uuid not null
    references public.research_experiments(id) on delete restrict,
  lineage text not null,
  symbol text not null,
  strategy_type text not null,
  hypothesis_kind text not null
    check (hypothesis_kind = 'retrospective_regime_underperformance'),
  evidence jsonb not null,
  proposal jsonb not null,
  created_at timestamptz not null default now(),
  check (proposal->>'status' = 'unvalidated_research_hypothesis'),
  check (proposal->>'next_stage' = 'independent_holdout_design_required'),
  check (proposal->>'execution_authority' = 'false'),
  check (proposal->>'paper_authority' = 'false'),
  check (proposal->>'live_authority' = 'false'),
  check (evidence->>'source_reuse_as_holdout_prohibited' = 'true')
);

create index if not exists historical_research_hypotheses_created_idx
  on public.historical_research_hypotheses(created_at desc);

create or replace function public.block_historical_research_hypothesis_mutation()
returns trigger language plpgsql as $$
begin
  raise exception 'Historical research hypothesis ledger is append-only';
end;
$$;

create trigger historical_research_hypotheses_immutable
before update or delete on public.historical_research_hypotheses
for each row execute function public.block_historical_research_hypothesis_mutation();

commit;
