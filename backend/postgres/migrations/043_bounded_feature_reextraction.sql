begin;

alter table public.research_source_reextractions
  drop constraint if exists research_source_reextractions_reason_check;

alter table public.research_source_reextractions
  add constraint research_source_reextractions_reason_check
  check (
    reason in (
      'legacy_schema_detected',
      'schema_upgrade',
      'manual_trigger',
      'feature_spec_reextract'
    )
  );

commit;
