begin;

alter table public.paper_shadow_observations
  add column if not exists intelligence_run_id uuid
    references public.intelligence_runs(id) on delete restrict;

create unique index if not exists
  paper_shadow_observations_run_intelligence_symbol_unique_idx
  on public.paper_shadow_observations(
    paper_shadow_run_id,
    intelligence_run_id,
    symbol
  )
  where intelligence_run_id is not null;

create unique index if not exists
  paper_shadow_runs_one_per_challenger_idx
  on public.paper_shadow_runs(challenger_id);

commit;
