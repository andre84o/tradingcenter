begin;

alter table public.learning_analysis_runs
  add column research_experiment_id uuid
    references public.research_experiments(id)
    on delete restrict;

alter table public.learning_analysis_runs
  add constraint learning_analysis_runs_historical_validation_experiment_ck
  check (
    data_source <> 'historical_validation'
    or research_experiment_id is not null
  );

alter table public.learning_analysis_runs
  add constraint learning_analysis_runs_research_identity_uk
  unique (
    research_experiment_id,
    analyzer_version,
    analysis_policy_version,
    feature_registry_version
  );

create index learning_analysis_runs_research_experiment_idx
  on public.learning_analysis_runs(
    research_experiment_id,
    created_at desc
  );

commit;
