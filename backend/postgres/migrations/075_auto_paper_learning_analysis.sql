begin;

alter table public.learning_analysis_runs
  add column dataset_fingerprint text;

create unique index learning_analysis_runs_auto_paper_dataset_uq
  on public.learning_analysis_runs (
    analyzer_version,
    analysis_policy_version,
    feature_registry_version,
    coalesce(lineage, ''),
    coalesce(symbol, ''),
    dataset_fingerprint
  )
  where data_source = 'paper'
    and dataset_fingerprint is not null;

commit;
