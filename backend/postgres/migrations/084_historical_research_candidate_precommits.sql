begin;

-- Operator-frozen candidate precommit for a historical research question.
-- 083 source stays immutable. These rows do not create a Strategy Candidate,
-- enqueue a research run, or grant any PAPER/LIVE/execution authority.
-- Database-assigned committed_at prevents retroactive candidate selection.
create table if not exists public.historical_research_candidate_precommits (
  id bigint generated always as identity primary key,
  hypothesis_id bigint not null unique
    references public.historical_research_hypotheses(id) on delete restrict,
  source_experiment_id uuid not null
    references public.research_experiments(id) on delete restrict,
  source_hypothesis_fingerprint text not null,
  version text not null
    check (version = 'historical-prospective-candidate-precommit-v1'),
  identity_fingerprint text not null unique
    check (length(identity_fingerprint) = 64),
  lineage text not null,
  symbol text not null,
  strategy_type text not null,
  parameter text not null check (
    parameter in (
      'entry_threshold', 'min_confidence', 'exit_threshold',
      'stop_loss_pct', 'take_profit_rr', 'cooldown_minutes'
    )
  ),
  direction text not null check (direction in ('increase', 'decrease')),
  parent_value text not null,
  child_value text not null,
  parent_genome jsonb not null check (jsonb_typeof(parent_genome) = 'object'),
  child_genome jsonb not null check (jsonb_typeof(child_genome) = 'object'),
  parent_genome_fingerprint text not null
    check (length(parent_genome_fingerprint) = 64),
  child_genome_fingerprint text not null
    check (length(child_genome_fingerprint) = 64),
  candidate_authority boolean not null default false
    check (candidate_authority = false),
  committed_at timestamptz not null default now()
);

-- The database validates source identity as well as code-level fingerprints.
-- This stops an incorrectly linked precommit even when a caller bypasses Python.
create or replace function public.verify_historical_candidate_precommit_insert()
returns trigger language plpgsql as $$
declare
  source_row public.historical_research_hypotheses%rowtype;
begin
  select * into source_row from public.historical_research_hypotheses
  where id = new.hypothesis_id;
  if not found
     or source_row.source_experiment_id is distinct from new.source_experiment_id
     or source_row.identity_fingerprint is distinct from new.source_hypothesis_fingerprint
     or source_row.lineage is distinct from new.lineage
     or source_row.symbol is distinct from new.symbol
     or source_row.strategy_type is distinct from new.strategy_type
  then
    raise exception 'Candidate precommit source identity mismatch';
  end if;
  -- No backdating via insert even from a direct SQL client.
  new.committed_at := now();
  return new;
end;
$$;

create trigger historical_candidate_precommit_source_guard
before insert on public.historical_research_candidate_precommits
for each row execute function public.verify_historical_candidate_precommit_insert();

create or replace function public.block_historical_candidate_precommit_mutation()
returns trigger language plpgsql as $$
begin
  raise exception 'Historical candidate precommit is append-only';
end;
$$;

create trigger historical_candidate_precommit_immutable
before update or delete on public.historical_research_candidate_precommits
for each row execute function public.block_historical_candidate_precommit_mutation();

commit;
