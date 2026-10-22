-- Agent #1 Autonomous Trader v1 (docs/agent1-autonomous-trader.md).
--
-- One agent's own strategy genome generations, their validation runs and
-- her persistent knowledge memory. Nothing here changes another agent,
-- agents.genome, a seed genome, Risk Guard, Champion activation or LIVE:
--
-- * autonomous_trader_genome_versions: immutable genomes (G0 bootstrap from
--   her seed genome, then single-parameter children). Never updated or
--   deleted, so every earlier generation stays restorable.
-- * autonomous_trader_genome_events: append-only lifecycle. The active
--   genome is the target of the latest ACTIVATED/ROLLED_BACK event; status
--   is derived from events, never stored as mutable truth.
-- * autonomous_trader_validation_runs: one leased research-runner job per
--   (parent genome, hypothesis). Walk-forward experiments themselves stay in
--   research_experiments and are only referenced here.
-- * autonomous_trader_memory: append-only references to her evidence
--   (outcome ids, decision ids, knowledge item ids, experiment ids) plus
--   short derived lessons. Unique per source, so the same evidence is never
--   stored or counted twice.
begin;

create table if not exists public.autonomous_trader_genome_versions (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references public.agents(id) on delete restrict,
  generation integer not null check (generation >= 0),
  parent_version_id uuid
    references public.autonomous_trader_genome_versions(id)
    on delete restrict,
  genome jsonb not null check (jsonb_typeof(genome) = 'object'),
  genome_fingerprint text not null check (length(genome_fingerprint) = 64),
  genome_version text not null check (btrim(genome_version) <> ''),
  risk_policy_version text not null check (btrim(risk_policy_version) <> ''),
  origin text not null
    check (origin in ('bootstrap_seed', 'autonomous_hypothesis')),
  -- Leaf-level difference to the parent genome (empty for G0).
  diff jsonb not null default '[]'::jsonb
    check (jsonb_typeof(diff) = 'array'),
  hypothesis jsonb not null default '{}'::jsonb
    check (jsonb_typeof(hypothesis) = 'object'),
  created_at timestamptz not null default now(),
  unique (agent_id, genome_fingerprint),
  check ((generation = 0) = (parent_version_id is null)),
  check ((origin = 'bootstrap_seed') = (generation = 0))
);

create index if not exists autonomous_trader_genome_versions_agent_idx
  on public.autonomous_trader_genome_versions (agent_id, created_at desc);

create table if not exists public.autonomous_trader_genome_events (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  version_id uuid not null
    references public.autonomous_trader_genome_versions(id)
    on delete restrict,
  event_type text not null
    check (event_type in (
      'CREATED',
      'VALIDATION_QUEUED',
      'VALIDATED',
      'REJECTED',
      'ACTIVATED',
      'ROLLED_BACK',
      'SUPERSEDED'
    )),
  -- Active version before an ACTIVATED/ROLLED_BACK event.
  previous_active_version_id uuid
    references public.autonomous_trader_genome_versions(id)
    on delete restrict,
  actor text not null check (btrim(actor) <> ''),
  reason text not null check (btrim(reason) <> ''),
  evidence jsonb not null default '{}'::jsonb
    check (jsonb_typeof(evidence) = 'object'),
  created_at timestamptz not null default now()
);

create index if not exists autonomous_trader_genome_events_agent_idx
  on public.autonomous_trader_genome_events (agent_id, id desc);
create index if not exists autonomous_trader_genome_events_version_idx
  on public.autonomous_trader_genome_events (version_id, id desc);
-- One bootstrap activation per agent.
create unique index if not exists autonomous_trader_genome_events_g0_idx
  on public.autonomous_trader_genome_events (agent_id)
  where event_type = 'ACTIVATED' and previous_active_version_id is null;

create table if not exists public.autonomous_trader_validation_runs (
  id uuid primary key default gen_random_uuid(),
  agent_id uuid not null references public.agents(id) on delete restrict,
  parent_version_id uuid not null
    references public.autonomous_trader_genome_versions(id)
    on delete restrict,
  hypothesis_fingerprint text not null
    check (length(hypothesis_fingerprint) = 64),
  hypothesis jsonb not null check (jsonb_typeof(hypothesis) = 'object'),
  candidate_version_ids uuid[] not null
    check (cardinality(candidate_version_ids) between 1 and 4),
  status text not null default 'queued'
    check (status in ('queued', 'running', 'completed', 'failed')),
  lease_owner text,
  lease_expires_at timestamptz,
  attempts integer not null default 0 check (attempts >= 0),
  plan jsonb not null default '{}'::jsonb
    check (jsonb_typeof(plan) = 'object'),
  result jsonb not null default '{}'::jsonb
    check (jsonb_typeof(result) = 'object'),
  error text,
  created_at timestamptz not null default now(),
  started_at timestamptz,
  completed_at timestamptz,
  unique (agent_id, parent_version_id, hypothesis_fingerprint)
);

create index if not exists autonomous_trader_validation_runs_queue_idx
  on public.autonomous_trader_validation_runs (status, created_at);

create table if not exists public.autonomous_trader_memory (
  id bigserial primary key,
  agent_id uuid not null references public.agents(id) on delete restrict,
  memory_kind text not null
    check (memory_kind in (
      'outcome_digest',
      'hold_review',
      'hypothesis',
      'experiment',
      'lesson',
      'knowledge_reference'
    )),
  source_kind text not null check (btrim(source_kind) <> ''),
  source_ref text not null check (btrim(source_ref) <> ''),
  genome_version_id uuid
    references public.autonomous_trader_genome_versions(id)
    on delete restrict,
  content jsonb not null
    check (
      jsonb_typeof(content) = 'object'
      and pg_column_size(content) <= 65536
    ),
  created_at timestamptz not null default now(),
  unique (agent_id, memory_kind, source_kind, source_ref)
);

create index if not exists autonomous_trader_memory_agent_idx
  on public.autonomous_trader_memory (agent_id, memory_kind, created_at desc);

-- Versions, events and memory are history: never rewritten or removed.
create or replace function public.reject_autonomous_trader_history_mutation()
returns trigger language plpgsql as $$
begin
  raise exception '% is append-only and cannot be updated or deleted',
    tg_table_name;
end;
$$;

drop trigger if exists autonomous_trader_genome_versions_immutable
  on public.autonomous_trader_genome_versions;
create trigger autonomous_trader_genome_versions_immutable
before update or delete on public.autonomous_trader_genome_versions
for each row execute function public.reject_autonomous_trader_history_mutation();

drop trigger if exists autonomous_trader_genome_events_append_only
  on public.autonomous_trader_genome_events;
create trigger autonomous_trader_genome_events_append_only
before update or delete on public.autonomous_trader_genome_events
for each row execute function public.reject_autonomous_trader_history_mutation();

drop trigger if exists autonomous_trader_memory_append_only
  on public.autonomous_trader_memory;
create trigger autonomous_trader_memory_append_only
before update or delete on public.autonomous_trader_memory
for each row execute function public.reject_autonomous_trader_history_mutation();

commit;
