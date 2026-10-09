begin;

-- Autonomous Strategy Evolution v1.
--
-- The existing Closed Learning evolution queue becomes the single queue for
-- both evolution tracks:
--   rule_knowledge   : C4 trigger -> F4 synthesis -> D4 -> E1-E4 (unchanged)
--   parameter_genome : PAPER Learning Analyzer -> post_trade candidate ->
--                      bounded deterministic parameter sweep
-- Existing rows are rule_knowledge rows and keep their trigger identity.
-- Nothing is deleted or rewritten.

alter table public.closed_learning_evolution_runs
  add column if not exists evolution_track text not null
    default 'rule_knowledge';

alter table public.closed_learning_evolution_runs
  add column if not exists source_candidate_id uuid
    references public.strategy_candidates(id) on delete restrict;

alter table public.closed_learning_evolution_runs
  alter column trigger_id drop not null;

alter table public.closed_learning_evolution_runs
  drop constraint if exists closed_learning_evolution_track_check;

alter table public.closed_learning_evolution_runs
  add constraint closed_learning_evolution_track_check
  check (
    (
      evolution_track = 'rule_knowledge'
      and trigger_id is not null
      and source_candidate_id is null
    )
    or (
      evolution_track = 'parameter_genome'
      and trigger_id is null
      and source_candidate_id is not null
    )
  );

-- Abort rather than silently removing enum values introduced by newer migrations.
-- The PR branch can lag behind main; a hardcoded replacement allow-list must
-- never discard a newer experiment or challenger source kind.
do $evolution_constraint_guard$
declare
  item record;
  definition text;
  unexpected text;
begin
  for item in
    select * from (values
      ('public.research_experiments'::regclass,
       'research_experiments_experiment_type_check'::text,
       array['walk_forward', 'historical_backtest', 'strategy_experiment',
             'closed_learning_evolution', 'autonomous_parameter_evolution']::text[]),
      ('public.challengers'::regclass,
       'challengers_source_kind_check'::text,
       array['manual', 'strategy_candidate', 'learning_analysis',
             'future_proposal', 'autonomous_evolution']::text[])
    ) as constraints(table_id, constraint_name, allowed_values)
  loop
    select pg_get_constraintdef(c.oid) into definition
      from pg_constraint c
     where c.conrelid = item.table_id and c.conname = item.constraint_name;
    if definition is null then
      raise exception 'Missing prerequisite constraint: %', item.constraint_name;
    end if;
    select match[1] into unexpected
      from regexp_matches(definition, '''([^'']+)''', 'g') as match
     where match[1] <> all(item.allowed_values)
     limit 1;
    if unexpected is not null then
      raise exception 'Refusing to narrow %: unexpected value %',
        item.constraint_name, unexpected;
    end if;
  end loop;
end $evolution_constraint_guard$;

-- One evolution run per autonomous candidate.
create unique index if not exists
  closed_learning_evolution_source_candidate_uq
  on public.closed_learning_evolution_runs(source_candidate_id)
  where source_candidate_id is not null;

-- Hypothesis history: the same parameter hypothesis (lineage + frozen parent
-- genome + parameter + direction + policy) can be queued at most once, no
-- matter how many new PAPER datasets later repeat the same finding.
create unique index if not exists
  closed_learning_evolution_parameter_hypothesis_uq
  on public.closed_learning_evolution_runs(hypothesis_identity_fingerprint)
  where evolution_track = 'parameter_genome';

create index if not exists closed_learning_evolution_track_status_idx
  on public.closed_learning_evolution_runs(
    evolution_track,
    status,
    created_at,
    id
  );

-- Closed Learning E3 already persists research experiments with
-- experiment_type = 'closed_learning_evolution', which the original check
-- constraint rejected. Autonomous parameter sweeps persist through the same
-- research_experiments table. Widen the allow-list (superset only).
alter table public.research_experiments
  drop constraint if exists research_experiments_experiment_type_check;

alter table public.research_experiments
  add constraint research_experiments_experiment_type_check
  check (
    experiment_type in (
      'walk_forward',
      'historical_backtest',
      'strategy_experiment',
      'closed_learning_evolution',
      'autonomous_parameter_evolution'
    )
  );

-- Canonical Challenger Registry: autonomous evolution is a new source kind,
-- not a second registry.
alter table public.challengers
  drop constraint if exists challengers_source_kind_check;

alter table public.challengers
  add constraint challengers_source_kind_check
  check (
    source_kind in (
      'manual',
      'strategy_candidate',
      'learning_analysis',
      'future_proposal',
      'autonomous_evolution'
    )
  );

-- Idempotency barrier for the autonomous SUCCESS -> Strategy Version ->
-- Challenger bridge: one immutable Strategy Version and one Challenger per
-- autonomous evolution identity.
create unique index if not exists
  strategy_versions_autonomous_evolution_uq
  on public.strategy_versions(
    (provenance->>'autonomous_evolution_fingerprint')
  )
  where provenance ? 'autonomous_evolution_fingerprint';

create unique index if not exists
  challengers_autonomous_evolution_uq
  on public.challengers(
    (provenance->>'autonomous_evolution_fingerprint')
  )
  where provenance ? 'autonomous_evolution_fingerprint';

commit;
