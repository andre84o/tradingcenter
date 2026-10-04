begin;

create unique index if not exists
  strategy_versions_source_candidate_unique_idx
  on public.strategy_versions(source_candidate_id)
  where source_candidate_id is not null;

create unique index if not exists
  challengers_source_candidate_unique_idx
  on public.challengers(source_candidate_id)
  where source_candidate_id is not null;

commit;
