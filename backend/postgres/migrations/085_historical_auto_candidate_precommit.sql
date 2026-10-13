begin;

-- Keep v084 immutable rows. Add an explicit immutable provenance marker so
-- operator-chosen and deterministic auto precommits can never be confused.
-- No change to Strategy Candidates, evolution queue, Risk Guard or PAPER.
alter table public.historical_research_candidate_precommits
  add column selection_origin text not null default 'operator';

alter table public.historical_research_candidate_precommits
  add column selection_policy_version text;

alter table public.historical_research_candidate_precommits
  add constraint historical_precommit_selection_provenance_check check (
    (selection_origin = 'operator' and selection_policy_version is null)
    or
    (
      selection_origin = 'deterministic_auto'
      and selection_policy_version = 'conservative-entry-threshold-v1'
    )
  );

create index historical_precommit_auto_recent_idx
  on public.historical_research_candidate_precommits(committed_at desc)
  where selection_origin = 'deterministic_auto';

commit;
